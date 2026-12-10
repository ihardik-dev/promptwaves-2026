"""Discover current issuer filings and verify evidence from their PDF attachments."""

import hashlib
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from html.parser import HTMLParser
from io import BytesIO
from urllib.parse import quote, unquote, urlsplit

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from market_sources import FILING_MAX_AGE_DAYS, IST
from reliance_shock import ISSUER, fetch_notice_source


RELIANCE_FEED = ISSUER + "/investor/resource-center/corporate-announcements"
AIRTEL_FEED = "https://www.airtel.in/about-bharti/equity/shares/stock-exchange-submissions"
FILING_FEEDS = {"RELIANCE": RELIANCE_FEED, "BHARTIARTL": AIRTEL_FEED}
ISSUER_NAMES = {"RELIANCE": "Reliance Industries Limited", "BHARTIARTL": "Bharti Airtel Limited"}
ROW_LABEL = re.compile(r"Date: (\w{3} \d{1,2}, \d{4})\. Title: (.+)\.")
ISSUER_PDF = re.compile(r"/sites/default/files/\d{4}-\d{2}/[A-Za-z0-9 _.,()&-]+\.pdf")
AIRTEL_PDF = re.compile(r"/static-assets/cms/investor/docs/[A-Za-z0-9 /_.,()&-]+\.pdf")
LETTER_DATE = re.compile(r"(\w+ \d{1,2}, \d{4})\s+(?:BSE Limited|National Stock Exchange of India Limited)")
TABLE_ROW = re.compile(r"(?m)^[ \t]*([1-7])[ \t]*\.(?=[ \t\r\n])")
GST_PENALTY = re.compile(
    r"levying on the Company a penalty of Rs\. ([\d,]+(?:\.\d+)?) crore under Section \d+ of "
    r"the Gujarat Goods and Services Tax(?: Act)?, 2017",
)
RESULT_FACTS = {
    "gross-revenue": ("Gross Revenue", r"(increased|decreased) by (\d+(?:\.\d+)?)%\s+Y-o-Y"),
    "finance-costs": ("Finance Costs", r"(increased|decreased) by (\d+(?:\.\d+)?)%\s+Y-o-Y"),
    "oil-gas-ebitda": ("Oil and Gas segment EBITDA", r"was (higher|lower) by (\d+(?:\.\d+)?)% on Y-o-Y basis"),
}


@dataclass(frozen=True)
class Filing:
    title: str
    url: str
    published: date


@dataclass(frozen=True)
class FilingPassage:
    page: int
    position: int
    text: str
    locator: str
    excerpt: str = ""


@dataclass(frozen=True)
class FinancialObservation:
    amount: Decimal
    reported_value: str
    unit: str
    period: str
    ended: date
    scope: str


@dataclass(frozen=True)
class Finding:
    id: str
    statement: str
    citation: str
    url: str
    passage: FilingPassage | None = None
    observations: tuple[FinancialObservation, ...] = ()


@dataclass(frozen=True)
class ResearchCheck:
    checked_at: datetime
    filing: Filing | None
    findings: tuple[Finding, ...] = ()
    digest: str = ""
    warning: str = ""
    recent: tuple[Filing, ...] = ()


class RelianceIndex(HTMLParser):
    def __init__(self):
        super().__init__()
        self.current = None
        self.filings = {}
        self.rows = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get("role") == "row":
            self.current = None
            match = ROW_LABEL.fullmatch(attrs.get("aria-label") or "")
            if match:
                self.rows += 1
                day = read_date(match[1], "%b %d, %Y")
                if day:
                    self.current = day, match[2]
        if tag == "a" and self.current is not None:
            target = urlsplit(attrs.get("href") or "")
            path = unquote(target.path)
            if (
                target.netloc in ("", "rilstaticasset.akamaized.net", "www.ril.com")
                and target.scheme in ("", "https") and ISSUER_PDF.fullmatch(path)
                and not target.query
            ):
                published, title = self.current
                url = ISSUER + quote(path)
                self.filings.setdefault(url, Filing(title, url, published))
            self.current = None


class AirtelIndex(HTMLParser):
    def __init__(self):
        super().__init__()
        self.filings = {}
        self.rows = 0
        self.cells = None
        self.text = None
        self.pdf = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.cells, self.text, self.pdf = [], None, None
        elif self.cells is not None and tag == "td":
            self.text = []
        elif self.text is not None and tag == "a" and self.pdf is None:
            target = urlsplit(dict(attrs).get("href") or "")
            path = unquote(target.path)
            if (target.scheme == "https" and target.netloc == "assets.airtel.in" and not target.query
                    and AIRTEL_PDF.fullmatch(path) and ".." not in path.split("/")):
                self.pdf = f"https://assets.airtel.in{quote(path)}"

    def handle_data(self, data):
        if self.text is not None:
            self.text.append(data)

    def handle_endtag(self, tag):
        if tag == "td" and self.text is not None:
            self.cells.append(" ".join(" ".join(self.text).split()))
            self.text = None
        elif tag == "tr" and self.cells is not None:
            if len(self.cells) >= 2 and self.cells[1].startswith("Date of Release "):
                self.rows += 1
                published = read_date(self.cells[1].removeprefix("Date of Release "), "%B %d, %Y")
                title = self.cells[0].removeprefix("Description ")
                if self.pdf and published and title:
                    self.filings.setdefault(self.pdf, Filing(title, self.pdf, published))
            self.cells, self.text = None, None


def read_date(value, format_):
    try:
        return datetime.strptime(value, format_).date()
    except ValueError:
        return None


def index_passages(pages):
    passages = []
    for page_no, text in enumerate(pages, start=1):
        blocks = re.split(r"\n[ \t]*\n", text)
        paragraphs = [" ".join(block.split()) for block in blocks if block.strip()]
        for paragraph, text in enumerate(paragraphs, start=1):
            passages.append(FilingPassage(page_no, len(passages), text, f"paragraph {paragraph}"))
    return passages


def extract_findings(ticker, filing, pdf):
    pages = tuple(page.extract_text() or "" for page in pdf.pages[:4])
    passages = index_passages(pages)
    first = " ".join(passage.text for passage in passages if passage.page == 1)
    letter_day = LETTER_DATE.search(first)
    if (
        not letter_day or read_date(letter_day[1], "%B %d, %Y") != filing.published
        or not re.search(rf"\b(?:Trading )?Symbol:\s*{re.escape(ticker)}\b", first, re.IGNORECASE)
        or f"for {ISSUER_NAMES[ticker]}".casefold() not in first.casefold()
    ):
        raise ValueError("The PDF did not confirm the issuer and publication date in its exchange letter.")

    findings = []

    def add(id_, statement, passage):
        citation = f"{filing.published:%d %b %Y} · PDF page {passage.page}, {passage.locator}"
        findings.append(Finding(id_, statement, citation, f"{filing.url}#page={passage.page}", passage))

    penalty = GST_PENALTY.search(first)
    if penalty and float(penalty[1].replace(",", "")) > 0:
        issuer = ISSUER_NAMES[ticker].removesuffix(" Limited")
        facts = (
            ("tax-penalty", penalty[0], f"{issuer} disclosed a GST penalty order."),
            ("tax-appeal", "The Company intends to file an appeal against the Order.",
             f"{issuer} said it intended to appeal the GST order."),
            ("tax-operations", "There is no impact on operations or other activities of the Company due to the Order.",
             f"{issuer} reported no operational impact from this order."),
        )
        for id_, excerpt, statement in facts:
            for passage in passages:
                if passage.page == 1 and excerpt in passage.text:
                    add(id_, statement, passage)

    # Limit results extraction to the quarterly performance section of a matching release.
    if "Media Release" in first and "Financial Results" in first:
        in_performance = False
        for passage in passages:
            if passage.page == 1:
                continue
            text = passage.text
            if "Quarterly Performance (" in text:
                text = text.split("Quarterly Performance (", 1)[1]
                in_performance = True
            if not in_performance:
                continue
            for id_, (metric, pattern) in RESULT_FACTS.items():
                matches = re.findall(re.escape(metric) + " " + pattern, text, re.IGNORECASE)
                for direction, value in matches:
                    if float(value) > 0:
                        verb = "rose" if direction.lower() in ("increased", "higher") else "fell"
                        add(id_, f"{metric} {verb} year over year.", passage)
    if "Notice received by the Company from the Department of Telecommunications" in first:
        for page_no, annex in enumerate(pages[1:], start=2):
            for id_, statement, passage in extract_penalty_table(annex, page_no):
                add(id_, statement, passage)

    # Ambiguous repeated metrics are withheld, even when both pages seem to agree.
    return tuple(fact for fact in findings if sum(other.id == fact.id for other in findings) == 1)


def extract_penalty_table(text, page_no):
    """Accept the numbered regulatory annex only when its table and rows are intact."""
    if not re.search(r"(?m)^\s*Sl\. No\.\s+Particular\s+Information/Remarks\s*$", text):
        return ()
    markers = tuple(TABLE_ROW.finditer(text))
    if tuple(marker[1] for marker in markers) != tuple("1234567"):
        return ()
    rows = {}
    for idx, marker in enumerate(markers):
        end = markers[idx + 1].start() if idx + 1 < len(markers) else len(text)
        rows[int(marker[1])] = " ".join(text[marker.end():end].split())
    amount = re.search(r"Notice imposing a penalty of Rs\.\s*(\d{1,3}(?:,\d{2})*,\d{3}|\d+)\s+for alleged\b",
                       rows[2], re.I)
    if not amount or not int(amount[1].replace(",", "")):
        return ()

    statements = {2: ("dot-penalty", f"The company reported a telecom regulator penalty notice for ₹{amount[1]}.")}
    if re.search(r"maximum financial impact/implication\s+is to the extent of the penalty levied", rows[6], re.I):
        statements[6] = "dot-impact", "The company estimates its maximum financial impact at the penalty amount."
    if re.search(r"company has opted not to contest and pay the penalty", rows[7], re.I):
        statements[7] = "dot-response", "The company said it would pay the penalty without contesting it."
    return tuple(
        (id_, statement, FilingPassage(page_no, index, rows[rank], f"annexure row {rank}"))
        for index, (rank, (id_, statement)) in enumerate(statements.items())
    )


def fetch_filing_source(url):
    # The issuer index includes several financial years in a single response.
    return fetch_notice_source(url, max_bytes=4_000_000)


def refresh_company(ticker, as_of, *, fetch=fetch_filing_source, live=False):
    as_of = as_of.astimezone(IST)
    index = {"RELIANCE": RelianceIndex, "BHARTIARTL": AirtelIndex}[ticker]()
    index.feed(fetch(FILING_FEEDS[ticker]).decode("utf-8"))
    index.close()
    if not index.rows or not index.filings:
        raise ValueError("The issuer announcement feed did not contain recognizable dated filing links.")
    # A listing observed from the live page is already public. Date-only replay stays conservative.
    cutoff = as_of.date() + timedelta(days=live)
    eligible = sorted((doc for doc in index.filings.values() if doc.published < cutoff),
                      key=lambda doc: doc.published, reverse=True)
    if not eligible:
        return ResearchCheck(as_of, None)
    recent = tuple(eligible[:5])
    inspected = None
    for filing in recent[:3]:
        if (as_of.date() - filing.published).days > FILING_MAX_AGE_DAYS:
            break
        try:
            content = fetch(filing.url)
            if not content.startswith(b"%PDF-"):
                raise ValueError("Expected an issuer PDF.")
            findings = extract_findings(ticker, filing, PdfReader(BytesIO(content)))
        except (OSError, ValueError, PdfReadError, IndexError):
            continue
        if findings:
            return ResearchCheck(as_of, filing, findings, hashlib.sha256(content).hexdigest(), recent=recent)
        inspected = inspected or filing
    if inspected is not None:
        warning = "A filing was verified. Its release type has no supported fact extraction yet."
    elif (as_of.date() - recent[0].published).days > FILING_MAX_AGE_DAYS:
        warning = "The latest filing listed is outside the desk’s evidence freshness window."
    else:
        warning = "The latest listed PDFs could not be verified."
    return ResearchCheck(as_of, inspected or recent[0], warning=warning, recent=recent)
