"""Discover dated NSE filings, completed-session prices, and company news leads."""

import csv
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from io import BytesIO, StringIO
import json
import re
from urllib.error import HTTPError
from urllib.parse import unquote, urlencode, urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree
from zipfile import ZipFile

from market_sources import FILING_MAX_AGE_DAYS, IST, REGULAR_CLOSE_READY, latest_expected_session


ANNOUNCEMENTS_PAGE = "https://www.nseindia.in/companies-listing/corporate-filings-announcements"
ANNOUNCEMENTS_API = "https://www.nseindia.in/api/corporate-announcements"
REPORTS_PAGE = "https://www.nseindia.in/all-reports"
ARCHIVE = "https://archives.nseindia.com"
FILING_HOSTS = {f"{host}.{domain}" for host in ("nsearchives", "archives")
                for domain in ("nseindia.com", "nseindia.in")}
NEWS_ORIGIN = "https://news.google.com"
FILING_DAYS = 30
NEWS_DAYS = 14
RESULTS_LIMIT = 5
REPORT_BYTES = 4_000_000


@dataclass(frozen=True)
class Filing:
    published: datetime
    category: str
    url: str
    results_candidate: bool = False

    @property
    def results_release(self):
        return self.results_candidate and self.category.strip().casefold() in {"press release", "media release"}


@dataclass(frozen=True)
class NewsLead:
    published: datetime
    headline: str
    publisher: str
    url: str


@dataclass(frozen=True)
class Close:
    series: str
    price: Decimal
    volume: int


@dataclass(frozen=True)
class EquityReport:
    session: date
    url: str
    quotes: dict[str, Close]


def download(url, *, accept, limit):
    request = Request(url, headers={"Accept": accept, "User-Agent": "PromptWaves Research/1.0"})
    with urlopen(request, timeout=5) as response:
        content = response.read(limit + 1)
    if len(content) > limit:
        raise ValueError("Source exceeded the download limit.")
    return content


def is_filing_url(link):
    try:
        url = urlsplit(link)
    except ValueError:
        return False
    return (url.scheme == "https" and url.netloc in FILING_HOSTS and not url.query and not url.fragment
            and bool(re.fullmatch(r"/corporate/[^/\\\x00-\x1f\x7f]+\.pdf", unquote(url.path), re.I)))


def discover_filings(symbol, now, *, include_results=False, announcement_day=None, fetch=download):
    days = FILING_MAX_AGE_DAYS if include_results else FILING_DAYS
    today = now.astimezone(IST).date()
    start = today - timedelta(days=days)
    end = today
    if announcement_day is not None:
        if not start <= announcement_day <= today:
            return ()
        start = end = announcement_day
    query = urlencode({
        "index": "equities", "symbol": symbol,
        "from_date": start.strftime("%d-%m-%Y"),
        "to_date": end.strftime("%d-%m-%Y"),
    })
    rows = json.loads(fetch(f"{ANNOUNCEMENTS_API}?{query}", accept="application/json", limit=8_000_000))
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("Unexpected NSE announcement response.")
    if rows and not any({"symbol", "an_dt", "attchmntFile"} <= row.keys() for row in rows):
        raise ValueError("NSE announcement fields were missing.")

    filings = {}
    for row in rows:
        if row.get("symbol") != symbol:
            continue
        stamp, link, category = (row.get(key) for key in ("an_dt", "attchmntFile", "desc"))
        if not all(isinstance(value, str) and value.strip() for value in (stamp, link, category)):
            continue
        try:
            published = datetime.strptime(stamp, "%d-%b-%Y %H:%M:%S").replace(tzinfo=IST)
        except ValueError:
            continue
        if start <= published.date() <= end and published <= now and is_filing_url(link):
            description = row.get("attchmntText") or ""
            is_outcome = category.strip().casefold() == "outcome of board meeting"
            is_release = category.strip().casefold() in {"press release", "media release"}
            results = category.strip().casefold() == "financial results" or (
                (is_outcome or is_release) and isinstance(description, str)
                and bool(re.search(r"\bfinancial results?\b", description, re.I))
            )
            previous = filings.get(link)
            if previous is None or (published, results) > (previous.published, previous.results_candidate):
                filings[link] = Filing(published, category, link, results)
    ordered = sorted(filings.values(), key=lambda item: item.published, reverse=True)
    if announcement_day is not None:
        return tuple(ordered[:10])
    recent = tuple(item for item in ordered if (today - item.published.date()).days <= FILING_DAYS)[:RESULTS_LIMIT]
    if not include_results:
        return recent
    results = tuple(item for item in ordered if item.results_candidate and not item.results_release)[:2]
    if not results:
        # Some exchanges' descriptions only say that the board meeting concluded.
        results = tuple(item for item in ordered if item.category.strip().casefold() == "outcome of board meeting")[:1]
    # Some press releases use generic announcement text. Include releases around
    # each selected board result, then let the PDF verifier confirm their content.
    result_days = {item.published.date() for item in results}
    releases = tuple(item for item in ordered if item.results_release or (
        item.category.strip().casefold() in {"press release", "media release"}
        and any(abs((item.published.date() - day).days) <= 1 for day in result_days)
    ))[:2]
    selected = recent + tuple(item for item in (*results, *releases) if item not in recent)
    release_urls = {item.url for item in releases}
    return tuple(replace(item, results_candidate=True) if item.url in release_urls else item for item in selected)


def read_equity_report(session, *, fetch=download):
    filename = f"BhavCopy_NSE_CM_0_0_0_{session:%Y%m%d}_F_0000.csv"
    url = f"{ARCHIVE}/content/cm/{filename}.zip"
    try:
        content = fetch(url, accept="application/zip", limit=REPORT_BYTES)
    except HTTPError as error:
        if error.code in (404, 410):
            return None
        raise

    with ZipFile(BytesIO(content)) as archive:
        member = archive.getinfo(filename) if filename in archive.namelist() else None
        if member is None or member.file_size > REPORT_BYTES:
            raise ValueError("Unexpected NSE report archive.")
        csv_text = archive.read(member).decode("utf-8-sig")
    reader = csv.DictReader(StringIO(csv_text))
    if not {"TradDt", "TckrSymb", "SctySrs", "ClsPric", "TtlTradgVol"} <= set(reader.fieldnames or ()):
        raise ValueError("Unexpected columns in the NSE report.")

    quotes = {}
    series_order = {"EQ": 0, "BE": 1, "BZ": 2}
    for row in reader:
        if row["TradDt"] != session.isoformat():
            raise ValueError("NSE report trade date did not match the requested date.")
        symbol, series = row["TckrSymb"], row["SctySrs"]
        if not symbol or series not in series_order:
            continue
        try:
            price = Decimal(row["ClsPric"] or "")
            volume = int(row["TtlTradgVol"] or "")
        except (InvalidOperation, ValueError):
            continue
        if price.is_finite() and price > 0 and volume >= 0:
            previous = quotes.get(symbol)
            if previous is None or series_order[series] < series_order[previous.series]:
                quotes[symbol] = Close(series, price, volume)
    if not quotes:
        raise ValueError("The NSE report contained no supported equity series.")
    return EquityReport(session, url, quotes)


def latest_equity_report(now, *, read=read_equity_report):
    local = now.astimezone(IST)
    latest = latest_expected_session(now)
    if latest is None:
        latest = local.date() - timedelta(days=int(local.time() < REGULAR_CLOSE_READY))
    for days_ago in range(7):
        report = read(latest - timedelta(days=days_ago))
        if report is not None:
            return report
    return None


def brand_name(name):
    return re.sub(r"\s+(?:limited|ltd\.?)$", "", name.strip(), flags=re.IGNORECASE)


def news_words(text):
    return re.findall(r"[^\W_]+", text.casefold().replace("&", " and "))


def competing_news_names(name, listed_names):
    identity = news_words(brand_name(name))
    if not identity:
        return ()
    phrase = " ".join(identity)
    competitors = set()
    for other in listed_names:
        tokens = news_words(brand_name(other))
        candidate = " ".join(tokens)
        if not candidate or f" {candidate} " in f" {phrase} ":
            continue
        if f" {phrase} " in f" {candidate} " or tokens[-1] == identity[0] or tokens[0] == identity[-1]:
            competitors.add(candidate)
    return tuple(sorted(competitors, key=lambda candidate: (-len(candidate), candidate)))


def search_news(name, now, *, competitors=(), fetch=download):
    brand = brand_name(name)
    query = urlencode({"q": f'"{brand}" when:{NEWS_DAYS}d', "hl": "en-IN", "gl": "IN", "ceid": "IN:en"})
    content = fetch(f"{NEWS_ORIGIN}/rss/search?{query}", accept="application/rss+xml", limit=800_000)
    if b"<!doctype" in content.lower():
        raise ValueError("Unexpected news feed document.")
    root = ElementTree.fromstring(content)
    channel = root.find("channel")
    if root.tag != "rss" or channel is None:
        raise ValueError("Expected a news RSS channel.")

    identity = news_words(brand)
    if not identity:
        return ()
    phrase = " ".join(identity)
    full_name = " ".join(news_words(name))
    other_issuers = re.compile(r"\b(?:" + "|".join(map(re.escape, competitors)) + r")\b") if competitors else None
    leads = []
    seen = set()
    for item in channel.findall("item"):
        publisher = item.findtext("source", "").strip()
        headline = item.findtext("title", "").strip().removesuffix(f" - {publisher}").strip()
        link = item.findtext("link", "").strip()
        try:
            published = parsedate_to_datetime(item.findtext("pubDate", ""))
            url = urlsplit(link)
        except ValueError:
            continue
        if (not published.tzinfo or not now - timedelta(days=NEWS_DAYS) <= published <= now
                or url.scheme != "https" or url.netloc != "news.google.com"
                or not url.path.startswith(("/rss/articles/", "/articles/"))):
            continue
        title_words = news_words(headline)
        normalized = " ".join(title_words)
        issuer_text = other_issuers.sub(" | ", normalized) if other_issuers else normalized
        if not normalized or normalized in seen or f" {phrase} " not in f" {issuer_text} ":
            continue
        if (len(identity) == 1 and f" {full_name} " not in f" {normalized} "
                and not {"share", "shares", "stock", "stocks", "nse", "earnings", "quarter", "ipo",
                         "profit", "revenue", "dividend", "ltd", "limited"}.intersection(title_words)):
            continue
        seen.add(normalized)
        leads.append(NewsLead(published, headline, publisher, link))
    return tuple(sorted(leads, key=lambda item: item.published, reverse=True)[:RESULTS_LIMIT])
