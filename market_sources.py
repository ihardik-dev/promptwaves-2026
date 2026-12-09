"""Source locations and freshness rules shared by the CLI and dashboard."""

from dataclasses import dataclass
from datetime import date, time, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo


IST = ZoneInfo("Asia/Kolkata")
DAY = timedelta(days=1)
FILING_URL = "https://www.ril.com/sites/default/files/2026-10/SE_30102026_MR.pdf"
EXCHANGE_FILING_PAGE = "https://links.sgx.com/FileOpen/SE_30102026_MR.ashx?App=Announcement&FileID=910005#page=3"
FILING_DATE = date(2026, 10, 30)
FILING_LOCATOR = "PDF page 3, Quarterly Performance (2Q FY27 vs 2Q FY26), Gross Revenue bullet"
FILING_MAX_AGE_DAYS = 120
CALENDAR_URL = "https://nsearchives.nseindia.com/content/circulars/CMTR71775.pdf"
AUCTION_URL = "https://www.nseindia.com/static/trade/continuous-markets-FAQs"
REGULAR_CLOSE_READY = time(16)  # Our eligibility threshold, including closing auction and data lag.

# NSE/CMTR/71775. Scope completeness checks to the event month, when the schedule is known.
DECEMBER_HOLIDAYS = {date(2026, 12, 25)}


@dataclass(frozen=True)
class Instrument:
    symbol: str
    name: str
    unit: str

    @property
    def source_url(self):
        return f"https://finance.yahoo.com/quote/{quote(self.symbol)}/history/"


EQUITY = Instrument("RELIANCE.NS", "Reliance Industries Limited", "INR")
BENCHMARK = Instrument("^NSEI", "NIFTY 50 price index", "index points")


def latest_expected_session(as_of):
    """Return the latest expected NSE close in the verified December 2026 calendar."""
    instant = as_of.astimezone(IST)
    session = instant.date()
    if instant.time() < REGULAR_CLOSE_READY:
        session -= DAY
    while session.year == 2026 and session.month == 12:
        if session.weekday() < 5 and session not in DECEMBER_HOLIDAYS:
            return session
        session -= DAY
    return None


def session_freshness(session, expected):
    if session is None:
        return "unavailable"
    if expected is None:
        return "calendar_unverified"
    if session < expected:
        return "stale"
    if session > expected:
        return "calendar_conflict"
    return "latest_expected_close"
