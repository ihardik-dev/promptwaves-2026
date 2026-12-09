"""Streamlit judging interface for the PromptWaves research desk."""

from html import escape
import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError

import streamlit as st

from debate_cli import replay_practice_debate, run_debate
from desk import PRACTICE_COMPANIES, analyze
from fact_check import fact_id, results_summary
from market_cli import BENCHMARK, EQUITY, FILING_URL
from practice_shock import correction_document, review_feed, sample_rumour


STYLE = Path(__file__).with_name("frontend.css")


def format_change(fact):
    sign = "+" if fact["direction"] == "rose" else "−"
    return f"{sign}{fact['magnitude_pct']:g}%"


def render_brand():
    st.html("""
        <header class="pw-header">
          <div class="pw-brand"><span class="pw-logo" aria-hidden="true">P</span>PromptWaves</div>
          <span class="pw-environment"><span aria-hidden="true"></span>Fictional practice data</span>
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
            st.link_button("Reliance results filing ↗", FILING_URL + "#page=3")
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


def main():
    st.set_page_config(page_title="PromptWaves | Research desk", layout="wide")
    st.html(STYLE)
    render_brand()
    company = st.selectbox("Practice company", tuple(PRACTICE_COMPANIES), width=320,
                           format_func=lambda symbol: f"{symbol} · {PRACTICE_COMPANIES[symbol]}")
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
    st.html('<footer class="pw-footer">Educational paper research. No investment recommendations or real trades.</footer>')


if __name__ == "__main__":
    main()
