"""Streamlit judging interface for the PromptWaves research desk."""

from dataclasses import replace
from datetime import date, datetime
from html import escape
import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError

from debate_cli import replay_practice_debate, run_debate
from company_sources import COMPANIES, MACRO, TICKERS, local_forecast_path
from desk import PRACTICE_COMPANIES, analyze
from fact_check import fact_id, results_summary
from forecast_cli import HORIZON, METHOD, forecast_bars, report_for_company
from filing_research import FILING_FEEDS, refresh_company
from live_filing_debate import RESPONDS_TO, run_live_debate
from market_sources import (
    BENCHMARK,
    EQUITY,
    EXCHANGE_FILING_PAGE,
    FILING_DATE,
    FILING_LOCATOR,
    FILING_MAX_AGE_DAYS,
    IST,
    Instrument,
    latest_expected_session,
    session_freshness,
)
from nse_directory import Listing, NSE_EQUITY_PAGE, RESULT_LIMIT, load_equity_directory, search_equities
from nse_debate import prepare_debate
from nse_debate_history import DebateHistory, evidence_rows
from nse_discovery import (
    ANNOUNCEMENTS_PAGE, FILING_DAYS, NEWS_DAYS, REPORTS_PAGE,
    competing_news_names, discover_filings, latest_equity_report, read_equity_report, search_news,
)
from nse_filing_evidence import verify_nse_filing
from practice_shock import correction_document, review_feed, sample_rumour
from paper_portfolio import (
    DRAWDOWN_LIMIT, POSITION_LIMIT, SECTOR_LIMIT, allocate, read_candidates, sample_candidates, stress,
)
from portfolio_forecasts import PORTFOLIO_UNIVERSE, build_forecast_portfolio
from portfolio_risk import MAX_POSITION, MAX_SECTOR, MIN_CASH
from portfolio_shocks import RULES as PAPER_SHOCK_RULES, ShockBook, apply_portfolio_shock
from peer_debate import DEBATES
from peer_shock import EVENTS, peer_shock_thesis, review_peer_shock, review_shock_claims
from reliance_debate import SIGNALS, run_reliance_debate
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
    evidence, debate, forecast, shock, portfolio, feed = st.tabs(
        RESEARCH_TABS, key="watchlist_research_tab", on_change="rerun",
    )
    with evidence:
        render_filing_discovery("RELIANCE")
        render_reliance_evidence(now)
        render_company_evidence(COMPANIES["RELIANCE"].evidence[1:], now, heading="Saved reference filings")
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
    if render_live_filing_debate("RELIANCE", now):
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


@st.cache_data(ttl=900, max_entries=8, show_spinner=False)
def check_company_filings(ticker):
    return refresh_company(ticker, datetime.now(IST), live=True)


def render_filing_discovery(ticker):
    st.header("Live filing discovery")
    st.caption(f"[Official issuer announcements]({FILING_FEEDS[ticker]})")
    checks = st.session_state.setdefault("filing_checks", {})
    verified = st.session_state.setdefault("verified_filings", {})
    refresh = st.button("Refresh evidence", key=f"refresh_filing_{ticker}", type="primary")
    if refresh:
        check_company_filings.clear(ticker)
    if refresh or ticker not in checks:
        try:
            with st.spinner("Checking the issuer’s announcement feed…"):
                check = check_company_filings(ticker)
        except (OSError, ValueError):
            check = None
        checks[ticker] = check
        previous = verified.get(ticker)
        if check and check.findings and (not previous or check.filing.published >= previous.filing.published):
            verified[ticker] = check

    latest = checks[ticker]
    current = verified.get(ticker)
    if latest is None:
        st.warning("The issuer feed could not be checked.")
    else:
        st.caption(f"Issuer feed checked {latest.checked_at:%d %b %Y at %H:%M} IST")
        if latest.warning:
            st.warning(latest.warning)
        elif not latest.recent:
            st.info("The issuer feed returned no eligible dated filings.")
        if latest.recent:
            with st.expander("Recent filings from the issuer"):
                for filing in latest.recent:
                    st.link_button(f"{filing.published:%d %b %Y} · {filing.title}", filing.url)
    if current:
        if latest is None or latest.digest != current.digest:
            st.info("Showing the last verified filing for this session.")
        elif latest.recent[0].url != current.filing.url:
            st.info("Newer listings did not yield verified findings. The debate uses the filing below.")
        st.subheader("Verified filing evidence")
        st.text(current.filing.title)
        st.caption(f"Published {current.filing.published:%d %b %Y} · Checked {current.checked_at:%d %b %Y at %H:%M} IST")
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


def render_live_filing_debate(ticker, now):
    current = st.session_state.get("verified_filings", {}).get(ticker)
    if not current:
        return False
    if (now.date() - current.filing.published).days > FILING_MAX_AGE_DAYS:
        st.warning("The verified filing is outside the freshness window for a live debate.")
        return False
    if len(current.findings) < 2:
        st.info("A live debate needs at least two verified findings from the filing.")
        return False
    st.caption(f"Fresh research input · Filing dated {current.filing.published:%d %b %Y}")
    key = research_gemini_key()
    if not key:
        st.info("The new findings are ready. A server-side Gemini key is needed for a fresh debate. The dated baseline appears below.")
        return False
    snapshot_id = current.filing.url, current.digest
    debates = st.session_state.setdefault("live_filing_debates", {})
    saved = debates.get(ticker)
    if (saved is None or saved[0] != snapshot_id) and st.button("Run live analyst debate", key=f"run_live_{ticker}"):
        progress = st.empty()
        try:
            with st.spinner("Running the analyst roles and judge…"):
                debate = run_live_debate(key, COMPANIES[ticker].instrument.name, current.findings,
                                         progress=progress.caption)
        except HTTPError as exc:
            st.error(f"Gemini request failed (HTTP {exc.code}). The dated baseline appears below.")
        except (OSError, ValueError, TypeError, KeyError):
            st.error("Live debate could not be completed or verified. The dated baseline appears below.")
        else:
            saved = snapshot_id, debate
            debates[ticker] = saved
        finally:
            progress.empty()
    if not saved or saved[0] != snapshot_id:
        return False

    render_verified_debate(saved[1])
    return True


def render_verified_debate(debate):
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
            extra = debate.get("expanded_context", {}).get(role, ())
            if extra:
                st.caption("Additional filing context reviewed")
                for evidence_id in extra:
                    render_research_citation(ledger[evidence_id])
    judge = debate["judge"]
    with st.container(border=True):
        st.subheader("Judge’s decision")
        st.markdown(f"**{judge['decision'].capitalize()}**")
        st.caption("Evidence carrying the most weight")
        fact = ledger[judge["evidence_id"]]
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
        if judge.get("uncertainty"):
            st.markdown("**What’s still uncertain**")
            st.text(judge["uncertainty"])
        elif judge["question"]:
            st.markdown("**What would change the view**")
            st.text(judge["question"])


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
            with st.spinner("Checking official documents…"):
                outcomes = review_reliance_shock(item, now)
        except ValueError as exc:
            st.warning(str(exc))
        else:
            try:
                baseline = load_reliance_debate(now)["thesis"]
            except (OSError, KeyError, TypeError, ValueError):
                baseline = None
            st.session_state["reliance_shock_review"] = (baseline, outcomes)
            update_paper_shock(outcomes, now, "reliance_shock_review")

    if "reliance_shock_review" not in st.session_state:
        return
    baseline, outcomes = st.session_state["reliance_shock_review"]
    if baseline is None:
        render_shock_claims(outcomes)
        st.warning("The Reliance baseline is unavailable for the thesis comparison.")
    else:
        render_shock_results(baseline, shock_thesis(baseline, outcomes), outcomes)
    render_paper_shock("reliance_shock_review")


def render_shock_claims(outcomes, *, corroboration_url=None):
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


def render_shock_results(baseline, updated, outcomes, *, corroboration_url=None):
    render_shock_claims(outcomes, corroboration_url=corroboration_url)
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


def current_shock_book(expected):
    book = st.session_state.get("paper_shock_book")
    return book if book is not None and book.snapshot.session == expected else None


def update_paper_shock(outcomes, now, review_key):
    if not local_yahoo_enabled():
        return
    book = current_shock_book(latest_expected_session(now))
    result = apply_portfolio_shock(book, outcomes) if book else None
    if result is not None and result.after is not book:
        st.session_state["paper_shock_book"] = result.after
    st.session_state[f"{review_key}:paper"] = result


def render_paper_shock(review_key):
    if not local_yahoo_enabled() or f"{review_key}:paper" not in st.session_state:
        return
    st.subheader("Paper portfolio impact")
    result = st.session_state[f"{review_key}:paper"]
    if result is None:
        st.info("Build the current snapshot in Paper portfolio, then submit the claim again.")
        return
    st.caption(f"Paper snapshot for the {result.before.session:%d %b %Y} NSE close.")
    st.info(result.message)
    for event in result.new_events:
        rule = PAPER_SHOCK_RULES[event.kind]
        scope = rule.ticker or "each equity holding"
        st.caption(f"Simulated trim of {rule.reduction:.0%} of {scope} · "
                   f"[{rule.label}, {event.day:%d %b %Y}]({event.source_url})")
    if result.before is result.after.snapshot:
        return
    render_weight_comparison(result.before.portfolio, result.after.snapshot.portfolio, shock=True)
    st.caption(f"Historical drawdown · {result.before.historical_drawdown:.2%} before · "
               f"{result.after.snapshot.historical_drawdown:.2%} after")


def render_weight_comparison(before, after, *, shock=False):
    old_weights = {p.candidate.ticker: p.value / before.capital for p in before.positions}
    new_weights = {p.candidate.ticker: p.value / after.capital for p in after.positions}
    current_notes = {p.candidate.ticker: p.reason for p in after.positions}
    changes = []
    tickers = sorted(old_weights.keys() | new_weights.keys())
    links = []
    for ticker in tickers:
        old, new = old_weights.get(ticker, 0), new_weights.get(ticker, 0)
        if ticker not in old_weights:
            changes.append((f"{ticker} (added)", old, new, f"Added to the list. {current_notes[ticker]}"))
        elif ticker not in new_weights:
            changes.append((f"{ticker} (removed)", old, new, "Removed from the company list and excluded from the new allocation."))
        elif old != new:
            action = "Trimmed after the verified shock." if shock else "Weight recalculated on rebuild."
            changes.append((ticker, old, new, f"{action} {current_notes[ticker]}"))
        else:
            continue
        links.append(ticker)
    old_cash, new_cash = before.cash / before.capital, after.cash / after.capital
    cash_note = ("More of the portfolio stayed in cash." if new_cash > old_cash else
                 "The rebuilt portfolio invested more overall." if new_cash < old_cash else "Cash weight stayed the same.")
    render_portfolio_companies([
        {"Company": ticker, "Before": f"{old:.2%}", "After": f"{new:.2%}",
         "Change (pp)": f"{(new - old) * 100:+.2f}", "Why it changed": note}
        for ticker, old, new, note in changes
    ], key="shock_comparison_company" if shock else "rebuild_comparison_company",
       alt="Changed company weights before and after the update.", tickers=tuple(links))
    st.caption(f"Paper cash · {old_cash:.2%} → {new_cash:.2%} · {cash_note}")


def local_yahoo_enabled():
    return st.get_option("server.address") in ("127.0.0.1", "::1", "localhost")


@st.cache_data(max_entries=4, show_spinner=False)
def forecast_benchmark(expected):
    return {day: close for day, (close, _) in forecast_bars(BENCHMARK.symbol, expected).items()}


@st.cache_data(max_entries=128, show_spinner=False)
def generate_nse_forecast(ticker, price_symbol, expected, _as_of):
    benchmark = forecast_benchmark(expected)
    bars = forecast_bars(price_symbol, expected)
    return report_for_company(ticker, bars, benchmark, _as_of, expected)


def render_company_forecast(ticker, now, *, instrument=None, on_demand=False):
    instrument = instrument or COMPANIES[ticker].instrument
    st.header(f"Will {instrument.name} beat NIFTY 50 over the next {HORIZON} trading sessions?")
    st.markdown(f"The estimate uses how often the company’s price return beat NIFTY 50 across past "
                f"{HORIZON}-session windows. Returns exclude dividends.")
    st.caption(f"[Company price and volume history]({instrument.source_url}) · [NIFTY 50 price history]({BENCHMARK.source_url})")
    expected = latest_expected_session(now)
    if on_demand:
        if not local_yahoo_enabled():
            st.info("Yahoo Finance forecasts are available in the local app.")
            return
        if expected is None:
            st.warning("Forecast unavailable. The NSE calendar cannot verify the latest completed session.")
            return
        try:
            with st.spinner("Checking Yahoo Finance forecast…"):
                report = generate_nse_forecast(ticker, instrument.symbol, expected, now)
        except ValueError as error:
            st.warning(f"Forecast unavailable. {error}")
            return
    try:
        if not on_demand:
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
        st.info("No local forecast is available for this company. A report requires matching company and NIFTY 50 "
                "closes and enough historical trading windows.")
        return
    except (OSError, ValueError, TypeError, KeyError):
        st.warning("Forecast unavailable. The saved local report could not be read.")
        return

    status = session_freshness(session, expected)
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


def render_company_evidence(documents, now, *, heading="Issuer sources"):
    st.subheader(heading)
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
    evidence, debate, forecast, shock, portfolio, feed = st.tabs(
        RESEARCH_TABS, key="watchlist_research_tab", on_change="rerun",
    )
    with evidence:
        if ticker in FILING_FEEDS:
            render_filing_discovery(ticker)
        heading = "Saved reference filings" if ticker in FILING_FEEDS else "Issuer sources"
        render_company_evidence(company.evidence, now, heading=heading)
    with debate:
        if ticker not in FILING_FEEDS or not render_live_filing_debate(ticker, now):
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
                outcomes = review_peer_shock(ticker, item, now)
        except ValueError as exc:
            st.warning(str(exc))
        else:
            st.session_state[result_key] = outcomes
            update_paper_shock(outcomes, now, result_key)
    if result_key in st.session_state:
        baseline = debate.thesis
        outcomes = st.session_state[result_key]
        render_shock_results(baseline, peer_shock_thesis(ticker, baseline, outcomes), outcomes,
                             corroboration_url=event.corroboration_url)
        render_paper_shock(result_key)


def format_rupees(value):
    return f"₹{value:,.2f}"


def open_portfolio_company(key, tickers):
    row = st.session_state[key].row
    if 0 <= row < len(tickers) and tickers[row]:
        symbol = tickers[row]
        st.session_state["portfolio_evidence_symbol"] = symbol
        st.session_state[f"nse_research_tabs:{symbol}"] = "Evidence"


def return_to_portfolio():
    st.session_state.pop("portfolio_evidence_symbol", None)
    selected = st.session_state.get("nse_search_result")
    tab_key = f"nse_research_tabs:{selected}" if selected else "watchlist_research_tab"
    st.session_state[tab_key] = "Paper portfolio"


def render_portfolio_companies(rows, *, key, alt, tickers=None):
    if not rows:
        return
    if tickers is None:
        tickers = tuple(row["Company"] for row in rows)
    st.dataframe(
        rows,
        hide_index=True,
        alt=alt,
        column_config={
            "Company": st.column_config.ButtonColumn(
                "Company", key=key, type="tertiary", help="Open the company's Evidence tab",
                on_click=open_portfolio_company, args=(key, tickers),
            ),
        },
    )


def portfolio_listing(symbol):
    try:
        directory = load_equity_directory()
    except (OSError, ValueError):
        directory = None
    if directory is not None:
        listing = next((item for item in directory.listings if item.symbol == symbol), None)
        if listing is not None:
            competitors = st.session_state.setdefault("nse_news_competitors", {})
            if symbol not in competitors:
                competitors[symbol] = competing_news_names(listing.name, (item.name for item in directory.listings))
            return listing
    company = COMPANIES.get(symbol)
    return Listing(symbol, company.instrument.name if company else symbol)


def render_paper_portfolio(now):
    st.header("Paper portfolio")
    st.caption("Virtual cash and simulated holdings. Educational use only.")
    live_mode = f"{len(PORTFOLIO_UNIVERSE)}-company Yahoo snapshot"
    options = ["Latest saved forecasts", "Sample selloff"]
    if local_yahoo_enabled():
        options.insert(0, live_mode)
    mode = st.radio("Portfolio inputs", options, horizontal=True, key="paper_mode", persist_state="page")
    if mode == live_mode:
        render_forecast_portfolio(now)
        return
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
    render_portfolio_companies([
        {
            "Company": position.candidate.ticker,
            "Sector": position.candidate.sector,
            "Estimate": f"{position.candidate.probability:.1%}" if position.candidate.probability is not None else "Unavailable",
            "Allocation": format_rupees(position.value),
            "Weight": f"{position.value / portfolio.capital:.0%}",
            "Reason": position.reason,
        }
        for position in portfolio.positions
    ], key="paper_allocation_company", alt="Allocation and reason for each company in the paper portfolio.")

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
    render_portfolio_companies([
        {"Company": position.candidate.ticker, "Contribution": format_rupees(changes.get(position.candidate.ticker, 0))}
        for position in portfolio.positions
    ], key="paper_stress_company", alt="Contribution of each company to the simulated portfolio loss.")
    if result.paused:
        next_allocation = allocate(candidates, capital=result.ending_equity, paused=True)
        st.warning(f"New positions paused. The next simulated rebalance targets {format_rupees(next_allocation.cash)} in cash.")
    else:
        st.info(f"The {DRAWDOWN_LIMIT:.0%} drawdown threshold was not reached.")


def edit_portfolio_universe():
    universe = st.session_state.setdefault("paper_portfolio_universe", PORTFOLIO_UNIVERSE.copy())
    with st.expander("Edit companies"):
        with st.form("paper_nse_search"):
            query = st.text_input("Search NSE by name or ticker", key="paper_nse_query", max_chars=100)
            search = st.form_submit_button("Search NSE", key="paper_nse_submit")
        if search:
            st.session_state.pop("paper_nse_matches", None)
            if query.strip():
                try:
                    with st.spinner("Checking the NSE equity directory…"):
                        directory = load_equity_directory()
                        st.session_state["paper_nse_matches"] = search_equities(directory.listings, query)
                except (OSError, ValueError):
                    st.warning("The NSE equity directory could not be loaded.")
        matches = {listing.symbol: listing for listing in st.session_state.get("paper_nse_matches", ())}
        if matches:
            ticker = st.selectbox("Search results", tuple(matches), key="paper_nse_pick",
                                  format_func=lambda symbol: matches[symbol].label)
            if ticker in universe:
                st.caption(f"{ticker} is already on the portfolio list.")
            elif ticker is not None:
                sector = PORTFOLIO_UNIVERSE.get(ticker)
                if sector is None:
                    sectors = sorted(set(PORTFOLIO_UNIVERSE.values()) | {
                        "Chemicals", "Consumer discretionary", "Financial services", "Healthcare",
                        "Industrials", "Metals and mining", "Real estate", "Utilities", "Other",
                    })
                    sector = st.selectbox("Risk sector", sectors, index=None, key=f"paper_sector:{ticker}",
                                          help="Choose the grouping used for the 30% sector cap.")
                if st.button("Add company", key="paper_add_company", disabled=sector is None):
                    universe[ticker] = sector
        elif "paper_nse_matches" in st.session_state:
            st.info("No NSE companies matched that search.")

        if universe:
            removed = st.multiselect("Companies to remove", sorted(universe), key="paper_remove_selection")
            if st.button("Remove selected companies", key="paper_remove_companies", disabled=not removed):
                for ticker in removed:
                    universe.pop(ticker)
                st.rerun()
        st.caption(f"{len(universe)} companies selected for the next build.")
    return universe


def render_forecast_portfolio(now):
    expected = latest_expected_session(now)
    if expected is None:
        st.warning("The NSE calendar cannot verify the latest completed session.")
        return
    st.caption(f"Completed NSE session · {expected:%d %b %Y} · "
               f"[Yahoo Finance NIFTY 50 history]({BENCHMARK.source_url})")
    universe = edit_portfolio_universe()
    book = current_shock_book(expected)
    if book is not None:
        built = {p.candidate.ticker: p.candidate.sector for p in book.snapshot.portfolio.positions}
        if built != universe:
            st.info("Company list edited. Rebuild to apply your changes to the current allocation.")
    if st.button("Build portfolio" if book is None else "Rebuild portfolio", key="build_forecast_portfolio"):
        try:
            with st.spinner("Checking Yahoo Finance histories and calculating paper allocations…"):
                snapshot = build_forecast_portfolio(now, load_bars=forecast_bars, universe=universe)
        except (OSError, ValueError) as error:
            st.warning(f"Portfolio unavailable. {error}")
        else:
            updated = apply_portfolio_shock(ShockBook(snapshot), book.events).after if book is not None else ShockBook(snapshot)
            st.session_state["paper_rebuild_comparison"] = (expected, book.snapshot.portfolio, updated.snapshot.portfolio) if book else None
            st.session_state["paper_shock_book"] = book = updated
    if book is None:
        return

    snapshot = book.snapshot
    for event in book.events:
        rule = PAPER_SHOCK_RULES[event.kind]
        st.caption(f"Applied paper risk rule · [{rule.label}, {event.day:%d %b %Y}]({event.source_url})")
    portfolio = snapshot.portfolio
    available = sum(position.candidate.probability is not None for position in portfolio.positions)
    st.markdown(f"**{available} of {len(portfolio.positions)} forecasts** available for the {expected:%d %b %Y} close.")
    if available < len(portfolio.positions):
        st.warning("Some forecasts are unavailable for this session. See the allocation notes below.")
    sectors = {}
    for position in portfolio.positions:
        sector = position.candidate.sector
        sectors[sector] = sectors.get(sector, 0) + position.value
    capital = portfolio.capital
    largest_position = max((position.value for position in portfolio.positions), default=0) / capital
    largest_sector = max(sectors.values(), default=0) / capital
    cash_weight = portfolio.cash / capital
    position_limit, sector_limit, cash_buffer, drawdown = st.columns(4)
    position_limit.metric("Largest position", f"{largest_position:.1%} / {MAX_POSITION:.0%}")
    sector_limit.metric("Largest sector", f"{largest_sector:.1%} / {MAX_SECTOR:.0%}")
    cash_buffer.metric("Paper cash", f"{cash_weight:.1%}", help=f"Minimum cash buffer {MIN_CASH:.0%}.")
    drawdown.metric("Historical drawdown", f"{snapshot.historical_drawdown:.1%} / {DRAWDOWN_LIMIT:.0%}")
    st.caption(f"Paper capital {format_rupees(capital)} · Unallocated cash {format_rupees(portfolio.cash)}")
    if snapshot.historical_drawdown_before > float(DRAWDOWN_LIMIT):
        st.info(f"The initial allocation had a {snapshot.historical_drawdown_before:.1%} historical drawdown. "
                "The engine reduced equity exposure and moved the difference to cash.")

    st.subheader("Allocation")
    st.caption("Select a company to open its Evidence tab.")
    render_portfolio_companies([
        {
            "Company": position.candidate.ticker,
            "Risk sector": position.candidate.sector,
            "Forecast": f"{position.candidate.probability:.1%}" if position.candidate.probability is not None else "Unavailable",
            "Weight": f"{position.value / capital:.2%}",
            "Allocation": format_rupees(position.value),
            "Why this weight": position.reason,
        }
        for position in sorted(portfolio.positions, key=lambda position: -position.value)
    ], key="forecast_allocation_company", alt="Forecast availability, allocations and sizing decisions for the selected companies.")

    comparison = st.session_state.get("paper_rebuild_comparison")
    if comparison and comparison[0] == expected:
        st.subheader("Last rebuild · Before and after")
        render_weight_comparison(comparison[1], comparison[2])

    st.subheader("Stress scenarios")
    st.table([
        {
            "Scenario": scenario.name,
            "Estimated impact": f"{-scenario.loss_fraction:+.2%}" if scenario.loss_fraction else "0.00%",
            "8% budget": "Exceeded" if scenario.exceeds_drawdown_budget else "Within budget",
        }
        for scenario in snapshot.scenarios
    ], alt="Estimated portfolio impact and drawdown-budget status for each stress scenario.")
    st.caption("Scenarios use the final paper allocation. Cash earns zero in these estimates.")


def render_nse_search():
    with st.form("nse_company_search", border=False):
        with st.container(horizontal=True, vertical_alignment="bottom"):
            query = st.text_input("Search NSE companies", placeholder="Company name or NSE ticker", max_chars=100)
            submitted = st.form_submit_button("Search", type="primary")

    if submitted:
        st.session_state["nse_search_result"] = None
        st.session_state["nse_search_matches"] = ()
        st.session_state["nse_search_status"] = None
        if query.strip():
            try:
                with st.spinner("Searching the NSE equity list…"):
                    directory = load_equity_directory()
            except (OSError, ValueError):
                st.session_state["nse_search_status"] = "unavailable"
            else:
                matches = search_equities(directory.listings, query)
                names = tuple(listing.name for listing in directory.listings)
                st.session_state["nse_search_matches"] = matches
                st.session_state["nse_news_competitors"] = {
                    listing.symbol: competing_news_names(listing.name, names) for listing in matches
                }
                st.session_state["nse_search_status"] = directory.downloaded_at, directory.stale

    status = st.session_state.get("nse_search_status")
    if status == "unavailable":
        st.warning("The NSE list could not be loaded. You can still choose a watchlist or practice company below.")
        return None
    if status is None:
        return None

    downloaded_at, stale = status
    downloaded = downloaded_at.astimezone(IST)
    st.caption(f"[NSE equity directory]({NSE_EQUITY_PAGE}) · Downloaded {downloaded:%d %b %Y at %H:%M} IST")
    if stale:
        st.warning("The NSE list could not be refreshed. Showing the previously downloaded list.")
    matches = {listing.symbol: listing for listing in st.session_state["nse_search_matches"]}
    if not matches:
        st.info("No matches. Try another company name or NSE ticker.")
        return None
    if len(matches) == RESULT_LIMIT:
        st.caption(f"Showing up to {RESULT_LIMIT} matches. Enter more of the name to narrow your search.")
    selected = st.selectbox("NSE search results", tuple(matches), index=None, key="nse_search_result",
                            format_func=lambda symbol: matches[symbol].label, placeholder="Select a company",
                            persist_state="page")
    return matches.get(selected)


@st.cache_data(ttl="10m", max_entries=128, show_spinner=False)
def check_nse_filings(symbol):
    return discover_filings(symbol, datetime.now(IST), include_results=True)


@st.cache_data(ttl="10m", max_entries=128, show_spinner=False)
def check_nse_attachment(listing, filing):
    return verify_nse_filing(listing, filing)


@st.cache_resource
def nse_debate_history():
    return DebateHistory()


@st.cache_data(ttl="10m", max_entries=8, show_spinner=False)
def check_nse_report(session):
    return read_equity_report(session)


@st.cache_data(ttl="10m", max_entries=128, show_spinner=False)
def check_company_news(name, competitors):
    return search_news(name, datetime.now(IST), competitors=competitors)


@st.fragment(parallel=True)
def render_nse_filings(listing):
    st.subheader("Filings and evidence")
    st.caption(f"[NSE Corporate Announcements]({ANNOUNCEMENTS_PAGE}) · Past {FILING_DAYS} days "
               f"· Results candidates from the past {FILING_MAX_AGE_DAYS} days")
    try:
        filings = check_nse_filings(listing.symbol)
    except (OSError, ValueError):
        st.warning("NSE announcements are currently unavailable.")
        return
    if not filings:
        st.info("No matching announcements or results candidates with PDF links were found.")
        return
    render_nse_filing_preview(listing, filings)


def render_nse_filing_preview(listing, filings):
    def filing_label(filing):
        category = "Financial results" if filing.results_candidate else filing.category
        return f"{filing.published:%d %b %Y, %H:%M} IST · {category}"

    filing = st.selectbox("Filing to verify", filings, format_func=filing_label,
                          key=f"nse_filing:{listing.symbol}", width=500)
    if filing is None:
        return
    st.link_button("Open original NSE attachment", filing.url)
    with st.spinner("Checking the issuer, date and filing evidence…"):
        checked = check_nse_attachment(listing, filing)

    if checked.document_date:
        st.caption(f"Issuer confirmed · Letter dated {checked.document_date:%d %b %Y} "
                   f"· Published on NSE {filing.published:%d %b %Y at %H:%M} IST")
    for note in checked.notes:
        if checked.document_date:
            st.caption(note)
        else:
            st.warning(note)
    for finding in checked.findings:
        with st.expander(finding.statement):
            for observation in finding.observations:
                st.markdown(f"{observation.period} {observation.ended:%d %b %Y} · "
                            f"**{observation.reported_value} {observation.unit}**")
            if not finding.observations and finding.passage:
                excerpt = finding.passage.excerpt or finding.passage.text
                if len(excerpt.split()) <= 15:
                    st.text(excerpt)
            st.link_button(finding.citation, finding.url)


@st.fragment(parallel=True)
def render_nse_debate(listing, refresh):
    st.subheader("NSE analyst debate")
    st.caption("Uses the latest verified financial results and up to two newer material updates.")
    history = nse_debate_history()
    previous = history.latest(listing.symbol)
    api_key = research_gemini_key()
    if not api_key and previous is None:
        st.info("A server-side Gemini key is required to run the debate.")
        return
    if previous is None and not st.button("Run NSE analyst debate", key=f"run_nse_debate:{listing.symbol}",
                                         type="primary"):
        return

    def collect():
        try:
            active_filings = check_nse_filings(listing.symbol)
        except (OSError, ValueError):
            return None, set()
        with st.spinner("Checking the available filings and selecting verified evidence…"):
            checks = tuple((filing, check_nse_attachment(listing, filing)) for filing in active_filings)
        packet = prepare_debate(checks)
        unavailable = {filing.url for filing, check in checks if check.unavailable}
        if unavailable:
            packet = replace(packet, limitations=(*packet.limitations, "Some NSE attachments were unavailable."))
        return packet, unavailable

    failed_key = f"nse_debate_failed:{listing.symbol}"

    def generate(packet):
        signature = evidence_rows(packet)
        if not refresh and st.session_state.get(failed_key) == signature:
            return None
        progress = st.empty()
        try:
            with st.spinner("Running the analyst roles and judge…"):
                result = run_live_debate(api_key, listing.name, packet=packet, progress=progress.caption)
        except HTTPError as error:
            if error.code == 429:
                st.warning("Gemini’s quota limit was reached. Retry when the quota resets.")
            else:
                st.error(f"Gemini request failed (HTTP {error.code}).")
        except (OSError, ValueError, TypeError, KeyError):
            st.error("The live debate could not be completed or its citations could not be verified.")
        else:
            st.session_state.pop(failed_key, None)
            return result
        finally:
            progress.empty()
        if previous:
            st.session_state[failed_key] = signature
        return None

    review = history.review(listing.symbol, collect, generate if api_key else None)
    saved = review.saved
    if review.status == "unavailable":
        st.warning("Fresh evidence could not be fully checked. Showing the last verified debate."
                   if saved else "Fresh evidence could not be fully checked. Try again when the sources are available.")
    elif review.status == "insufficient":
        st.info("The latest check yielded fewer than two verified findings. Showing the last verified debate."
                if saved else "The available filings yielded fewer than two verified findings for a debate.")
    elif review.status == "pending" and saved:
        st.warning("Verified evidence changed. Showing the last completed debate until a fresh run succeeds.")
    if not saved:
        if review.packet is not None:
            for limitation in review.packet.limitations:
                st.caption(limitation)
        return

    packet = saved.packet
    st.caption(f"{'Reused debate' if review.status == 'reused' else 'Debate completed'} "
               f"· {saved.completed_at:%d %b %Y at %H:%M:%S} IST")
    if saved.changes:
        with st.expander("What changed since the previous debate", expanded=review.status == "generated"):
            for change in saved.changes:
                st.text(change)
    coverage = review.packet if review.status == "reused" else packet
    for limitation in coverage.limitations:
        st.caption(limitation)
    if len(packet.entries) < 2:
        st.info("The available filings yielded fewer than two verified findings for a debate.")
        return
    with st.expander(f"Evidence selected for debate ({len(packet.entries)} findings)"):
        for entry in packet.entries:
            st.text(entry.finding.statement)
            render_research_citation(entry.finding)
    render_verified_debate(saved.debate)


@st.fragment(parallel=True)
def render_nse_close(symbol):
    st.subheader("Closing price")
    st.caption(f"[NSE daily reports]({REPORTS_PAGE}) · Equity bhavcopy")
    now = datetime.now(IST)
    try:
        report = latest_equity_report(now, read=check_nse_report)
    except (OSError, ValueError, BadZipFile):
        st.warning("The NSE daily report is currently unavailable.")
        return
    if report is None:
        st.info("No completed daily report found in the past seven date checks.")
        return
    freshness = SESSION_LABELS[session_freshness(report.session, latest_expected_session(now))]
    st.caption(f"Trading date {report.session:%d %b %Y} · {freshness}")
    quote = report.quotes.get(symbol)
    if quote is None:
        st.info("No closing price for this ticker in the report.")
    elif os.environ.get("PROMPTWAVES_LOCAL_NSE_QUOTES") == "1":
        st.text(f"{quote.series} · ₹{quote.price:,.2f} close · {quote.volume:,} shares traded")
    else:
        st.caption(f"{quote.series} · See the source for the close and volume.")
    st.link_button("Open dated NSE report", report.url)


@st.fragment(parallel=True)
def render_nse_news(name, competitors):
    st.subheader("News leads")
    st.caption(f"[Google News](https://news.google.com/) · Past {NEWS_DAYS} days · Unverified")
    try:
        leads = check_company_news(name, competitors)
    except HTTPError as error:
        if error.code == 429:
            st.warning("Google News is rate-limiting requests. Try again later.")
        else:
            st.warning("The news feed is currently unavailable.")
        return
    except (OSError, ValueError, ParseError):
        st.warning("The news feed is currently unavailable.")
        return
    if not leads:
        st.info("No recent headlines matched the company name.")
    for lead in leads:
        st.caption(f"{lead.published.astimezone(IST):%d %b %Y} · {lead.publisher or 'Publisher unavailable'}")
        st.link_button(lead.headline, lead.url)


def render_nse_shock(listing, now):
    ticker = listing.symbol
    if ticker == "RELIANCE":
        render_reliance_shock(now)
        return
    if ticker in EVENTS:
        render_peer_shock(ticker, now)
        return

    st.subheader("Market shock")
    st.caption("Check a dated RBI repo-rate claim against the official resolution. "
               "Company-specific shock analysis is available for registered events.")
    item_key = f"nse_shock_item:{ticker}"
    result_key = f"nse_shock_review:{ticker}"
    st.button("RBI rate hike", key=f"nse_shock_example:{ticker}", on_click=st.session_state.__setitem__,
              args=(item_key, RATE_EXAMPLE))
    with st.form(f"nse_shock_form:{ticker}"):
        item = st.text_area("Feed item", key=item_key, max_chars=2_000)
        submitted = st.form_submit_button("Verify claim", type="primary", key=f"nse_shock_submit:{ticker}")
    if submitted:
        st.session_state.pop(result_key, None)
        try:
            with st.spinner("Checking official documents…"):
                outcomes = review_shock_claims(item, now)
        except ValueError as error:
            st.warning(str(error))
        else:
            st.session_state[result_key] = outcomes
            update_paper_shock(outcomes, now, result_key)
    if result_key in st.session_state:
        render_shock_claims(st.session_state[result_key])
        render_paper_shock(result_key)


def refresh_nse_evidence(listing):
    check_nse_filings.clear(listing.symbol)
    try:
        filings = check_nse_filings(listing.symbol)
    except (OSError, ValueError):
        return
    for filing in filings:
        check_nse_attachment.clear(listing, filing)


def render_nse_research(listing, now):
    st.title(listing.name)
    st.caption(f"NSE · {listing.symbol}")
    evidence, debate, forecast, shock, portfolio, feed = st.tabs(
        RESEARCH_TABS, key=f"nse_research_tabs:{listing.symbol}", on_change="rerun",
    )
    with evidence:
        refresh = st.button("Refresh NSE evidence", key=f"refresh_nse:{listing.symbol}")
        if refresh:
            with st.spinner("Refreshing NSE filings…"):
                refresh_nse_evidence(listing)
        filings, close = st.columns((2, 1))
        with filings.skeleton(height=260):
            render_nse_filings(listing)
        with close.skeleton(height=180):
            render_nse_close(listing.symbol)
    with debate, st.skeleton(height=180):
        render_nse_debate(listing, refresh)
    if forecast.open:
        with forecast:
            company = COMPANIES.get(listing.symbol)
            instrument = company.instrument if company else Instrument(f"{listing.symbol}.NS", listing.name, "INR")
            render_company_forecast(listing.symbol, now, instrument=instrument, on_demand=True)
    with shock:
        render_nse_shock(listing, now)
    if portfolio.open:
        with portfolio:
            render_paper_portfolio(now)
    with feed, st.skeleton(height=260):
        competitors = st.session_state.get("nse_news_competitors", {}).get(listing.symbol, ())
        render_nse_news(listing.name, competitors)


def main():
    st.set_page_config(page_title="PromptWaves | Research desk", layout="wide")
    st.html(STYLE)
    brand = st.container()
    symbol = st.session_state.get("portfolio_evidence_symbol")
    listing = None if symbol else render_nse_search()
    if symbol:
        with brand:
            render_brand("Real company")
        st.button("Back to paper portfolio", on_click=return_to_portfolio)
        render_nse_research(portfolio_listing(symbol), datetime.now(IST))
    elif listing is not None:
        with brand:
            render_brand("Real company")
        render_nse_research(listing, datetime.now(IST))
    else:
        company = st.selectbox("Company", tuple(COMPANY_LABELS), key="company", width=320,
                               format_func=COMPANY_LABELS.__getitem__, persist_state="page")
        ticker = TICKERS.get(company)
        with brand:
            render_brand("Real company" if ticker in COMPANIES else "Fictional practice data")
        if ticker == "RELIANCE":
            render_reliance(datetime.now(IST))
        elif ticker in COMPANIES:
            render_watchlist_company(ticker, datetime.now(IST))
        else:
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
