"""Company identifiers and dated macro references."""

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from market_sources import EQUITY, IST, Instrument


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


COMPANIES = {
    "RELIANCE": Company(EQUITY, "Diversified"),
    "HDFCBANK": Company(Instrument("HDFCBANK.NS", "HDFC Bank", "INR"), "Banking"),
    "TCS": Company(Instrument("TCS.NS", "Tata Consultancy Services", "INR"), "IT services"),
    "BHARTIARTL": Company(Instrument("BHARTIARTL.NS", "Bharti Airtel", "INR"), "Telecom"),
    "HINDUNILVR": Company(Instrument("HINDUNILVR.NS", "Hindustan Unilever", "INR"), "Consumer staples"),
}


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
