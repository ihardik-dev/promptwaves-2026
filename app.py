"""Streamlit judging interface for the PromptWaves research desk."""

from dataclasses import replace
from datetime import date, datetime
from html import escape
import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

import pandas as pd
import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError

from debate_cli import replay_practice_debate, run_debate
from company_announcements import review_company_announcement
from company_snapshot import fetch_roce, fetch_snapshot
from company_sources import COMPANIES, local_forecast_path
from desk import PRACTICE_COMPANIES, analyze
from fact_check import fact_id, results_summary
from forecast_cli import HORIZON, METHOD, forecast_bars, report_for_company
from forecast_shocks import BASELINE_WEIGHT, RBI_HIKES, ShockForecast, forecast_after_hike, forecast_after_move, latest_verified_hike
from live_filing_debate import RESPONDS_TO, run_live_debate
from market_cli import fetch_daily_bars
from market_sources import (
    BENCHMARK,
    DAY,
    EQUITY,
    EXCHANGE_FILING_PAGE,
    FILING_MAX_AGE_DAYS,
    IST,
    REGULAR_CLOSE_READY,
    Instrument,
    latest_expected_session,
    session_freshness,
)
from nse_directory import EQUITY_CSV, Listing, NSE_EQUITY_PAGE, RESULT_LIMIT, load_equity_directory, search_equities
from nifty_moves import SHARP_MOVE, nifty_moves
from nse_debate import prepare_debate
from nse_debate_history import DebateHistory, evidence_rows
from nse_discovery import (
    ANNOUNCEMENTS_PAGE, FILING_DAYS, NEWS_DAYS, REPORTS_PAGE,
    competing_news_names, discover_filings, latest_equity_report, read_equity_report, search_news,
)
from nse_filing_evidence import verify_nse_filing
from yahoo_debate import fallback_packet
from practice_shock import correction_document, review_feed, sample_rumour
from paper_portfolio import DRAWDOWN_LIMIT
from portfolio_forecasts import PORTFOLIO_UNIVERSE, build_forecast_portfolio
from portfolio_risk import MAX_POSITION, MAX_SECTOR, MIN_CASH
from portfolio_shocks import RULES as PAPER_SHOCK_RULES, ShockBook, apply_portfolio_shock
from peer_shock import EVENTS, peer_shock_thesis, review_peer_shock, review_shock_claims
from reliance_shock import EXAMPLE, RUMOUR, review_reliance_shock, shock_thesis
from shock_announcements import RATE_EXAMPLE, TAX_EXAMPLE


STYLE = Path(__file__).with_name("frontend.css")
SESSION_LABELS = {
    "unavailable": "Unavailable",
    "calendar_unverified": "Calendar freshness unknown",
    "stale": "Stale",
    "calendar_conflict": "Date conflicts with the NSE calendar",
    "latest_expected_close": "Latest expected close",
}
RESEARCH_TABS = ("General info", "Evidence", "Analyst debate", "Forecast", "Market shock", "Paper portfolio", "Feed")


def format_change(fact):
    sign = "+" if fact["direction"] == "rose" else "−"
    return f"{sign}{fact['magnitude_pct']:g}%"


def render_brand(data_label=None):
    badge = (
        f'<span class="pw-environment"><span aria-hidden="true"></span>{escape(data_label)}</span>'
        if data_label else ""
    )
    st.html(f"""
        <header class="pw-header">
          <div class="pw-brand"><span class="pw-logo" aria-hidden="true">P</span>PromptWaves</div>
          {badge}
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


def render_research_citation(finding, *, label_prefix=""):
    label = f"{label_prefix} · {finding.citation}" if label_prefix else finding.citation
    st.caption(f"[{label}]({finding.url})")


def research_gemini_key():
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if key:
        return key
    try:
        return str(st.secrets.get("GEMINI_API_KEY", "")).strip()
    except StreamlitSecretNotFoundError:
        return ""


def render_verified_debate(debate):
    ledger = debate["evidence"]
    cited = set()
    st.caption(f"Live Gemini debate · {debate['model']} · Figures from verified filings")

    def show_citations(ids):
        for evidence_id in ids:
            cited.add(evidence_id)
            render_research_citation(ledger[evidence_id], label_prefix=evidence_id)

    for role, opening in debate["openings"].items():
        reply = debate["replies"][role]
        with st.expander(f"{role.title()} analyst", expanded=True):
            st.markdown(f"**Opening · {opening['stance'].capitalize()}**")
            st.text(opening["argument"])
            show_citations(opening["citation_ids"])
            st.markdown(f"**Reply to {RESPONDS_TO[role]} · {reply['reply'].capitalize()}**")
            st.text(reply["argument"])
            show_citations(reply["citation_ids"])
    judge = debate["judge"]
    with st.container(border=True):
        st.subheader("Judge’s decision")
        st.markdown(f"**{judge['decision'].capitalize()}**")
        st.text(judge["argument"])
        show_citations(judge["citation_ids"])
        objection = judge["strongest_objection"]
        st.caption(f"Strongest objection · {objection.title()} analyst’s reply")
        st.markdown("**What’s still uncertain**")
        st.text(judge["uncertainty"])
    with st.expander("Verified figures and passages cited in this debate"):
        for evidence_id, fact in ledger.items():
            if evidence_id in cited:
                st.text(f"{evidence_id} · {fact.statement}")
                render_research_citation(fact)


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
            st.session_state["reliance_shock_review"] = outcomes
            update_market_shock(outcomes, now, "reliance_shock_review")

    if "reliance_shock_review" not in st.session_state:
        return
    outcomes = st.session_state["reliance_shock_review"]
    baseline = live_shock_baseline("RELIANCE")
    show_verified_shock(baseline, shock_thesis(baseline, outcomes).strip(), outcomes)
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
    active_hike = st.session_state.get("forecast_repo_hike")
    if active_hike is not None and active_hike in outcomes:
        st.info("Open Forecast to compare the baseline with the RBI hike scenario for any NSE company.")


def live_shock_baseline(ticker):
    saved = nse_debate_history(format_version=2).latest(ticker)
    if saved is None:
        return ""
    judge = saved.debate["judge"]
    finding = saved.debate["evidence"][judge["evidence_id"]]
    return f"{judge['decision'].capitalize()}. {finding.statement}"


def show_verified_shock(baseline, updated, outcomes, *, corroboration_url=None):
    if baseline:
        render_shock_results(baseline, updated, outcomes, corroboration_url=corroboration_url)
    else:
        render_shock_claims(outcomes, corroboration_url=corroboration_url)
        if updated:
            st.subheader("Research implications")
            st.text(updated)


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
            st.caption("The new evidence changes the research thesis.")


def current_shock_book(expected):
    book = st.session_state.get("paper_shock_book")
    return book if book is not None and book.snapshot.session == expected else None


def update_market_shock(outcomes, now, review_key):
    current = st.session_state.get("forecast_repo_hike")
    hike = latest_verified_hike(current, outcomes)
    if hike is not current:
        st.session_state["forecast_repo_hike"] = hike
    book = current_shock_book(latest_expected_session(now))
    result = apply_portfolio_shock(book, outcomes) if book else None
    if result is not None and result.after is not book:
        st.session_state["paper_shock_book"] = result.after
    st.session_state[f"{review_key}:paper"] = result


def render_paper_shock(review_key, *, market_move=None):
    if f"{review_key}:paper" not in st.session_state:
        return
    st.subheader("Paper portfolio impact")
    result = st.session_state[f"{review_key}:paper"]
    if result is None:
        st.info("Build the current snapshot in Paper portfolio, then submit the claim again.")
        return
    st.caption(f"Paper snapshot for the {result.before.session:%d %b %Y} NSE close.")
    if market_move is not None and market_move.change > 0:
        st.info("The rally was stress-tested. The paper risk rule leaves holdings and cash at their current weights.")
    else:
        st.info(result.message)
    if market_move is not None:
        before = result.before.market_beta * float(market_move.change)
        after = result.after.snapshot.market_beta * float(market_move.change)
        st.caption(f"Estimated portfolio impact for a {market_move.change:+.2%} NIFTY move · "
                   f"{before:+.2%} before · {after:+.2%} after. This is a beta-based scenario estimate.")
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


def show_local_price_details():
    return st.get_option("server.address") in ("127.0.0.1", "::1", "localhost")


@st.cache_data(max_entries=4, show_spinner=False)
def forecast_benchmark(expected):
    return {day: close for day, (close, _) in forecast_bars(BENCHMARK.symbol, expected).items()}


@st.cache_data(max_entries=128, show_spinner=False)
def generate_nse_forecast(ticker, price_symbol, expected, _as_of):
    benchmark = forecast_benchmark(expected)
    bars = forecast_bars(price_symbol, expected)
    return report_for_company(ticker, bars, benchmark, _as_of, expected)


def render_forecast_comparison(label, baseline, comparison, *, show_baseline=True):
    if show_baseline:
        base, target = st.columns(2)
        base.metric("Baseline forecast", f"{baseline:.1%}")
    else:
        target = st.container()
    adjusted = comparison.probability
    target.metric(label, "Unavailable" if adjusted is None else f"{adjusted:.1%}",
                  delta=None if adjusted is None else f"{(adjusted - baseline) * 100:+.1f} pp vs baseline",
                  delta_color="off")


def render_hike_forecast(instrument, session, baseline, hike):
    try:
        comparison = forecast_after_hike(
            forecast_bars(instrument.symbol, session), forecast_benchmark(session), session, hike.day, baseline,
        )
    except ValueError as error:
        comparison = ShockForecast(None, unavailable=str(error))
    render_forecast_comparison("RBI hike forecast", baseline, comparison)
    st.caption(f"[Verified RBI hike · {hike.day:%d %b %Y}]({hike.source_url}) · {hike.reason}")
    if comparison.unavailable:
        st.info(comparison.unavailable)
    else:
        count = len(comparison.events)
        st.caption(f"The company beat NIFTY 50 in {comparison.wins} of {count} comparable windows. Each window starts "
                   f"{comparison.lag} trading sessions after the hike-day close, matching this forecast’s timing. "
                   f"The estimate weights the baseline as {BASELINE_WEIGHT} extra observations. "
                   "These few past events give an illustrative scenario and cannot isolate the effect of rates.")
    if comparison.events:
        with st.expander("Comparable RBI hike dates"):
            for day in comparison.events:
                st.markdown(f"[{day:%d %b %Y}]({RBI_HIKES[day]})")


def render_market_move_forecast(instrument, session, baseline, move, *, show_baseline):
    try:
        comparison = forecast_after_move(
            forecast_bars(instrument.symbol, session), forecast_benchmark(session), session, move, baseline,
        )
    except ValueError as error:
        comparison = ShockForecast(None, unavailable=str(error))
    render_forecast_comparison("NIFTY move forecast", baseline, comparison, show_baseline=show_baseline)
    st.caption(f"[Verified NIFTY 50 move · {move.day:%d %b %Y}]({BENCHMARK.source_url}) · {move.change:+.2%}")
    if comparison.unavailable:
        st.info(comparison.unavailable)
    else:
        st.caption(f"The company beat NIFTY 50 in {comparison.wins} of {len(comparison.events)} comparable windows. "
                   f"Each starts {comparison.lag} trading sessions after a move of at least {SHARP_MOVE:.1%} "
                   f"in the same direction. The estimate weights the baseline as {BASELINE_WEIGHT} extra observations.")
    if comparison.events:
        with st.expander("Comparable NIFTY move dates"):
            st.text(", ".join(f"{day:%d %b %Y}" for day in comparison.events))


def render_company_forecast(ticker, now, *, instrument=None, on_demand=False):
    instrument = instrument or COMPANIES[ticker].instrument
    st.header(f"Will {instrument.name} beat NIFTY 50 over the next {HORIZON} trading sessions?")
    st.markdown(f"The estimate uses how often the company’s price return beat NIFTY 50 across past "
                f"{HORIZON}-session windows. Returns exclude dividends.")
    st.caption(f"Yahoo Finance · [Company price history]({instrument.source_url}) · "
               f"[NIFTY 50 price history]({BENCHMARK.source_url})")
    expected = latest_expected_session(now)
    if on_demand:
        if expected is None:
            st.warning("Forecast unavailable. The NSE calendar cannot verify the latest completed session.")
            return
        try:
            with st.spinner("Calculating forecast…"):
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
    if show_local_price_details() and "close" in report:
        volume = f"{report['volume']:,} shares" if report["volume"] is not None else "Unavailable"
        st.caption(f"Local observation · {session:%d %b %Y} · ₹{report['close']:,.2f} close · {volume} volume")
    if status != "latest_expected_close":
        st.warning(f"Forecast unavailable · {SESSION_LABELS[status]}. Last forecast session was {session:%d %b %Y}.")
        return

    hike = st.session_state.get("forecast_repo_hike") if on_demand else None
    move = st.session_state.get("forecast_nifty_move") if on_demand else None
    if hike is None and move is None:
        st.metric("Estimated chance of outperformance", f"{estimate:.1%}")
    if hike is not None:
        render_hike_forecast(instrument, session, estimate, hike)
    if move is not None:
        render_market_move_forecast(instrument, session, estimate, move, show_baseline=hike is None)
    st.markdown(f"**Forecast date** · {session:%d %b %Y} close. "
                f"Score it at the close of the {HORIZON}th NSE trading session after that date.")
    st.caption(f"The company outperformed in {report['historical_wins']} of {report['historical_windows']} "
               "complete historical windows. The estimate adds one win and one loss to smooth that frequency.")
    st.subheader("Baseline backtest")
    st.markdown(f"The backtest scored **{holdout['predictions']} forecasts** from "
                f"{holdout['first_origin']} through {holdout['last_maturity']}, using only results available at each forecast date.")
    st.markdown(f"**Brier score** · {brier:.3f} versus {neutral:.3f} for a flat 50% estimate. Lower is better.")
    if brier >= neutral:
        st.info("The historical-frequency method did not beat the flat 50% baseline in this backtest.")
    st.caption("A small backtest gives limited evidence about how well the estimate will work in future markets.")


def render_peer_shock(ticker, now):
    company = COMPANIES[ticker]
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
        try:
            with st.spinner("Checking official documents…"):
                outcomes = review_peer_shock(ticker, item, now)
        except ValueError as exc:
            st.warning(str(exc))
        else:
            st.session_state[result_key] = outcomes
            update_market_shock(outcomes, now, result_key)
    if result_key in st.session_state:
        baseline = live_shock_baseline(ticker)
        outcomes = st.session_state[result_key]
        show_verified_shock(baseline, peer_shock_thesis(ticker, baseline, outcomes), outcomes,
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
    if selected:
        st.session_state[f"nse_research_tabs:{selected}"] = "Paper portfolio"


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
    render_forecast_portfolio(now)


def edit_portfolio_universe():
    universe = st.session_state.setdefault("paper_portfolio_universe", PORTFOLIO_UNIVERSE.copy())
    with st.expander("Edit companies", expanded=True):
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
            with st.spinner("Calculating paper allocations…"):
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
    sector_limit.metric("Largest sector", f"{largest_sector:.1%}")
    sector_limit.caption(f"Cap {MAX_SECTOR:.0%}")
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
            submitted = st.form_submit_button("Search", type="primary", key="nse_company_search_button")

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
        st.warning("The NSE company directory is temporarily unavailable. Try searching again shortly.")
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
def nse_debate_history(format_version):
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
        category = "Financial results" if filing.results_candidate and not filing.results_release else filing.category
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
    history = nse_debate_history(format_version=2)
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
        packet, used_yahoo = fallback_packet(
            packet, listing, datetime.now(IST), load_bars=forecast_bars,
        )
        if used_yahoo:
            st.session_state[f"nse_yahoo_fallback:{listing.symbol}"] = True
        else:
            st.session_state.pop(f"nse_yahoo_fallback:{listing.symbol}", None)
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
            elif error.code == 503:
                retry_action = "Refresh NSE evidence" if previous else "Run NSE analyst debate"
                st.warning(f"Gemini is temporarily unavailable. The filing checks completed. "
                           f"Wait a few minutes, then select {retry_action} to try again.")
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
    if st.session_state.get(f"nse_yahoo_fallback:{listing.symbol}"):
        st.info("NSE filings yielded fewer than two structured findings. This debate uses dated Yahoo Finance quarterly financials or market data.")
    saved = review.saved
    if review.status == "unavailable":
        st.warning("Fresh evidence could not be fully checked. Showing the last verified debate."
                   if saved else "Fresh evidence could not be fully checked. Try again when the sources are available.")
    elif review.status == "insufficient":
        st.info("The latest check yielded fewer than two verified findings. Showing the last verified debate."
                if saved else "The available filings yielded fewer than two verified findings for a debate.")
    elif review.status == "pending" and saved:
        st.warning("Verified evidence changed. Showing the last completed debate until a fresh run succeeds.")
    if review.packet is not None and review.packet.filings:
        with st.expander("Filing checks", expanded=review.status in {"insufficient", "unavailable"}):
            for item in review.packet.filings:
                filing = item.filing
                st.link_button(f"{filing.published:%d %b %Y} · {filing.category}", filing.url)
                st.caption(f"{item.selected} selected for the debate" if item.selected else "Skipped")
                for note in item.notes:
                    st.caption(note)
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


def render_company_announcement_shock(listing, now):
    ticker = listing.symbol
    st.subheader("Company announcements")
    st.caption(f"Check the stated order value or signed memorandum against an NSE filing from the last {FILING_DAYS} days. "
               "Add the NSE publication date (YYYY-MM-DD) to search a specific day.")
    st.caption("Examples: Won an order worth ₹100 crore. · Signed an MOU with Counterparty Limited.")
    events_key = f"verified_announcements:{ticker}"
    review_key = f"announcement_review:{ticker}"
    with st.form(f"announcement_form:{ticker}"):
        item = st.text_area("Company announcement claim", key=f"announcement_item:{ticker}", max_chars=2_000)
        submitted = st.form_submit_button("Verify company claim", type="primary", key=f"verify_announcement:{ticker}")

    if submitted:
        before = st.session_state.get(events_key, ())
        with st.spinner("Checking dated NSE filings…"):
            review = review_company_announcement(listing, item, now)
        after = before
        if review.status == "verified" and all(event.claim != review.claim for event in before):
            after = (*before, review)
            st.session_state[events_key] = after
        st.session_state[review_key] = review, before, after

    if review_key not in st.session_state:
        return
    review, before, after = st.session_state[review_key]
    if review.status == "verified":
        st.success(f"Verified · {review.reason}")
        st.text(review.quote)
        st.caption(f"[{review.filing.category} · Page {review.passage.page}]"
                   f"({review.filing.url}#page={review.passage.page}) · "
                   f"Published {review.filing.published:%d %b %Y at %H:%M} IST")
    else:
        st.warning(f"{review.status.capitalize()} · {review.reason}")

    baseline = live_shock_baseline(ticker) or "No analyst debate has been saved for this company."
    left, right = st.columns(2)
    for column, label, events in ((left, "Before review", before), (right, "After review", after)):
        with column, st.container(border=True):
            st.subheader(label)
            st.text(baseline)
            for event in events:
                st.caption(f"[Verified {event.claim.day:%d %b %Y} · Page {event.passage.page}]"
                           f"({event.filing.url}#page={event.passage.page})")
                st.write(event.thesis_change)
            if label == "After review" and before == after:
                st.caption("Thesis unchanged.")


def render_nifty_move_shock(now):
    st.subheader("Market moves")
    st.caption(f"Check the last {HORIZON} completed NIFTY 50 sessions. A close-to-close move of at least "
               f"{SHARP_MOVE:.1%} in either direction qualifies. Build the paper portfolio first to see its impact.")
    expected = latest_expected_session(now)
    if expected is None:
        st.warning("The NSE calendar cannot verify the latest completed session.")
        return
    try:
        benchmark = forecast_benchmark(expected)
    except ValueError as error:
        st.warning(str(error))
        return
    recent_dates = set(sorted(benchmark)[-HORIZON:])
    moves = {move.day: move for move in reversed(nifty_moves(benchmark, expected)) if move.day in recent_dates}
    if not moves:
        st.info("No pair of recent completed NIFTY 50 closes is available.")
        return

    review_key = "nifty_move_review"
    with st.form("nifty_move_form"):
        selected = st.selectbox("NIFTY 50 session", moves.keys(), index=None, key="nifty_move_day",
                                format_func=lambda day: f"{day:%d %b %Y} · {moves[day].change:+.2%}",
                                placeholder="Choose a completed session", persist_state="session")
        submitted = st.form_submit_button("Verify market move", type="primary", key="verify_nifty_move")
    if submitted and selected is None:
        st.warning("Choose a completed session to verify.")
    elif submitted:
        move = moves[selected]
        outcome = move.review()
        st.session_state[review_key] = move, expected
        if move.is_sharp:
            st.session_state["forecast_nifty_move"] = move
        update_market_shock((outcome,), now, review_key)

    reviewed = st.session_state.get(review_key)
    if reviewed is None or reviewed[1] != expected:
        return
    move, _ = reviewed
    outcome = move.review()
    if move.is_sharp:
        st.success(f"Verified · {outcome.reason}")
        st.info("Open Forecast to see how the company performed after comparable NIFTY 50 moves.")
    else:
        st.info(f"{outcome.reason} The move is below {SHARP_MOVE:.1%}. Forecast and portfolio are unchanged.")
    st.caption(f"[Yahoo Finance NIFTY 50 closing history]({BENCHMARK.source_url})")
    if show_local_price_details() and move.previous_day in benchmark and move.day in benchmark:
        st.caption(f"Index closes · {benchmark[move.previous_day]:,.2f} → {benchmark[move.day]:,.2f} points")
    if move.is_sharp:
        render_paper_shock(review_key, market_move=move)


def render_nse_shock(listing, now):
    mode = st.radio("Shock type", ("Company announcements", "RBI policy and registered examples", "Market moves"),
                    key=f"shock_type:{listing.symbol}", horizontal=True, persist_state="session")
    if mode == "Company announcements":
        render_company_announcement_shock(listing, now)
        return
    if mode == "Market moves":
        render_nifty_move_shock(now)
        return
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
            update_market_shock(outcomes, now, result_key)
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


@st.cache_data(ttl="15m", max_entries=128, show_spinner=False)
def company_price_history(symbol, cutoff):
    start = (pd.Timestamp(cutoff) - pd.DateOffset(years=1)).date()
    try:
        bars = fetch_daily_bars(symbol, 10, start=start, end=cutoff + DAY)
    except Exception:
        return {}
    return {day: close for day, (close, _) in bars.items() if day <= cutoff}


cached_company_snapshot = st.cache_data(ttl="15m", max_entries=128, show_spinner=False)(fetch_snapshot)
cached_company_roce = st.cache_data(ttl="1h", max_entries=128, show_spinner=False)(fetch_roce)


def render_company_price_history(listing, history, instrument):
    st.subheader("Price history")
    months = {"1Y": 12, "6M": 6, "3M": 3, "1M": 1}
    selected = st.segmented_control("Price range", list(months), default="1Y",
                                    key=f"price_range:{listing.symbol}") or "1Y"
    if not history:
        st.info("Price history unavailable.")
        return
    end = max(history)
    start = (pd.Timestamp(end) - pd.DateOffset(months=months[selected])).date()
    chart = pd.DataFrame(
        [(day.isoformat(), history[day]) for day in sorted(history) if start <= day <= end],
        columns=["Session", "Close (₹)"],
    )
    st.echarts_chart(
        {
            "dataset": {"source": chart},
            "tooltip": {"trigger": "axis"},
            "xAxis": {"type": "category"},
            "yAxis": {"type": "value", "scale": True},
            "series": [{"type": "line", "showSymbol": len(chart) == 1,
                        "encode": {"x": "Session", "y": "Close (₹)"}}],
        },
        height=360,
        alt=f"{listing.name} daily closing prices in rupees from {chart.iloc[0, 0]} to {end:%Y-%m-%d}",
    )
    st.caption(f"Through {end:%d %b %Y} · [Yahoo Finance closing history]({instrument.source_url})")


def render_company_general_info(listing, now):
    instrument = Instrument(f"{listing.symbol}.NS", listing.name, "INR")
    expected = latest_expected_session(now)
    cutoff = expected or (now.date() if now.time() >= REGULAR_CLOSE_READY else now.date() - DAY)
    metrics_col, chart_col = st.columns((1, 2))
    with chart_col, st.skeleton(height=410):
        history = company_price_history(instrument.symbol, cutoff)
        render_company_price_history(listing, history, instrument)
    with metrics_col, st.skeleton(height=410):
        st.subheader("Company snapshot")
        metrics = cached_company_snapshot(instrument.symbol)
        roce = cached_company_roce(instrument.symbol, now.date())
        session = max(history, default=None)
        close = history.get(session)
        high, low = metrics.get("fiftyTwoWeekHigh"), metrics.get("fiftyTwoWeekLow")
        market_cap = metrics.get("marketCap")
        face, book = listing.face_value, metrics.get("bookValue")
        pe = metrics.get("trailingPE")
        yield_ = metrics.get("trailingAnnualDividendYield")
        roe = metrics.get("returnOnEquity")
        rows = {
            "Market cap": f"₹{market_cap / 10_000_000:,.2f} crore" if market_cap and market_cap > 0 else None,
            "Latest close": f"₹{close:,.2f}" if close is not None else None,
            "52-week high / low": f"₹{high:,.2f} / ₹{low:,.2f}" if high and low and high >= low > 0 else None,
            "Trailing P/E": f"{pe:.2f}×" if pe is not None and pe > 0 else None,
            "Book value per share": f"₹{book:,.2f}" if book is not None else None,
            "Trailing dividend yield": f"{yield_:.2%}" if yield_ is not None and yield_ >= 0 else None,
            "ROCE": f"{roce[0]:.2%}" if roce else None,
            "ROE": f"{roe:.2%}" if roe is not None else None,
            "Face value": f"₹{face:,.2f}" if face is not None else None,
        }
        st.table({label: value or "Unavailable" for label, value in rows.items()}, border="horizontal")
        if session:
            freshness = SESSION_LABELS[session_freshness(session, expected)]
            st.caption(f"Close on {session:%d %b %Y} · {freshness}")
        yahoo = f"https://finance.yahoo.com/quote/{quote(instrument.symbol)}/"
        st.caption(f"Metrics from [Yahoo Finance]({yahoo}) · Face value from the [NSE equity list]({EQUITY_CSV})")
        if roce:
            st.caption(f"ROCE for year ended {roce[1]:%d %b %Y}. Annual EBIT ÷ (year-end assets − current liabilities).")


def render_nse_research(listing, now):
    st.title(listing.name)
    st.caption(f"NSE · {listing.symbol}")
    general, evidence, debate, forecast, shock, portfolio, feed = st.tabs(
        RESEARCH_TABS, key=f"nse_research_tabs:{listing.symbol}", on_change="rerun",
    )
    if general.open:
        with general:
            render_company_general_info(listing, now)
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
    if shock.open:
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
    with brand:
        render_brand("Real company" if symbol or listing else None)
    now = datetime.now(IST)
    if symbol:
        st.button("Back to paper portfolio", on_click=return_to_portfolio)
        render_nse_research(portfolio_listing(symbol), now)
    elif listing is not None:
        render_nse_research(listing, now)
    else:
        render_paper_portfolio(now)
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
