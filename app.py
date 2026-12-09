"""Streamlit judging interface for the PromptWaves research desk."""

from datetime import date, datetime
from html import escape
import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError

import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError

from debate_cli import replay_practice_debate, run_debate
from company_sources import COMPANIES, MACRO, TICKERS, local_forecast_path
from desk import PRACTICE_COMPANIES, analyze
from fact_check import fact_id, results_summary
from forecast_cli import HORIZON, METHOD
from live_reliance_debate import RESPONDS_TO, run_live_debate
from market_sources import (
    BENCHMARK,
    EQUITY,
    EXCHANGE_FILING_PAGE,
    FILING_DATE,
    FILING_LOCATOR,
    FILING_MAX_AGE_DAYS,
    IST,
    latest_expected_session,
    session_freshness,
)
from practice_shock import correction_document, review_feed, sample_rumour
from paper_portfolio import (
    DRAWDOWN_LIMIT, POSITION_LIMIT, SECTOR_LIMIT, allocate, read_candidates, sample_candidates, stress,
)
from peer_debate import DEBATES
from peer_shock import EVENTS, peer_shock_thesis, review_peer_shock
from reliance_debate import SIGNALS, run_reliance_debate
from reliance_research import ANNOUNCEMENT_FEED, prior_reliance_findings, refresh_reliance
from reliance_shock import EXAMPLE, RUMOUR, review_reliance_shock, shock_thesis
from research_feed import FEED_URL, fetch_regulatory_feed
from shock_announcements import RATE_EXAMPLE, TAX_EXAMPLE


STYLE = Path(__file__).with_name("frontend.css")
RELIANCE_CHECK = Path(__file__).parent / "data" / "reliance_check.json"
RELIANCE_DEBATE_CHECK = RELIANCE_CHECK.with_name("reliance_debate_check.json")
COMPANY_LABELS = {
    **{company.instrument.symbol: f"{company.instrument.name} · {company.sector}" for company in COMPANIES.values()},
    **{symbol: f"{symbol} · {sector}" for symbol, sector in PRACTICE_COMPANIES.items()},
}
SESSION_LABELS = {
    "unavailable": "Unavailable",
    "calendar_unverified": "Calendar freshness unknown",
    "stale": "Stale",
    "calendar_conflict": "Date conflicts with the NSE calendar",
    "latest_expected_close": "Latest expected close",
}
RESEARCH_TABS = ("Evidence", "Analyst debate", "Forecast", "Market shock", "Paper portfolio", "Feed")


def format_change(fact):
    sign = "+" if fact["direction"] == "rose" else "−"
    return f"{sign}{fact['magnitude_pct']:g}%"


def render_brand(data_label):
    st.html(f"""
        <header class="pw-header">
          <div class="pw-brand"><span class="pw-logo" aria-hidden="true">P</span>PromptWaves</div>
          <span class="pw-environment"><span aria-hidden="true"></span>{escape(data_label)}</span>
        </header>
    """)


def render_header(report):
    st.html(f"""
        <section class="pw-hero">
          <div>
            <p class="pw-label">EQUITY RESEARCH DESK</p>
            <h1>Company {escape(report['company'])}</h1>
            <p class="pw-lead">Inspect the filing, weigh the analyst views, and test a new market event.</p>
          </div>
          <dl class="pw-snapshot">
            <dt>Sector</dt><dd>{escape(PRACTICE_COMPANIES[report['company']])}</dd>
            <dt>Evidence cutoff</dt><dd>Practice day {report['day']}</dd>
            <dt>Trading mode</dt><dd>Paper research</dd>
          </dl>
        </section>
    """)


def render_metrics(report):
    cards = []
    for fact in report["facts"]:
        tone = "up" if fact["direction"] == "rose" else "down"
        cards.append(
            f'<article class="pw-metric"><span>{escape(fact["metric"])}</span>'
            f'<strong class="pw-{tone}">{format_change(fact)}</strong>'
            f'<small>{escape(fact["period"].capitalize())}</small></article>'
        )
    cards.append(
        '<article class="pw-metric"><span>Verified facts</span>'
        f'<strong>{len(report["facts"])}</strong><small>From the active results filing</small></article>'
    )
    st.html('<div class="pw-metrics">' + "".join(cards) + "</div>")


def render_overview(report):
    render_metrics(report)
    readout, sources = st.columns([1.55, 1], gap="medium")
    with readout:
        with st.container(border=True):
            st.subheader("Research readout")
            st.markdown(f"**{results_summary(report['facts'])}**")
            st.write("The filing reports both results. These figures alone do not explain why net profit changed.")
            st.caption(f"Baseline forecast · {report['forecast']['probability']:.0%} neutral "
                       "practice estimate · Historical validation pending")
    with sources:
        with st.container(border=True):
            st.subheader("Source directory")
            st.caption("Open the original sources for the separate Reliance research case.")
            st.link_button("Reliance results filing ↗", EXCHANGE_FILING_PAGE)
            st.markdown(f"[Reliance price history]({EQUITY.source_url}) · [NIFTY 50 history]({BENCHMARK.source_url})")


def render_evidence(report):
    st.subheader("Filing evidence")
    st.caption("Open a fact to inspect the exact words and source location.")
    documents = {doc["id"]: doc for doc in report["documents"]}
    for fact in report["facts"]:
        with st.expander(f'{fact["metric"]} · {format_change(fact)}', expanded=True):
            source = documents[fact["source"]]
            st.markdown(f'> {fact["quote"]}')
            st.caption(f'{source["passage"]} · Practice day {source["day"]} · {fact["source"]}')
            st.code(fact_id(fact), language=None)


def render_debate(report, baseline):
    st.subheader("Analyst debate")
    st.caption("Three independent openings, one reply per analyst, and a cited judge decision.")
    key = os.getenv("GEMINI_API_KEY", "").strip()
    snapshot_id = tuple(fact_id(fact) for fact in report["facts"])
    debates = st.session_state.setdefault("debates", {})
    if key and snapshot_id not in debates:
        if st.button("Run Gemini debate", icon=":material/play_arrow:", type="primary"):
            with st.spinner("Checking claims and replies…"):
                progress = st.empty()
                try:
                    debates[snapshot_id] = run_debate(key, progress=progress.caption, snapshot=report)
                except HTTPError as exc:
                    st.error(f"Gemini returned HTTP {exc.code}. You can retry the debate.")
                except (URLError, ConnectionError, TimeoutError):
                    st.error("The Gemini connection was interrupted. You can retry the debate.")
                except ValueError:
                    st.error("Gemini returned a claim that could not be verified. You can retry the debate.")
                finally:
                    progress.empty()
    debate = debates.get(snapshot_id)
    result_label = "Verified Gemini result for this session"
    if debate is None and report["company"] == "A17" and report["facts"] == baseline["facts"]:
        debate = replay_practice_debate()
        result_label = "Recorded Gemini run · baseline evidence"
    if debate is None:
        st.info("Analyst review is not available for this filing. Open the Evidence tab to see the verified figures and source passages.")
        return

    st.caption(f"{result_label} · {debate['model']}")
    replies = {reply["role"]: reply for reply in debate["replies"]}
    for opening in debate["openings"]:
        with st.expander(opening["role"].title(), expanded=True):
            st.write(opening["note"])
            reply = replies[opening["role"]]
            st.write(f'**{reply["disposition"].title()}** · {reply["note"]}')
            for id_ in reply["evidence_ids"]:
                st.caption(f'{id_} · {debate["evidence"][id_]["quote"]}')
    with st.container(border=True):
        st.subheader("Judge’s decision")
        judge = debate["judge"]
        st.write(judge["thesis"])
        st.write(f'**Strongest objection:** {judge["strongest_objection"]["note"]}')
        st.write(f'**What would change the view:** {judge["what_would_change_the_view"]}')


def render_shock(company, scenarios):
    st.subheader("Market shock")
    st.caption(f"Review a new item against the {company} baseline and compare the cited results.")
    mode = st.radio("Feed source", ["Paste an item", "Registered practice correction"], horizontal=True,
                    key=f"feed-source-{company}")
    use_correction = mode == "Registered practice correction"
    if not use_correction and st.button("Review sample rumour"):
        scenarios[company] = review_feed(sample_rumour(company), company=company)
        st.rerun()
    with st.form(f"market-shock-{company}"):
        if use_correction:
            document = correction_document(company)
            st.caption(f'{document["passage"]} · Practice day {document["day"]}')
            st.write(document["text"])
            text = ""
        else:
            text = st.text_area(
                "Feed item", key=f"feed-text-{company}", max_chars=2_000,
                placeholder=f"Paste a headline, news item or claim about {company}…",
            )
        submitted = st.form_submit_button("Rerun analysis", type="primary", icon=":material/refresh:")
    if submitted:
        try:
            scenarios[company] = review_feed(text, company=company, use_correction=use_correction)
        except ValueError as exc:
            st.error(str(exc))
        else:
            st.rerun()

    scenario = scenarios.get(company)
    if scenario is None:
        return
    review = scenario["review"]
    st.markdown("#### Review result")
    if review["status"] == "accepted":
        st.success(f'Accepted · {review["reason"]}')
    else:
        st.warning(f'Unverified · {review["reason"]}')
    st.html(f'<p class="pw-feed-quote">{escape(review["text"])}</p>')
    comparison = []
    for key in ("baseline", "updated"):
        data = scenario[key]
        comparison.append({f["metric"]: format_change(f) for f in data["facts"]})
    st.table([
        {"Measure": metric, "Before": before, "After": comparison[1][metric]}
        for metric, before in comparison[0].items()
    ])
    if review["status"] == "accepted":
        st.caption("The neutral practice forecast stays unchanged. There is no validated model for translating "
                   "the updated filing figures into a new probability.")
    else:
        st.caption("The item supplied no verified evidence. Both reported figures and the practice forecast are unchanged.")
    st.download_button("Download review JSON", json.dumps(scenario, indent=2),
                       file_name=f"{company.lower()}-market-shock.json", mime="application/json")
    if st.button("Reset to baseline"):
        scenarios.pop(company, None)
        st.rerun()


def render_reliance(now):
    st.title("Reliance Industries")
    st.caption("NSE · RELIANCE · Benchmark NIFTY 50")
    evidence, debate, forecast, shock, portfolio, feed = st.tabs(RESEARCH_TABS)
    with evidence:
        render_reliance_refresh(now)
        render_reliance_evidence(now)
        render_company_evidence(COMPANIES["RELIANCE"].evidence[1:], now)
    with debate:
        render_reliance_debate(now)
    with forecast:
        render_company_forecast("RELIANCE", now)
    with shock:
        render_reliance_shock(now)
    with portfolio:
        render_paper_portfolio(now)
    with feed:
        render_research_feed("RELIANCE", now)


def render_reliance_evidence(now):
    try:
        check = json.loads(RELIANCE_CHECK.read_text(encoding="utf-8-sig"))
        checked_at = datetime.fromisoformat(check["checked_at_ist"]).astimezone(IST)
        paired = date.fromisoformat(check["paired_session"]) if check["paired_session"] else None
        sessions = {
            symbol: date.fromisoformat(value) if value else None
            for symbol, value in check["sessions"].items()
        }
        filing_verified = check["verified_filing_date"] == FILING_DATE.isoformat()
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        paired, sessions, filing_verified = None, {}, False
        st.warning("The saved source check is unavailable. Open the original sources below.")
    else:
        st.caption(f"Sources last checked locally on {checked_at:%d %b %Y at %H:%M} IST")

    market, filing = st.columns(2, gap="medium")
    with market, st.container(border=True):
        st.header("Market session")
        expected = latest_expected_session(now)
        if expected:
            st.caption(f"Latest expected NSE close · {expected:%d %b %Y}")
        if paired:
            st.markdown(f"**Matched trading date · {paired:%d %b %Y}**")
            status = session_freshness(paired, expected)
            if status != "latest_expected_close":
                st.warning(SESSION_LABELS[status])
        else:
            st.info("No shared trading date was verified in the saved check.")

        for instrument, label in ((EQUITY, "Reliance"), (BENCHMARK, "NIFTY 50")):
            session = sessions.get(instrument.symbol)
            status = SESSION_LABELS[session_freshness(session, expected)]
            session_text = f"{session:%d %b %Y} · " if session else ""
            st.markdown(f"**{label} · {session_text}{status}**")
            st.link_button(f"Open {label} price history", instrument.source_url)

    with filing, st.container(border=True):
        st.header("Filing evidence")
        st.markdown("**Q2 FY27 results**")
        st.caption(f"Published {FILING_DATE:%d %b %Y} by Reliance Industries Limited")
        if not filing_verified:
            st.warning("Filing passage verification is unavailable in the saved check.")
        else:
            st.markdown("Verified the location of the year-over-year gross revenue statement in the issuer’s results.")
            if (now.date() - FILING_DATE).days > FILING_MAX_AGE_DAYS:
                st.warning("Stale filing under the desk’s 120-day age limit.")
        st.caption(FILING_LOCATOR)
        st.link_button("Open filing on page 3 (SGX)", EXCHANGE_FILING_PAGE, type="primary")


def render_reliance_debate(now):
    if render_live_reliance_debate(now):
        return
    try:
        debate = load_reliance_debate(now)
    except (OSError, ValueError, TypeError, KeyError):
        st.warning("The Reliance debate needs a verified check of all three filing signals.")
        return

    checked = debate["checked_at"]
    st.caption(f"Q2 FY27 results · Filed {FILING_DATE:%d %b %Y} · Verified {checked:%d %b %Y at %H:%M} IST · Rules-based review")
    if (now.date() - FILING_DATE).days > FILING_MAX_AGE_DAYS:
        st.warning("Historical debate. The filing is past the desk’s 120-day age limit.")

    for turn in debate["turns"]:
        with st.expander(f"{turn['role']} analyst", expanded=True):
            signal = SIGNALS[turn["evidence"]]
            st.markdown(f"**{signal.metric} {signal.direction} year over year.** {turn['argument']}")
            st.caption(f"[Open the {signal.metric.lower()} passage on page {signal.page}]({signal.url})")
            reply_signal = SIGNALS[turn["reply_evidence"]]
            st.markdown(f"**Reply to {turn['responds_to'].lower()}** · {turn['reply']}")
            st.caption(f"[Source for reply · {reply_signal.metric.lower()}, page {reply_signal.page}]({reply_signal.url})")

    with st.container(border=True):
        st.subheader("Judge’s decision")
        st.markdown(debate["thesis"])
        st.caption(" · ".join(f"[{signal.metric}, page {signal.page}]({signal.url})" for signal in SIGNALS.values()))
        st.markdown(f"**Strongest objection** · {debate['strongest_objection']}")
        st.markdown(f"**What would change the view** · {debate['revision_trigger']}")
        st.caption("EBITDA measures earnings before interest, taxes, depreciation and amortization.")


def render_reliance_refresh(now):
    st.header("Latest Reliance filing")
    st.caption(f"[Official announcement feed]({ANNOUNCEMENT_FEED})")
    if st.button("Refresh evidence", key="refresh_reliance_evidence", type="primary"):
        current = st.session_state.get("reliance_research")
        try:
            with st.spinner("Checking the issuer’s announcement feed…"):
                refreshed = refresh_reliance(now)
        except (OSError, ValueError):
            st.session_state["reliance_research_status"] = ("warning", "The issuer feed could not be checked. Showing available evidence below.")
        else:
            st.session_state["reliance_research_last_check"] = refreshed
            if refreshed.warning:
                status = "warning", refreshed.warning
            elif refreshed.filing is None or (
                current and refreshed.filing == current.filing and refreshed.digest == current.digest
            ):
                status = "info", "No new filing since the last verified evidence."
            elif current and refreshed.filing.published < current.filing.published:
                status = "warning", "The feed returned an older filing. Showing the last verified evidence."
            else:
                st.session_state["reliance_research"] = refreshed
                status = "success", "Verified a new filing. Open Analyst debate to run the analysis."
            st.session_state["reliance_research_status"] = status

    status = st.session_state.get("reliance_research_status")
    if status:
        level, message = status
        {"warning": st.warning, "info": st.info, "success": st.success}[level](message)
    last = st.session_state.get("reliance_research_last_check")
    if last:
        st.caption(f"Last source check · {last.checked_at:%d %b %Y at %H:%M} IST")
        if last.warning and last.filing:
            st.text(f"{last.filing.published:%d %b %Y} · {last.filing.title}")
            st.link_button("Open latest filing", last.filing.url)
    current = st.session_state.get("reliance_research")
    if current:
        st.subheader("Latest verified findings")
        st.text(current.filing.title)
        st.caption(f"Published {current.filing.published:%d %b %Y} · Verified {current.checked_at:%d %b %Y at %H:%M} IST")
        for fact in current.findings:
            st.markdown(fact.statement)
            render_research_citation(fact)


def render_research_citation(finding):
    st.caption(f"[{finding.citation}]({finding.url})")


def research_gemini_key():
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if key:
        return key
    try:
        return str(st.secrets.get("GEMINI_API_KEY", "")).strip()
    except StreamlitSecretNotFoundError:
        return ""


def render_live_reliance_debate(now):
    current = st.session_state.get("reliance_research")
    if not current:
        return False
    st.caption(f"Fresh research input · Filing dated {current.filing.published:%d %b %Y}")
    key = research_gemini_key()
    if not key:
        st.info("The new findings are ready. A server-side Gemini key is needed for a fresh debate. The dated baseline appears below.")
        return False
    snapshot_id = current.filing.url, current.digest
    saved = st.session_state.get("live_reliance_debate")
    if (saved is None or saved[0] != snapshot_id) and st.button("Run live analyst debate", key="run_live_reliance"):
        progress = st.empty()
        try:
            load_reliance_debate(now)
            with st.spinner("Running the analyst roles and judge…"):
                debate = run_live_debate(key, prior_reliance_findings(), current.findings, progress=progress.caption)
        except HTTPError as exc:
            st.error(f"Gemini request failed (HTTP {exc.code}). The dated baseline appears below.")
        except (OSError, ValueError, TypeError, KeyError):
            st.error("Live debate could not be completed or verified. The dated baseline appears below.")
        else:
            saved = snapshot_id, debate
            st.session_state["live_reliance_debate"] = saved
        finally:
            progress.empty()
    if not saved or saved[0] != snapshot_id:
        return False

    _, debate = saved
    ledger = debate["evidence"]
    st.caption(f"Live Gemini debate · {debate['model']} · Facts verified by the desk")
    for role, opening in debate["openings"].items():
        reply = debate["replies"][role]
        with st.expander(f"{role.title()} analyst", expanded=True):
            fact = ledger[opening["evidence_id"]]
            st.markdown(f"**Opening · {opening['stance'].capitalize()}**")
            st.markdown(fact.statement)
            render_research_citation(fact)
            if opening["question"]:
                st.text(opening["question"])
            response = ledger[reply["evidence_id"]]
            st.markdown(f"**Reply to {RESPONDS_TO[role]} · {reply['reply'].capitalize()}**")
            st.markdown(response.statement)
            render_research_citation(response)
            if reply["question"]:
                st.text(reply["question"])
    judge = debate["judge"]
    with st.container(border=True):
        st.subheader("Judge’s decision")
        st.markdown(f"**{judge['decision'].capitalize()}**")
        for field in ("new_evidence_id", "prior_evidence_id"):
            fact = ledger[judge[field]]
            st.markdown(fact.statement)
            render_research_citation(fact)
        objection = judge["strongest_objection"]
        st.markdown(f"**Strongest objection · {objection.title()} analyst**")
        objection_reply = debate["replies"][objection]
        objection_fact = ledger[objection_reply["evidence_id"]]
        st.markdown(objection_fact.statement)
        if objection_reply["question"]:
            st.text(objection_reply["question"])
        render_research_citation(objection_fact)
        if judge["question"]:
            st.markdown("**What would change the view**")
            st.text(judge["question"])
    return True


def load_reliance_debate(now):
    check = json.loads(RELIANCE_DEBATE_CHECK.read_text(encoding="utf-8-sig"))
    return run_reliance_debate(check, now)


def render_reliance_shock(now):
    st.header("Review a Reliance market shock")
    st.caption("Paste a claim or a short document. Use one dated claim per line. "
               "The examples show the supported formats for repayments, repo-rate changes, and the GST disclosure.")
    with st.container(horizontal=True):
        for label, example in (
            ("Repayment", EXAMPLE), ("Simulated rumour", RUMOUR), ("RBI rate hike", RATE_EXAMPLE),
            ("GST disclosure", TAX_EXAMPLE),
        ):
            st.button(label, on_click=st.session_state.__setitem__, args=("reliance_shock_item", example))
    with st.form("reliance_shock"):
        item = st.text_area("Feed item", key="reliance_shock_item", max_chars=2_000)
        submitted = st.form_submit_button("Verify and rerun", type="primary", key="review_reliance_shock")
    if submitted:
        st.session_state.pop("reliance_shock_review", None)
        try:
            baseline = load_reliance_debate(now)["thesis"]
        except (OSError, KeyError, TypeError, ValueError):
            st.warning("A verified Reliance baseline is required to rerun the analysis.")
            return
        try:
            with st.spinner("Checking official documents…"):
                outcomes = review_reliance_shock(item, now)
        except ValueError as exc:
            st.warning(str(exc))
        else:
            st.session_state["reliance_shock_review"] = (baseline, outcomes)

    if "reliance_shock_review" not in st.session_state:
        return
    baseline, outcomes = st.session_state["reliance_shock_review"]
    render_shock_results(baseline, shock_thesis(baseline, outcomes), outcomes)


def render_shock_results(baseline, updated, outcomes, *, corroboration_url=None):
    st.subheader("Verification results")
    for outcome in outcomes:
        status = {
            "accepted": "Accepted",
            "contradicted": "Excluded · Contradicted by source",
            "unverified": "Excluded · Unverified",
            "excluded": "Excluded · Unverified or unsupported text",
        }[outcome.status]
        if outcome.status == "accepted":
            st.success(f"{status} · {outcome.reason}")
        else:
            st.warning(f"{status} · {outcome.reason}")
        st.text(outcome.text)
        if outcome.source_url:
            date_label = f" · {outcome.day:%d %b %Y}" if outcome.day else ""
            label = "Candidate official source" if outcome.status == "unverified" else outcome.locator
            st.caption(f"[{label}{date_label}]({outcome.source_url})")
        if corroboration_url and outcome.status == "accepted" and outcome.kind == "corporate":
            st.caption(f"[Counterparty corroboration · Industrial validation section]({corroboration_url})")
    before, after = st.columns(2)
    with before, st.container(border=True):
        st.subheader("Before")
        st.markdown(baseline)
    with after, st.container(border=True):
        st.subheader("After")
        st.markdown(updated)
        if updated == baseline:
            st.caption("The review added no verified evidence to the thesis.")
        else:
            st.caption("The new evidence changes the research thesis. The 20-session forecast uses price history and stays fixed.")


def render_company_forecast(ticker, now):
    instrument = COMPANIES[ticker].instrument
    st.header(f"Will {instrument.name} beat NIFTY 50 over the next {HORIZON} trading sessions?")
    st.markdown(f"The estimate uses how often the company’s price return beat NIFTY 50 across past "
                f"{HORIZON}-session windows. Returns exclude dividends.")
    st.caption(f"[Company price and volume history]({instrument.source_url}) · [NIFTY 50 price history]({BENCHMARK.source_url})")
    try:
        report = json.loads(local_forecast_path(ticker).read_text(encoding="utf-8"))
        session = date.fromisoformat(report["session"])
        estimate = report["probability"]
        holdout = report["holdout"]
        brier = holdout["brier_score"]
        neutral = holdout["neutral_brier_score"]
        source_ticker = report.get("ticker", "RELIANCE")
        if source_ticker != ticker or report["method"] != METHOD or not 0 <= estimate <= 1:
            raise ValueError("Regenerate the forecast with the current method.")
    except FileNotFoundError:
        st.info("Forecast unavailable here. The estimate and backtest are available in the local research desk.")
        return
    except (OSError, ValueError, TypeError, KeyError):
        st.warning("Forecast unavailable. The saved local report could not be read.")
        return

    status = session_freshness(session, latest_expected_session(now))
    if "close" in report:
        volume = f"{report['volume']:,} shares" if report["volume"] is not None else "Unavailable"
        st.caption(f"Local observation · {session:%d %b %Y} · ₹{report['close']:,.2f} close · {volume} volume")
    if status != "latest_expected_close":
        st.warning(f"Forecast unavailable · {SESSION_LABELS[status]}. Last forecast session was {session:%d %b %Y}.")
        return

    st.metric("Estimated chance of outperformance", f"{estimate:.1%}")
    st.markdown(f"**Forecast date** · {session:%d %b %Y} close. "
                f"Score it at the close of the {HORIZON}th NSE trading session after that date.")
    st.caption(f"The company outperformed in {report['historical_wins']} of {report['historical_windows']} "
               "complete historical windows. The estimate adds one win and one loss to smooth that frequency.")
    st.subheader("How it did on later dates")
    st.markdown(f"The backtest scored **{holdout['predictions']} forecasts** from "
                f"{holdout['first_origin']} through {holdout['last_maturity']}, using only results available at each forecast date.")
    st.markdown(f"**Brier score** · {brier:.3f} versus {neutral:.3f} for a flat 50% estimate. Lower is better.")
    if brier >= neutral:
        st.info("The historical-frequency method did not beat the flat 50% baseline in this backtest.")
    st.caption("A small backtest gives limited evidence about how well the estimate will work in future markets.")


def render_company_evidence(documents, now):
    st.subheader("Issuer sources")
    for document in documents:
        if document.visible(now):
            with st.container(border=True):
                st.markdown(f"**{document.title}**")
                st.caption(f"Published {document.published:%d %b %Y}")
                if document.finding:
                    st.markdown(document.finding)
                st.link_button(f"Open {document.title.lower()}", document.url)


def render_research_feed(ticker, now):
    st.subheader("Macro events")
    for event in MACRO:
        if event.visible(now):
            st.markdown(f"**{event.published:%d %b %Y} · {event.title}**")
            st.markdown(event.finding)
            st.link_button(f"Open {event.title}", event.url)

    st.subheader("Regulatory news")
    if st.button("Refresh SEBI headlines", key=f"rss_{ticker}"):
        with st.spinner("Reading SEBI’s RSS feed…"):
            try:
                st.session_state["regulatory_feed"] = fetch_regulatory_feed(now)
            except (OSError, ValueError, SyntaxError):
                st.session_state["regulatory_feed"] = None
    entries = st.session_state.get("regulatory_feed")
    if entries:
        for day, title, url in entries:
            st.text(f"{day:%d %b} · {title}")
            st.link_button("Open SEBI item", url)
    elif "regulatory_feed" in st.session_state:
        st.info("Feed unavailable or no dated items at this cutoff.")
    st.caption(f"[SEBI RSS]({FEED_URL}) · Headlines stay outside the thesis until the underlying evidence is checked.")

    if ticker != "RELIANCE":
        st.subheader("News or social claim")
        with st.form(f"unverified_feed_{ticker}"):
            st.text_area("Paste a headline or post", max_chars=2_000,
                         placeholder="Example: A post claims this share is guaranteed to rise.")
            if st.form_submit_button("Review claim"):
                st.warning("Unverified. This feed item did not enter the company evidence or forecast.")


def render_watchlist_company(ticker, now):
    company = COMPANIES[ticker]
    st.title(company.instrument.name)
    st.caption(f"NSE · {ticker} · {company.sector} · Benchmark NIFTY 50")
    evidence, debate, forecast, shock, portfolio, feed = st.tabs(RESEARCH_TABS)
    with evidence:
        render_company_evidence(company.evidence, now)
    with debate:
        render_peer_debate(ticker, now)
    with forecast:
        render_company_forecast(ticker, now)
    with shock:
        render_peer_shock(ticker, now)
    with portfolio:
        render_paper_portfolio(now)
    with feed:
        render_research_feed(ticker, now)


def render_peer_debate(ticker, now):
    debate = DEBATES[ticker]
    if not debate.available(now):
        st.warning("The debate is unavailable until all cited evidence is public.")
        return
    st.caption(f"Q2 FY27 · Evidence through {debate.cutoff:%d %b %Y} · Rules-based review")
    if (now.date() - debate.cutoff).days > FILING_MAX_AGE_DAYS:
        st.warning("Historical debate. The evidence is past the desk’s 120-day age limit.")
    roles = ("Upside", "Downside", "Risk")
    for role, argument, opposing in zip(roles, debate.arguments, (1, 0, 0)):
        with st.expander(f"{role} analyst", expanded=True):
            st.markdown(f"**{argument.fact}** {argument.inference}")
            st.caption(f"[{argument.locator}]({argument.source.url})")
            target = debate.arguments[opposing]
            st.markdown(f"**Reply to {roles[opposing].lower()}** · {argument.reply}")
            st.caption(f"[Evidence under discussion · {target.locator}]({target.source.url})")
    with st.container(border=True):
        st.subheader("Judge’s decision")
        st.markdown(debate.thesis)
        st.caption(" · ".join(
            f"[{role} evidence]({argument.source.url})" for role, argument in zip(roles, debate.arguments)
        ))
        st.markdown(f"**Strongest objection** · {debate.strongest_objection}")
        st.markdown(f"**What would change the view** · {debate.revision_trigger}")


def render_peer_shock(ticker, now):
    company = COMPANIES[ticker]
    debate = DEBATES[ticker]
    event = EVENTS[ticker]
    st.header(f"Market shock · {company.instrument.name}")
    st.caption("Paste one dated claim per line. The examples show the formats for the registered announcement and RBI repo-rate changes.")
    item_key = f"shock_item_{ticker}"
    result_key = f"shock_review_{ticker}"
    with st.container(horizontal=True):
        for label, example in (
            ("Company announcement", event.example),
            ("RBI rate hike", RATE_EXAMPLE),
            ("Simulated rumour", f"A social post guarantees that {ticker} will double this month."),
        ):
            st.button(label, key=f"{label}_{ticker}", on_click=st.session_state.__setitem__, args=(item_key, example))
    with st.form(f"shock_form_{ticker}"):
        item = st.text_area("Feed item", key=item_key, max_chars=2_000)
        submitted = st.form_submit_button("Verify and rerun", type="primary", key=f"review_shock_{ticker}")
    if submitted:
        st.session_state.pop(result_key, None)
        if not debate.available(now):
            st.warning("A dated company baseline is required to rerun the analysis.")
            return
        try:
            with st.spinner("Checking official documents…"):
                st.session_state[result_key] = review_peer_shock(ticker, item, now)
        except ValueError as exc:
            st.warning(str(exc))
    if result_key in st.session_state:
        baseline = debate.thesis
        outcomes = st.session_state[result_key]
        render_shock_results(baseline, peer_shock_thesis(ticker, baseline, outcomes), outcomes,
                             corroboration_url=event.corroboration_url)


def format_rupees(value):
    return f"₹{value:,.2f}"


def render_paper_portfolio(now):
    st.header("Paper portfolio")
    st.caption("Virtual cash and simulated holdings. Educational use only.")
    mode = st.radio("Portfolio inputs", ["Latest saved forecasts", "Sample selloff"], horizontal=True, key="paper_mode")
    if mode == "Sample selloff":
        st.info("Sample inputs. The three probabilities and the selloff are hypothetical.")
        candidates = sample_candidates()
    else:
        st.caption("Uses local forecasts and closing prices for the latest verified NSE session.")
        candidates = read_candidates(now)
    portfolio = allocate(candidates)

    capital, invested, cash = st.columns(3)
    capital.metric("Starting equity", format_rupees(portfolio.capital))
    invested.metric("Simulated holdings", format_rupees(portfolio.capital - portfolio.cash))
    cash.metric("Cash", format_rupees(portfolio.cash))
    st.caption(f"Limits · {POSITION_LIMIT:.0%} per company · {SECTOR_LIMIT:.0%} per sector · "
               f"Pause at {DRAWDOWN_LIMIT:.0%} drawdown. Estimates must be above 50% to qualify.")
    st.table([
        {
            "Company": position.candidate.ticker,
            "Sector": position.candidate.sector,
            "Estimate": f"{position.candidate.probability:.1%}" if position.candidate.probability is not None else "Unavailable",
            "Allocation": format_rupees(position.value),
            "Weight": f"{position.value / portfolio.capital:.0%}",
            "Reason": position.reason,
        }
        for position in portfolio.positions
    ], alt="Allocation and reason for each company in the paper portfolio.")

    st.subheader("Selloff stress test")
    with st.form("paper_stress"):
        sector = st.selectbox("Apply the selloff to", ["All sectors", *dict.fromkeys(c.sector for c in candidates)])
        decline = st.slider("Price decline (%)", min_value=0, max_value=100, value=30, step=1)
        submitted = st.form_submit_button("Run stress test", type="primary", key="run_paper_stress")
    if submitted:
        affected = None if sector == "All sectors" else sector
        result = stress(portfolio, decline, sector=affected)
        st.session_state["paper_stress_result"] = (mode, portfolio, sector, decline, result)

    saved = st.session_state.get("paper_stress_result")
    if saved is None or saved[:2] != (mode, portfolio):
        return
    _, _, tested_sector, tested_decline, result = saved
    st.caption(f"Scenario · {tested_sector} down {tested_decline}% · Cash unchanged · No trading costs")
    loss, equity, drawdown = st.columns(3)
    loss.metric("Simulated loss", format_rupees(portfolio.capital - result.ending_equity))
    equity.metric("Ending equity", format_rupees(result.ending_equity))
    drawdown.metric("Drawdown from starting equity", f"{result.drawdown:.2%}")
    changes = {position.candidate.ticker: change for position, change in result.changes}
    st.table([
        {"Company": position.candidate.ticker, "Contribution": format_rupees(changes.get(position.candidate.ticker, 0))}
        for position in portfolio.positions
    ], alt="Contribution of each company to the simulated portfolio loss.")
    if result.paused:
        next_allocation = allocate(candidates, capital=result.ending_equity, paused=True)
        st.warning(f"New positions paused. The next simulated rebalance targets {format_rupees(next_allocation.cash)} in cash.")
    else:
        st.info(f"The {DRAWDOWN_LIMIT:.0%} drawdown threshold was not reached.")


def main():
    st.set_page_config(page_title="PromptWaves | Research desk", layout="wide")
    st.html(STYLE)
    brand = st.container()
    company = st.selectbox("Company", tuple(COMPANY_LABELS), key="company", width=320,
                           format_func=COMPANY_LABELS.__getitem__)
    if company == EQUITY.symbol:
        with brand:
            render_brand("Real company")
        render_reliance(datetime.now(IST))
    elif company in TICKERS:
        with brand:
            render_brand("Real company")
        render_watchlist_company(TICKERS[company], datetime.now(IST))
    else:
        with brand:
            render_brand("Fictional practice data")
        render_practice(company)
    st.html('<footer class="pw-footer">Educational paper research. No investment recommendations or real trades.</footer>')


def render_practice(company):
    scenarios = st.session_state.setdefault("scenarios", {})
    scenario = scenarios.get(company)
    baseline = analyze(company)
    current = scenario["updated"] if scenario is not None else baseline
    render_header(current)
    overview, evidence, debate, shock = st.tabs(["Overview", "Evidence", "Analyst debate", "Market shock"])
    with overview:
        render_overview(current)
    with evidence:
        render_evidence(current)
    with debate:
        render_debate(current, baseline)
    with shock:
        render_shock(company, scenarios)


if __name__ == "__main__":
    main()
