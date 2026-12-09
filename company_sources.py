"""Registered issuer evidence and publication cutoffs for the NSE watchlist."""

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from market_sources import EQUITY, EXCHANGE_FILING_PAGE, FILING_DATE, IST, Instrument


@dataclass(frozen=True)
class Evidence:
    title: str
    url: str
    published: date
    finding: str = ""

    def visible(self, as_of):
        # A date without a confirmed release time only becomes usable the following day.
        return self.published < as_of.astimezone(IST).date()


@dataclass(frozen=True)
class Company:
    instrument: Instrument
    sector: str
    evidence: tuple[Evidence, ...]


HDFC = "https://www.hdfc.bank.in/content/dam/hdfcbankpws/in/en/pdf"
TCS = "https://www.tcs.com"
AIRTEL_Q2 = "https://assets.airtel.in/static-assets/cms/investor/docs/quarterly_results/2026-27/Q2"
HUL = "https://www.hul.co.in"
COMPANIES = {
    "RELIANCE": Company(EQUITY, "Diversified", (
        Evidence("Q2 FY27 results", EXCHANGE_FILING_PAGE, FILING_DATE),
        Evidence("Earnings-call transcript", "https://www.ril.com/sites/default/files/2026-11/SE_01112026.pdf#page=3",
                 date(2026, 11, 1), "Management discussed the contribution from refining and the risks from energy-market disruption."),
    )),
    "HDFCBANK": Company(Instrument("HDFCBANK.NS", "HDFC Bank", "INR"), "Banking", (
        Evidence("Q2 FY27 financial filing", HDFC + "/about-us/financial-results/2026-2027/quarter-2/financial-results-for-the-quarter-ended-sep-30-2026.pdf#page=1",
                 date(2026, 10, 17)),
        Evidence("Q2 FY27 results release", HDFC + "/press-release/2026/q4-oct-dec/october/press-release-september-2026.pdf#page=1",
                 date(2026, 10, 17), "Standalone net interest income grew year over year. The bank also reported its net interest margin, which measures the spread it earns on assets."),
        Evidence("Earnings-call transcript", HDFC + "/about-us/financial-results/2026-2027/quarter-2/HDFCB-Transcript-Oct17-2026-vF.pdf#page=6",
                 date(2026, 10, 23), "Management discussed uneven monsoons as part of its assessment of agricultural lending."),
    )),
    "TCS": Company(Instrument("TCS.NS", "Tata Consultancy Services", "INR"), "IT services", (
        Evidence("Q2 FY27 NSE integrated filing", "https://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_INDAS_200121_08102026220810_iXBRL_WEB.html",
                 date(2026, 10, 8)),
        Evidence("Q2 FY27 results release", TCS + "/who-we-are/newsroom/press-release/tcs-financial-results-q2-fy-2027",
                 date(2026, 10, 8), "Consolidated revenue grew year over year in US dollars. Currency-neutral growth helps assess the underlying operating trend."),
        Evidence("Earnings-call transcript", TCS + "/content/dam/tcs/investor-relations/financial-statements/2026-27/q2/Management%20Commentary/Transcript%20of%20the%20Q2%202026-27%20Earnings%20Conference%20Call%20held%20on%20Oct%208%2C%202026.pdf#page=3",
                 date(2026, 10, 14), "Management said discretionary programs still faced scrutiny. Watch whether signed deals convert to revenue."),
    )),
    "BHARTIARTL": Company(Instrument("BHARTIARTL.NS", "Bharti Airtel", "INR"), "Telecom", (
        Evidence("Q2 FY27 audited financial filing", AIRTEL_Q2 + "/Published-Results.pdf#page=1",
                 date(2026, 11, 5)),
        Evidence("Q2 FY27 results release", AIRTEL_Q2 + "/Press-Release.pdf#page=2",
                 date(2026, 11, 5), "Consolidated revenue rose year over year. Airtel also reported higher average revenue per mobile user in India."),
        Evidence("Earnings-call transcript", AIRTEL_Q2 + "/Earnings-Call-Transcript-12112026.pdf#page=2",
                 date(2026, 11, 12)),
    )),
    "HINDUNILVR": Company(Instrument("HINDUNILVR.NS", "Hindustan Unilever", "INR"), "Consumer staples", (
        Evidence("Q2 FY27 outcome of board meeting",
                 HUL + "/files/outcome-of-board-meeting-press-release-and-investor-presentation-28102026.pdf#page=1",
                 date(2026, 10, 28)),
        Evidence("Q2 FY27 results release", HUL + "/news/press-releases/2026/results-for-the-quarter-ended-30th-september-2026/",
                 date(2026, 10, 28), "Underlying sales grew while reported profit after tax was flat. The company attributed the flat comparison to a one-off tax gain in the prior year."),
        Evidence("Earnings-call transcript", HUL + "/files/transcript-of-earnings-call-28102026.pdf#page=2",
                 date(2026, 11, 4)),
    )),
}
TICKERS = {company.instrument.symbol: ticker for ticker, company in COMPANIES.items()}


def local_forecast_path(ticker):
    return Path(__file__).parent / ".promptwaves" / f"{ticker.lower()}_forecast.json"


MACRO = (
    Evidence("RBI · December policy resolution",
             "https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=64116", date(2026, 12, 4),
             "The MPC raised the policy repo rate. See Monetary Policy Decisions, paragraph 2."),
    Evidence("MoSPI · October inflation release",
             "https://www.mospi.gov.in/uploads/latestReleases/latest_release_1794478693814_7c90e80f-9e64-4aa4-b44a-1dc727b0fed9_Press_Release_of_CPI_for_October_2026_.pdf#page=1",
             date(2026, 11, 12), "The release reports provisional headline CPI inflation. See Key Highlights on page 1."),
)
