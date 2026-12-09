"""Fetch a local, sourced Reliance and NIFTY 50 end-of-day snapshot."""

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from io import BytesIO
from math import isfinite
from urllib.parse import quote
from urllib.request import urlopen
from zoneinfo import ZoneInfo

from pypdf import PdfReader


IST = ZoneInfo("Asia/Kolkata")
DAY = timedelta(days=1)
YAHOO_TERMS = "https://in.help.yahoo.com/kb/SLN2310.html"
RIL_TERMS = "https://www.ril.com/legal-notice"
FILING_URL = "https://www.ril.com/sites/default/files/2026-10/SE_30102026_MR.pdf"
EXCHANGE_FILING_PAGE = "https://links.sgx.com/FileOpen/SE_30102026_MR.ashx?App=Announcement&FileID=910005#page=3"
FILING_DATE = date(2026, 10, 30)
FILING_LOCATOR = "PDF page 3, Quarterly Performance (2Q FY27 vs 2Q FY26), Gross Revenue bullet"
FILING_MAX_AGE_DAYS = 120
FILING_LIMIT = 5_000_000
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


def fetch_history(symbol, timeout):
    import yfinance

    yfinance.config.debug.hide_exceptions = False
    history = yfinance.Ticker(symbol).history(
        period="1mo", interval="1d", auto_adjust=False, timeout=timeout,
    )
    closes = {}
    for timestamp, raw_close in history.get("Close", {}).items():
        if timestamp.tzinfo is None:
            raise ValueError("Yahoo daily timestamps have no exchange time zone.")
        session = timestamp.tz_convert(IST).date()
        price = float(raw_close)
        if isfinite(price) and price > 0:
            if session in closes:
                raise ValueError("Yahoo daily prices contain duplicate sessions.")
            closes[session] = price
    return closes


def fetch_filing(timeout):
    with urlopen(FILING_URL, timeout=timeout) as response:
        data = response.read(FILING_LIMIT + 1)
    if len(data) > FILING_LIMIT:
        raise ValueError("Issuer response exceeds the size limit.")
    return data


def filing_passage(content):
    if not content.startswith(b"%PDF-"):
        raise ValueError("Issuer response is missing a PDF header.")
    pdf = PdfReader(BytesIO(content))
    cover = " ".join(pdf.pages[0].extract_text().split())
    page = " ".join(pdf.pages[2].extract_text().split())
    if "October 30, 2026" not in cover or "Trading Symbol: RELIANCE" not in cover:
        raise ValueError("Filing date or issuer differs from the registered source.")
    headline = "Quarterly Performance (2Q FY27 vs 2Q FY26)"
    section_at = page.find(headline)
    if section_at == -1:
        raise ValueError("Expected results section not found in issuer PDF.")
    passage = re.search(
        r"Gross Revenue increased by [\d.]+% Y-o-Y to ₹ [\d,]+ crore "
        r"\(\$ [\d.]+ billion\)\.", page[section_at:],
    )
    if passage is None:
        raise ValueError("Expected gross revenue sentence not found in issuer PDF.")
    return passage.group()


def market_report(as_of, timeout, history=fetch_history):
    expected = latest_expected_session(as_of)
    local_time = as_of.astimezone(IST)
    latest_eligible = local_time.date()
    if local_time.time() < REGULAR_CLOSE_READY:
        latest_eligible -= DAY

    rows = []
    series = []
    for instrument in (EQUITY, BENCHMARK):
        source = {
            "provider": "Yahoo Finance via yfinance",
            "url": instrument.source_url,
            "terms": YAHOO_TERMS,
            "public_display": "Do not redistribute Yahoo Finance data.",
        }
        row = dict(symbol=instrument.symbol, name=instrument.name, unit=instrument.unit,
                   source=source, basis="Daily Close (auto_adjust=False)")
        try:
            prices = {
                day: value for day, value in history(instrument.symbol, timeout).items()
                if day <= latest_eligible
            }
            row["retrieved_at_ist"] = datetime.now(IST).isoformat(timespec="seconds")
            if not prices:
                row["error"] = "No valid completed daily closes in the provider response."
        except Exception as exc:
            prices = {}
            row["error"] = f"Quote provider could not supply usable daily data ({type(exc).__name__})."
        row["latest_available_session"] = max(prices).isoformat() if prices else None
        series.append(prices)
        rows.append(row)

    shared = series[0].keys() & series[1].keys()
    paired = max(shared) if shared else None
    for row, prices in zip(rows, series):
        day = paired if paired is not None else max(prices, default=None)
        row["session"] = day.isoformat() if day else None
        row["close"] = prices.get(day)
        row["age_days"] = (local_time.date() - day).days if day else None
        row["freshness"] = session_freshness(day, expected)

    return {
        "paired_session": paired.isoformat() if paired else None,
        "comparison_ready": paired is not None and paired == expected,
        "expected_session": expected.isoformat() if expected else None,
        "calendar_source": CALENDAR_URL,
        "closing_auction_source": AUCTION_URL,
        "eligibility_threshold_ist": "16:00 on a trading day",
        "observations": rows,
    }


def filing_report(as_of, timeout, download=fetch_filing):
    age = (as_of.astimezone(IST).date() - FILING_DATE).days
    record = {
        "title": "Reliance Q2 FY27 consolidated and standalone results media release",
        "published_date": FILING_DATE.isoformat(),
        "published_time_known": False,
        "period_ended": "2026-09-30",
        "age_days": age if age >= 0 else None,
        "freshness": "unavailable",
        "source": {
            "publisher": "Reliance Industries Limited",
            "url": FILING_URL + "#page=3",
            "terms": RIL_TERMS,
            "public_display": "Source link for reference; no clearance for republishing the excerpt.",
        },
        "locator": FILING_LOCATOR,
    }
    if age <= 0:
        record["error"] = "The exact publication time is unavailable on the filing date."
        if age < 0:
            record["error"] = "The registered filing is later than this report."
        return record
    try:
        content = download(timeout)
        record["retrieved_at_ist"] = datetime.now(IST).isoformat(timespec="seconds")
        record["passage"] = filing_passage(content)
        record["sha256"] = hashlib.sha256(content).hexdigest()
        record["freshness"] = "dated_release" if age <= FILING_MAX_AGE_DAYS else "stale"
    except Exception as exc:
        record["error"] = f"Could not verify the issuer PDF and passage ({type(exc).__name__})."
    return record


def print_report(report):
    market, filing = report["market"], report["filing"]
    print(f"PromptWaves local research | as of {report['as_of_ist']} (IST)")
    print(f"Expected completed session: {market['expected_session'] or 'calendar unverified'}")
    print(f"Shared session: {market['paired_session'] or 'unavailable; comparison skipped'}")
    if market["paired_session"] and not market["comparison_ready"]:
        print("The shared session is stale or its freshness cannot be verified.")
    for row in market["observations"]:
        value = f"{row['close']:,.2f} {row['unit']}" if row["close"] is not None else "unavailable"
        print(f"\n{row['name']} ({row['symbol']}): {value}")
        age = f"{row['age_days']} calendar day(s) old" if row["age_days"] is not None else "no age"
        print(f"  Session: {row['session'] or 'none'} | {row['freshness'].replace('_', ' ')}"
              f" | {age} | latest seen: {row['latest_available_session'] or 'none'}")
        print(f"  Source: {row['source']['provider']} · {row['source']['url']}")
        print(f"  {row['basis']} | retrieved: {row.get('retrieved_at_ist', 'unavailable')}")
        if "error" in row:
            print(f"  {row['error']}")
    print(f"\n{filing['title']}")
    print(f"  Published: {filing['published_date']} (time unspecified) | "
          f"age: {filing['age_days']} days | {filing['freshness'].replace('_', ' ')}")
    print(f"  Source: {filing['source']['url']}")
    print(f"  Locator: {filing['locator']} | retrieved: {filing.get('retrieved_at_ist', 'unavailable')}")
    if "passage" in filing:
        print(f"  Passage: {filing['passage']}")
    if "error" in filing:
        print(f"  {filing['error']}")
    print("\nLocal educational research. See README for source and public display terms.")


def public_check(report):
    """Export only dates and verification status from the local report."""
    market, filing = report["market"], report["filing"]
    return {
        "checked_at_ist": report["as_of_ist"],
        "paired_session": market["paired_session"],
        "sessions": {row["symbol"]: row["session"] for row in market["observations"]},
        "verified_filing_date": filing["published_date"] if "passage" in filing else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="Emit a machine-readable local report.")
    output.add_argument("--public-json", action="store_true", help="Emit only dates and verification status.")
    parser.add_argument("--timeout", type=float, default=10, help="Per-request timeout in seconds.")
    args = parser.parse_args()
    if not isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be finite and greater than zero")
    as_of = datetime.now(IST)
    report = {
        "as_of_ist": as_of.isoformat(timespec="seconds"),
        "market": market_report(as_of, args.timeout),
        "filing": filing_report(as_of, args.timeout),
    }
    if args.public_json:
        print(json.dumps(public_check(report), indent=2))
    elif args.json:
        print(json.dumps(report, indent=2))
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print_report(report)
    complete = report["market"]["comparison_ready"] and report["filing"]["freshness"] == "dated_release"
    return 0 if complete else 1


if __name__ == "__main__":
    raise SystemExit(main())
