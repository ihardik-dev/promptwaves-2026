# PromptWaves research desk

## Browser demo

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py
```

The demo opens on Reliance Industries. Select **HDFC Bank**, **Tata Consultancy Services**, **Bharti Airtel**, or **Hindustan Unilever** to see their own dated filings, results, earnings-call transcripts and forecast tab. Reliance also shows its last verified matched trading date with NIFTY 50. The local forecast tab can show the dated closing price and share volume. The hosted view links to source documents and keeps Yahoo prices, volumes and derived results local.

Use **Search NSE companies** to find a company by name or ticker in the NSE main-board equity directory. Selecting a result checks NSE announcements from the past 30 days, the completed NSE equity bhavcopy, and Google News headlines from the past 14 days in parallel. Each panel reports its own availability. News results are leads.

Every NSE search result opens **Evidence**, **Analyst debate**, **Forecast**, **Market shock**, and **Feed**. Evidence contains the filing picker and latest available close. Feed shows company news leads. Market shock checks dated RBI repo-rate claims and reuses the registered company-event reviews for supported watchlist companies.

In **Filings and evidence**, the app checks the first PDF in the list automatically. Select a different announcement or a results candidate from the past 120 days to inspect it. The verifier matches the issuer and the date in the PDF to the exchange entry. Expand a finding to see the reported values and open the cited page. Supported results rows include revenue from operations, total income and profit after tax, with the original scale, period ending date and standalone or consolidated scope. The app explains when the file, issuer, date or table cannot be verified. The check covers up to 24 pages per attachment and requires readable PDF text.

Select **Run NSE analyst debate** to build an evidence packet for the search result with the server-side Gemini key. The app selects up to three verified financial rows from the latest usable results and up to two supported material disclosures published after those results. The packet contains at most seven dated findings. Each analyst can request a short piece of verified context once. The app explains coverage gaps and requires at least two verified findings before calling Gemini. PDFs, news leads and price data stay outside the debate packet. The judge and all three analysts link back to the verified filings.

Completed NSE debates are shared across browser sessions on the same running server. The app keeps their original run time and makes zero Gemini calls while the selected evidence stays the same. Source checks are cached for ten minutes. **Refresh NSE evidence** checks immediately, including corrections to the same PDF link. A changed verified packet triggers a fresh debate and shows the added, changed or removed evidence. If the announcement feed or a previously cited filing is unavailable, the last completed debate stays visible with a freshness notice. The debate history is held in server memory.

The closing-price panel links to the dated NSE report by default. To display the close and volume for local testing, set `$env:PROMPTWAVES_LOCAL_NSE_QUOTES = "1"` in PowerShell before starting Streamlit on localhost. Leave this setting unset on the hosted app.

The **Feed** tab links to RBI and MoSPI releases. Select **Refresh SEBI headlines** to read the regulator’s RSS feed. Headlines are leads for verification. Pasted social claims stay outside the evidence until a verifier can corroborate them. Reliance’s Market Shock tab checks the supported claims described below.

All five real company views have **Evidence**, **Analyst debate**, **Forecast**, **Market shock**, **Paper portfolio**, and **Feed**. The dated baseline debates use company-specific results and transcript passages and work without a model key.

Selecting **Reliance** or **Bharti Airtel** opens a live check of the issuer’s official filings. **Evidence → Recent filings from the issuer** lists the five newest eligible PDF links and their publication dates. **Refresh evidence** checks again. The shared verifier checks the issuer and date in each PDF and tries up to three recent documents. It extracts supported quarterly performance and GST disclosures from prose, and penalty amounts, financial impact and company responses from supported telecom disclosure tables. If only an older filing is usable, the app shows its date alongside the newer listings. The dated baseline remains available when a live check yields too little verified evidence.

With a free-tier server-side `GEMINI_API_KEY`, select **Analyst debate → Run live analyst debate** after the app verifies enough evidence. Three role openings and three replies lead to a judge decision. The model receives verified paraphrases from the discovered filing. Each analyst can request nearby evidence once before submitting an opening. Python validates the evidence IDs and links each finding to the original page and paragraph or table row. The verifier keeps the raw PDF text in memory. The other three companies show their dated evidence and prepared debates.

In **Market shock**, load an example or paste up to three supported claims, one per line, then select **Verify and rerun**. All real companies check supported repo-rate claims against the [RBI policy resolutions](https://www.rbi.org.in/Scripts/Annualpolicy.aspx) and show separate implications for the selected company. HDFC Bank checks its CEO handover, TCS checks the registered Crash Dynamics announcement and corroborates it against Mistral’s publication, Bharti Airtel checks its rights-call reminder, and Hindustan Unilever checks its director commission ballot notice. The company examples are limited to those registered announcements. Reliance checks commercial-paper repayments against the issuer’s [Notices](https://www.ril.com/investors/resource-center/notices) and the registered December 1 GST penalty against its [exchange disclosure](https://www.ril.com/sites/default/files/2026-12/RIL_SE_011226.pdf#page=1).

Paste instructions or unrelated claims alongside an example to test a mixed feed. The app checks supported lines independently, excludes unsupported material, and updates the thesis only for accepted evidence. The price-history forecast stays fixed during the comparison. The GST verifier covers one registered disclosure. Other event types such as acquisitions require a separate verification path.

Use the company selector to try the five fictional companies A17, B04, C12, D28, and E43. Each has its own filing, scenario and registered correction. On A17, the correction revises net profit from a 3% decline to a 7% decline. The neutral practice forecast stays fixed until there is a validated forecast model.

Set `GEMINI_API_KEY` in the server environment to enable fresh model calls for practice companies and the Reliance and Airtel live filing checks. The A17 baseline includes a recorded debate. Fictional filing evidence and feed review work without a key for all five.

## Watchlist forecasts and judging

In the local app, select a company through NSE search and open **Forecast** to fetch Yahoo Finance prices and generate the estimate on demand. Start Streamlit with `python -m streamlit run app.py --server.address=127.0.0.1` to enable this local-only feature. The app caches successful results in memory by ticker and completed market session and shares the benchmark history across companies.

Run `python forecast_cli.py --company all` in the project environment to refresh the saved reports used by the watchlist. Pass an exact NSE symbol such as `ETERNAL` instead of `all` to save a report for one company. Quote symbols containing `&` in PowerShell. A stale feed can supply an older dated observation. The dashboard suppresses the current estimate when that observation is stale. Reports live under the Git-ignored `.promptwaves/` directory.

The event is the company’s closing-price return exceeding the NIFTY 50 price index return from the forecast close to the close 20 trading sessions later. Both use Yahoo Close without dividend adjustment. The verifier aligns sessions and skips windows with a missing close on either side. Its historical session list comes from the union of the two feeds, so simultaneous omissions are not detectable there. The current forecast needs both prices on the latest expected close in the verified December 2026 NSE calendar.

The estimate is `(wins + 1) / (complete windows + 2)` over up to five years of non-overlapping return windows. The last 12 complete windows form a chronological evaluation. Each forecast uses outcomes that have matured by its start, including earlier evaluation windows after their endpoints close. The Brier score is the mean squared difference between the probability and the observed win indicator. A 50% forecast scores 0.25. The report and its Yahoo-derived outputs stay local while public-use permission remains unresolved.

Run `python judging_cli.py lock` after refreshing the full watchlist on the same completed session. The CLI refuses to replace an existing lock. At judging, run `python judging_cli.py score <locked-file> <revealed-file>`. The separate revealed JSON contains `session`, `benchmark` (`^NSEI`), `horizon_sessions` (20), `maturity_session` (the observed 20th trading close after the origin), and `outcomes` (one true or false outperformance result per locked symbol). The scorer validates the identifiers and waits until the supplied maturity date has closed. The judge provides the outcomes and the maturity date. No organizer outcome file is bundled.

## Paper portfolio

Open **Paper portfolio** from a company in the original watchlist selector. In the local app, choose **25-company Yahoo snapshot** and click **Build portfolio**. Every forecast uses the same verified completed NSE session and a shared NIFTY 50 benchmark. The table explains missing forecasts and cases with incomplete daily return histories. The app caches successful Yahoo histories in memory by ticker and session. **Recheck portfolio** retries missing histories for that session.

The allocation starts with ₹10 lakh in paper capital and 25 default companies. Open **Edit companies** to search the NSE equity directory, assign a risk sector to a new ticker, or remove tickers. **Rebuild portfolio** applies your selection and compares the new weights and cash with the previous build. It applies a 15% position cap, 30% sector cap, and 10% minimum cash buffer, scales down equity exposure if the historical replay exceeds 8% drawdown, and runs three scenarios on the final allocation. Future losses can exceed the historical limit. The Yahoo-backed snapshot is available on the loopback-only local app.

After building a snapshot, open **Market shock**, select **RBI rate hike**, and click **Verify and rerun**. A verified hike moves 20% of each funded equity position to paper cash. A verified Reliance GST dispute moves 25% of the Reliance position to cash if held. These are simulation rules. The view links to the evidence, compares before and after weights, and checks risk again. Other verified events can update the thesis when no portfolio rule applies. Unverified claims and instructions embedded in pasted text leave holdings and cash unchanged. A verified fact in the same document can still activate its rule. Each event applies once per snapshot session, and rechecking preserves applied events for that session.

In **Latest saved forecasts**, the original five-company sample allocates virtual cash to companies with a usable local close and a current probability above 50%. It caps exposure at 10% for each company and 25% for each sector. Stale or unavailable forecasts leave the corresponding money in cash.

Choose **Sample selloff** to use three hypothetical estimates without depending on the local market feed. Select all sectors or one sector, enter a price decline, and click **Run stress test**. The result shows losses by company and from the starting equity. At 8% drawdown, the next simulated rebalance targets cash and blocks new positions. The stress test is a single-period scenario with no brokerage costs, cash interest, or real trades.

### Deploy on Streamlit Community Cloud

Connect GitHub in [Streamlit Community Cloud](https://share.streamlit.io), then create an app with the following settings:

| Field | Value |
| --- | --- |
| Repository | `ihardik-dev/promptwaves-2026` |
| Branch | `main` |
| Main file path | `app.py` |
| Python version (Advanced settings) | `3.14`, the version tested locally |
| App URL | Any available subdomain, for example `promptwaves-2026` |

Streamlit installs the root `requirements.txt` and reads the white theme in `.streamlit/config.toml`. Leave Secrets blank for the practice demo. To enable fresh Gemini runs later, add `GEMINI_API_KEY` in Streamlit's app settings.

If Streamlit cannot see the private GitHub repository, grant it access from Streamlit's Linked accounts settings. Once deployed, make the app public in Sharing for judging and open the app URL in a signed-out browser to verify access. [Streamlit deployment guide](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy)

## Gemini connection test

Create a key for a **Free Tier project without billing enabled** in [Google AI Studio](https://aistudio.google.com/api-keys). Run the command in an interactive terminal, then enter the key at the hidden prompt. You can also set `GEMINI_API_KEY` in your environment and run the command without `--prompt-key`. Keep the key out of chat and Git.

```powershell
python gemini_smoke.py --prompt-key
```

This calls Gemini 3.1 Flash-Lite using only the fictional A17 results passage. It retries timeouts, interrupted connections and temporary HTTP 503 responses up to twice. It prints the model and verified claim if the returned citation, metric, direction, period and value agree with the local fixture. [Gemini free-tier pricing](https://ai.google.dev/gemini-api/docs/models/gemini-3.1-flash-lite#pricing)

## Fictional analyst debate

```powershell
python debate_cli.py --prompt-key
python debate_cli.py --company B04 --prompt-key
```

The debate uses only the selected fictional company's quarterly results. It makes seven Gemini calls before retries: three openings, three replies, and one judgment. The upside, downside, and risk roles respond to identified openings. The judge selects which evidence gets the most weight, which objection to preserve, and what further evidence could change the view.

The CLI shows progress in the terminal and writes the complete result as JSON. Every fact has a document ID, passage label, exact quote and character span. Python validates the model's numeric claims and renders the result using verified facts and selected reasoning options. An unsupported claim stops the run before the judge sees it. Real market data stays in the separate market CLI.

If the debate is interrupted, rerun the same command to resume verified turns from the local checkpoint. Use `--restart` to discard progress and run all seven stages again. The checkpoint stores only practice results, never the API key, and is cleared after a successful run.

## Market data CLI

Milestone 1 is a local, zero-cost CLI. It retrieves daily closes for Reliance Industries and the NIFTY 50 price index and verifies a passage in Reliance's exchange filing. It does not need a market-data API key.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe market_cli.py
.\.venv\Scripts\python.exe market_cli.py --json
.\.venv\Scripts\python.exe -m unittest -v
```

Use Python 3.11 or newer. Setup was verified with Python 3.14. The JSON report includes links to individual sources and applicable usage notices. Exit code 0 means there is a fresh same-session pair and a verified results passage. Exit code 1 preserves the available evidence and denotes partial, stale or unverified results.

The prices are completed daily observations. The CLI compares the latest shared session with the expected NSE close and flags a stale shared pair. When no shared session exists, it shows any individually available values and skips comparison. The calendar check covers December 2026 and uses 16:00 IST as a conservative eligibility threshold for same-day daily bars, including the closing auction. Outside the verified calendar range it reports calendar freshness as unknown. A source outage returns unavailable data. Market rows and filings are fetched in memory each run. The CLI checks one registered Q2 FY27 filing against its published date, the results section and a 120-day age threshold. It does not discover newer filings.

Run the following in PowerShell to refresh the dashboard’s saved check. Inspect the output before committing it. The export includes only dates and verification status.

```powershell
.\.venv\Scripts\python.exe market_cli.py --public-json | Set-Content -Encoding utf8 data/reliance_check.json
```

To refresh the Reliance debate evidence, run the following and save successful output to `data/reliance_debate_check.json`. The verifier checks each signal on the registered filing page. It exports the direction of change with its filing and check dates.

```powershell
.\.venv\Scripts\python.exe reliance_debate.py
```

## Sources and public display

| Source | Use in this build | Public display status |
|---|---|---|
| [Yahoo Finance RELIANCE.NS](https://finance.yahoo.com/quote/RELIANCE.NS/history/) and [Yahoo Finance NIFTY 50](https://finance.yahoo.com/quote/%5ENSEI/history/) via [yfinance](https://github.com/ranaroussi/yfinance) | Local quote research. Daily Close with `auto_adjust=False`, in INR for the stock and index points for the benchmark. | Yahoo Finance says the supplied data must not be redistributed. Keep the raw rows and local CLI reports out of the public demo and repo. [Provider notice](https://in.help.yahoo.com/kb/SLN2310.html) |
| [Reliance financial results filing on SGX](https://links.sgx.com/FileOpen/SE_30102026_MR.ashx?App=Announcement&FileID=910005#page=3) | PDF page 3, first Gross Revenue bullet under Quarterly Performance. The CLI verifies the issuer-hosted copy, which matched the SGX PDF byte for byte. | The demo links to SGX. The excerpt and PDF are used locally for verification. |
| [NSE holiday circular](https://nsearchives.nseindia.com/content/circulars/CMTR71775.pdf) and [closing auction FAQ](https://www.nseindia.com/static/trade/continuous-markets-FAQs) | Reference for the December calendar and the after-close timing assumption. | Linked as references. No exchange quote data comes from this adapter. |

Displaying raw prices will require a source whose terms allow it or express permission. See [ARCHITECTURE.md](ARCHITECTURE.md) for the revised handbook decisions.

The fictional practice CLI in `desk.py` is the offline baseline. Python, yfinance and pypdf are used in Milestone 1. Codex assisted with planning, implementation and tests. Runtime LLM inference is outside this milestone.
