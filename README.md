# PromptWaves — AI Financial Research Desk

An AI-powered financial research platform combining multi-agent reasoning, verified financial evidence, probabilistic forecasting and risk-managed paper portfolios for the Indian stock market.

Built for **PromptWaves 2026 by jsmyn.labs**.

## Features

- **Company Research:** Search NSE-listed companies, explore financial metrics, historical prices, corporate filings and news.
- **Multi-Agent Debate:** Three Gemini-powered analysts (Bull, Bear and Risk) present competing perspectives before a judge agent forms a research thesis.
- **Evidence Verification:** Extracts financial information from corporate filings with page-level citations, issuer validation and OCR support.
- **Probabilistic Forecasting:** Estimates the probability of outperforming the NIFTY 50 over 20 trading sessions, with historical backtesting and Brier score evaluation.
- **Market Shock Analysis:** Verifies incoming market events and reassesses research conclusions and portfolio exposure for supported events.
- **Manipulation Resistance:** Filters unsupported claims, unverified rumours and malicious instructions from financial research.
- **Paper Portfolio:** Builds simulated portfolios with deterministic allocation constraints and stress testing.

## Gemini Analysis — Supported Companies

Gemini-powered analyst analysis is currently supported for:

| Company | NSE Symbol |
|---|---|
| HDFC Bank | HDFCBANK |
| Reliance Industries | RELIANCE |
| Tata Consultancy Services | TCS |
| Infosys | INFY |
| Mahindra & Mahindra | M&M |
| Eicher Motors | EICHERMOT |
| Larsen & Toubro | LT |
| Ambuja Cements | AMBUJACEM |
| BSE Limited | BSE |
| Hyundai Motor India | HYUNDAI |
| Coforge | COFORGE |

Company search, financial metrics and other research features extend beyond these companies. Gemini analysis depends on evidence and API availability.

## Portfolio Risk Management

The portfolio engine uses ₹10 lakh in virtual capital with the following constraints:

| Constraint | Limit |
|---|---:|
| Maximum company allocation | 15% |
| Maximum sector allocation | 30% |
| Minimum cash reserve | 10% |
| Historical drawdown budget | 8% |

Position sizing considers forecast probabilities and historical volatility. Portfolios are stress-tested against market declines, sector shocks and increased volatility.

## Technology Stack

- **Language:** Python
- **Frontend:** Streamlit, HTML, CSS
- **AI:** Google Gemini API
- **Data Processing:** pandas, yfinance
- **Document Processing:** pypdf, OCR
- **Testing:** unittest
- **Deployment:** Streamlit Community Cloud

## Getting Started

Clone the repository and install dependencies:

```bash
git clone https://github.com/ihardik-dev/promptwaves-2026.git
cd promptwaves-2026
pip install -r requirements.txt
```

Configure your Gemini API key:

```powershell
# Windows PowerShell
$env:GEMINI_API_KEY="your_api_key"
```

```bash
# Linux / macOS
export GEMINI_API_KEY="your_api_key"
```

Run the application:

```bash
python -m streamlit run app.py
```

Run automated tests:

```bash
python -m unittest discover -v
```

## Data Sources

- [NSE India](https://www.nseindia.com/) — Company directory, filings and exchange announcements.
- [Yahoo Finance](https://finance.yahoo.com/) — Historical prices and financial metrics.
- Company investor relations websites — Financial results and corporate disclosures.
- [RBI](https://www.rbi.org.in/) — Monetary policy announcements.
- [SEBI](https://www.sebi.gov.in/) — Regulatory updates.
- [MoSPI](https://www.mospi.gov.in/) — Economic data.
- [Google News](https://news.google.com/) — News discovery.

News headlines are treated as research leads rather than verified facts.

## Limitations

- Market data and AI analysis depend on external source availability.
- Market shock verification supports selected event categories.

## AI Usage Disclosure

Google Gemini powers the analyst debate system. OpenAI Codex assisted with planning, implementation, debugging and testing.

## Disclaimer

This application is intended for educational and research purposes only. It does not provide investment advice, execute real trades or guarantee financial returns. All portfolio allocations use virtual capital.

## Author

**Hardik Makkar**

[GitHub](https://github.com/ihardik-dev) · [LinkedIn](https://www.linkedin.com/in/hardik-makkar-13922a438/)
