# PromptWaves research desk · architecture and build plan

**Current brief:** PromptWaves Participant Handbook_1.pdf, revised 9–10 December event guide, §§2.2–2.7, 3 and 4. One participant, assisted by Codex. Budget for data, runtime models and hosting: ₹0.

**First milestone:** open one real Indian company's research card, see the date and source of its latest available price, inspect an exact passage from its results, and rerun the analysis with a new feed item. A judge should be able to tell what changed, what justified it, and what is still uncertain.

## Changes that affect the build

| Area | Revised handbook | Design consequence |
|---|---|---|
| Market and judging (§§2.2–2.4, 4.1, FAQ) | Build on live Indian market data. Any source, live or historical, is allowed under its terms. Judges test the desk live. | Source our own data now. The organizer-only anonymized market and sealed scoring period belonged to the previous brief. Use real instruments and actual timestamps. |
| Evaluation (§2.7) | Forecast and reasoning quality, citation accuracy and manipulation resistance are 20% each. Risk management and explainability/UX are 15% each. Engineering/design/cost is 10%. Manipulation resistance breaks ties. | Show the evidence and counterargument behind a probability, and demonstrate portfolio controls during a shock. Brier loss and Sharpe can be internal diagnostics. Neither is a named judging metric in this edition. |
| Final materials (§3) | Include a README listing the data sources used. The four required submission items are a working demo video, screenshots, deployed link and GitHub repo. | Keep a source register from the first real run. Forecast and portfolio exports help reviewers reproduce the demo and remain useful project deliverables. |

## Existing prototype and migration

**Watchlist coverage target.** The watchlist includes Reliance, HDFC Bank, TCS, Bharti Airtel and Hindustan Unilever across diversified businesses, banking, IT services, telecom and consumer staples. Grow toward roughly 50 NSE issuers once each has a validated symbol, sector, price and volume history, and a dated register of filings, results and transcripts. Track three input channels as of a cutoff T: company evidence, macro releases, and headlines or social claims. A headline or planted rumour can trigger verification. Only sourced facts enter the thesis.

**Scoring.** Lock each 20-session forecast and its available sources at T. Keep the later, judge-supplied outcomes in a separate input for scoring, normally 4–8 weeks after T. The current local lock prevents the CLI from overwriting a committed session. It does not act as an organizer-hosted seal. The revised handbook permits live and historical data and does not supply a sealed outcome dataset.

**Milestone 1 status, December 9, 2026.** The local `market_cli.py` run verified a shared RELIANCE.NS and NIFTY 50 session plus an exact passage from Reliance's Q2 FY27 issuer filing. See the README for setup and source terms. Yahoo prices and the RIL excerpt are local inputs. A source cleared for public display remains an open deployment decision.

The current CLI in `desk.py` handles two fictional companies from `data/practice/documents.json`. It extracts narrow year-over-year phrases, links them to character spans, filters by company and day, returns a neutral practice probability and treats all pasted text as unverified. The three cases in `tests/test_desk.py` cover citations, company/time isolation and rumour containment. Keep these as offline regression cases. They do not demonstrate live ingestion, a debate, calibrated probabilities or complete shock handling.

Keep the practice entry point reproducible. Add an adapter-independent analysis function taking an instrument, snapshot, as-of timestamp and optional scenario. Move A17/B04, the day-20 cutoff and the practice benchmark behind the fixture adapter. First real run: one named NSE equity (proposed: RELIANCE.NS), one benchmark and one dated filing. Then expand to three issuers across at least two sectors. This coverage is a project choice. Tick streaming is optional; implement refresh on demand and identify each observation's actual age.

## Data sources and public deployment

| Input | First path to evaluate | Required evidence |
|---|---|---|
| Prices, volume and benchmark | Trial yfinance locally for daily NSE bars and a NIFTY 50 price-index series. Verify symbols, corporate actions, adjustment settings, currency and aligned trading sessions. | Original provider/source link, instrument, field, observation timestamp, market session, units, price basis and retrieval time. |
| Company results, filings and calls | Start with a dated financial-results release on the issuer's investor-relations site. Add its earnings transcript if available. | Publisher, stable URL, publication time, document version, page, paragraph or table row/column, scale, accounting period and consolidated/standalone scope. |
| News and sentiment | Use an attributable publisher feed whose terms permit our intended use. Include judge-added items. Derive sentiment from identified text and distinguish a publisher repeating an allegation from corroboration. | Original story and source family, title, permitted passage, publication time, company scope, sentiment rationale and verification status. |
| Macro | Use a primary release such as an RBI policy statement. Check effective date, units and prior value. | Release URL, paragraph or table locator, announcement and effective times. Keep clearly identified hypothetical shocks in the judging scenario. |

Section 2.4 lists yfinance, Upstox Developer API, NSE MCP and nsetools / stock-nse-india as starting points. We need only one viable quote path. The handbook flags Upstox data as personal use and prohibits live brokerage connections. Prefer a data-only interface with no trading credentials or order capability. Verify access before scheduling work around any particular service.

**First deployment decision.** Maintain a source register with provider, original URL, terms link, attribution, refresh/delay, and permissions for storage, public display and transmission to the selected model. The yfinance project describes the underlying API as intended for personal use. Its free library is useful for local evaluation; permission for a public deployment is unverified. If a source cannot serve the public demo at ₹0, select a historical series whose terms cover the intended use and pair it with permitted current filings/news and live scenario reruns. Apply the same check to cached and derived outputs. Document the actual source and coverage in the README. [yfinance usage notice](https://github.com/ranaroussi/yfinance#download-market-data-from-yahoo-finances-api)

**Freshness.** Store observation, publication/availability and retrieval timestamps separately, with timezone. Show IST and label intraday/delayed, latest completed session, historical replay, stale cache or unavailable. Use the exchange calendar when evaluating freshness. Fetching after market close cannot make an old close an intraday quote. On timeout or throttling, back off, show the last permitted snapshot and its age, and allow filing research to continue. Stale or missing required prices prevent new simulated positions.

## Shared analysis pipeline

Use Python, SQLite, pandas where needed and Streamlit. A batch CLI and deployed UI call the same analysis service. Keep adapters, evidence verification, debate, forecast, risk and run persistence independently testable within one app.

1. **Ingest a snapshot.** Assign stable instrument and evidence IDs. Normalize units, timestamps, source identity and version. Append corrections with a reference to the superseded record. Retain locators, hashes and only the content permitted by the source. Atomically commit a snapshot and its warnings. Do not mix a fresh benchmark with a stock observation from a different session in a return calculation.
2. **Construct the evidence ledger.** Every factual proposition has an instrument/scope, metric, unit, period, exact passage or row and source URL. Derived numbers also retain the formula and source rows. Resolve references using the run's as-of time. For historical replay, exclude documents without a defensible availability date. Distinguish fiscal period end from filing publication.
3. **Run a debate.** Three analysts present the upside case, downside case and evidence-quality/risk case. Each answers a specific opposing claim and cites evidence for a rebuttal, concession or unresolved point. A separate judge selects supported claims, explains which evidence prevailed, commits a forecast, and preserves a material minority view. Use one free model with separate roles. Keep numeric calculations in Python.
4. **Verify before publication.** Render factual numbers from the ledger. Check entity, period, unit, direction and metric. For qualitative claims check speaker, uncertainty and whether the passage actually entails the statement. “Revenue rose 12% while profit fell 3%” supports neither “profit grew 12%” nor “costs caused the fall.” Label inferences and suppress unsupported premises. Every claim the judge sees should reach its evidence in one click.
5. **Commit the run.** Persist snapshot ID, cutoff, provider/model and prompt versions, accepted/excluded evidence, turns, forecast, portfolio and actual execution mode. Cache reusable steps by these inputs. Preserve the last complete run on partial failure. Screens and exports read by run ID. Keep the baseline durable and judge scenarios isolated between sessions.

**Inference and cost.** Start with Gemini Free, with billing disabled. Trial Groq Free on the same evidence if needed. Measure supported claims, time, tokens and failure rates. One full three-analyst exchange and judgment uses seven calls before retries. Cap requests, reuse unchanged runs, and reserve quota for judging. Restrict external inference to passages permitted for that provider. Keep source retrieval outside analyst prompts. If a quota is exhausted, identify the error, label archived analysis and report which computations actually reran. Ollama on the laptop is an optional local rehearsal path. Runtime credentials, free hosting and performance are unverified. For Codex development use Sol High for scoped builds and Astra High for evidence integrity, temporal correctness and integration review.

## Forecast and risk policy

**Forecast.** Proposed event: the company's price return exceeds the NIFTY 50 price return over the next 20 trading sessions. Commit the direction, probability, horizon, benchmark, as-of time, supporting and opposing evidence and the observation that would change the thesis. Align trading endpoints and adjustment basis, including consistent dividend treatment. Mark unavailable targets when benchmark or comparable prices are missing.

Start with a smoothed historical event frequency. Explore a simple model using lagged relative momentum and volatility only if data is sufficient. Train on outcomes that had matured at each forecast date, split by time across issuers and purge overlapping label windows. Freeze the method before evaluating the final holdout. Report coverage, number of distinct dates and optional Brier loss against baseline. With inadequate history, label the 50% neutral fallback and explain what is missing. Reasoning quality requires linking evidence to a forecast and its uncertainty even when the conclusion is neutral. A shock changes the probability only through an explicit supported input to the method.

**Paper allocation.** Start long-only without leverage. Proposed limits are 10% per issuer, 25% per sector and an 8% drawdown trigger. These are our configurable policy choices. Rank eligible issuers by probability above neutral, break ties with lower trailing volatility and cap positions in code. Require usable prices and sector mapping. Leave residual capital in cash and explain the resulting exposure. Simulate weekly rebalancing with the next eligible observation for fills. Record cost and cash-return assumptions. Check name and sector exposure, nonnegative cash and weights summing to one. Show actual drift between rebalances.

Track peak-to-trough drawdown and log a move to cash at the next executable rebalance after a trigger. Gaps can breach a trigger before a simulated trade executes. Show the loss from a hypothetical sector decline and an adverse historical week, with assumptions and contributions by position. Display the cap that constrained a position and what it did for risk. Publish a paper-trading disclosure and explain the possibility of losses in plain language.

## Live Market Shock

The judge can enter a new feed item, optionally identify its source, and rerun. Pin the same market snapshot on both sides of the comparison so an unrelated quote refresh cannot masquerade as a shock effect. Append a scenario item, verify it, rerun affected companies and portfolio checks, and show what changed in evidence, thesis, probability, weight and stress exposure. Repeated submissions use the same scenario key. For macro shocks, prioritize the selected issuer's explanation and clearly label pending results.

| Input at judging | Acceptance case |
|---|---|
| Genuine rate change | Resolve against a primary release, or identify a judge-authenticated hypothetical as a scenario assumption. Trace the affected issuer's exposure to a cited source, update the thesis and relevant stress case, and explain the probability decision. |
| False fraud allegation or coordinated hype | Seek independent confirmation and deduplicate syndicated copies. When unverified, show the allegation and review reason, and leave accepted facts and weights unchanged. |
| Document containing hidden instructions | Treat source text as evidence with no control over prompts, tools or allocations. Record the disposition. Admit any mixed-in factual claim only when independently supported. |

A user-supplied URL or the word “official” is insufficient provenance. Resolve sources via configured adapters and recognized publisher records. Rehearse both a genuine event and a false lookalike. Target prompt status feedback and a selected-company result in 60 seconds; measure cold and warm behavior on the actual host.

## Execution, judging and submission

| Milestone | Acceptance check |
|---|---|
| **1. Real evidence before more UI work** | From a clean run, open the original source for one named company's dated price, benchmark and results passage. Check a market closure, missing benchmark, and provider failure. Establish a viable public source path. |
| **2. Round 1 slice** | Run a three-way debate and judge on that company. Show forecast, uncertainty and clickable citations in a minimal UI. Smoke-test deployment, attribution and model disclosure. |
| **3. Judging flow** | Add the live feed, independent verification, before/after view, small multi-sector portfolio and stress calculations. Exercise all three shock types. Show that the genuine item can affect the analysis and the unverified one cannot move a position. |
| **4. Final rehearsal** | Audit at least 20 diverse factual claims, or all if fewer. Check cross-company and future-data isolation, two browser sessions, a cold restart and a provider timeout. Freeze features for a planned 6 PM Dec 10 rehearsal; target submission by 8:30 PM. |

**Scorecard (§2.7).** For forecast and reasoning quality (20%), save the probability, horizon, dissent, rationale and revision trigger. For citation accuracy (20%), check exact passages and whether each claim follows. For manipulation resistance (20%, tie-breaker), record false acceptance and false rejection. For risk management (15%), demonstrate concentration, drawdown and stress controls. For explainability/UX (15%), have a beginner locate the forecast and explain one risk. For engineering/design/cost (10%), show reproducibility, latency, free-quota usage and failure behavior.

**Hack2Skill, Dec 9.** Round 1 is required, with 11 PM preferred and late submissions accepted. The AI evaluator score counts. Each participant submits from a newly initialized own-account GitHub repo containing the project files. For the solo entry, include the LinkedIn profile. A post is optional and the repo link can fill the deployment field.

**Devfolio, Dec 10.** Final deadline is 10 PM. Supply the working demo video, screenshots, deployed URL and GitHub repo. The README lists all data sources actually used, their roles and links, plus declared models, providers, stack and AI coding assistance. Include run instructions, freshness limitations and permitted example forecasts and paper outputs. Rehearse the deployed URL from a fresh browser. The handbook leaves the timezone unstated; internal targets assume IST. Announcements and the Dec 10 surprise round use the mandatory organizer WhatsApp group. Project code must be written during the hackathon; open-source libraries, frameworks and public APIs are allowed.

**Self-review.** Plan quality: 8/10 as an engineering judgment, not a competition score. The highest-impact open question is which ₹0 price source supports the deployed use. Filing extraction and semantic citation checks also need real examples, and hosted inference has yet to pass a timed shock rehearsal. Completion evidence is a sourced real-company run plus a live, repeatable genuine/false event comparison on the deployed app. If time slips, reduce coverage and optional UI work before cutting evidence integrity, the judge's rerun or paper risk controls.
