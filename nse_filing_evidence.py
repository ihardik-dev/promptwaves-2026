"""Check NSE attachments and retain evidence with page and row citations."""

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
import hashlib
from io import BytesIO
from itertools import combinations
import re

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from filing_research import (
    ISSUER_NAMES, Filing as IssuerFiling, FilingPassage, Finding, FinancialObservation,
    extract_findings, index_passages, read_date,
)
from market_sources import IST
from nse_discovery import Filing, is_filing_url
from reliance_shock import fetch_notice_source


PDF_BYTES = 16_000_000
PDF_PAGES = 24
MONTH = r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?"
DAY = r"\d{1,2}(?:st|nd|rd|th)?"
WORD_DATE = rf"(?:(?:{MONTH}) {DAY}|{DAY} (?:{MONTH})),? +\d{{4}}"
DATE_TEXT = rf"(?:{WORD_DATE}|\d{{1,2}}[./-]\d{{1,2}}[./-]\d{{4}}|\d{{4}}-\d{{2}}-\d{{2}})"
DATE_MATCH = re.compile(rf"(?<!\w){DATE_TEXT}(?!\w)", re.I)
DATE_FIELD = re.compile(rf"(?:(?P<label>Date(?:d)?)(?:\s*[:.-]\s*|\s+))?(?P<date>{DATE_TEXT})[.]?", re.I)
SYMBOL = re.compile(r"\b(?P<label>(?:NSE\s+)?(?:Scrip|Trading|Stock)\s+Symbol|Symbol|Stock Code)"
                    r"\s*[:=-]\s*(?P<symbol>[A-Z0-9&-]+)", re.I)
EXCHANGE = re.compile(r"National\s+Stock\s+Exchange|\bNSE\s+Limited\b", re.I)
PERIOD = re.compile(r"\b(quarter|three months|half[ -]year|six months|nine months|financial year|year)\s+ended\b", re.I)
PERIOD_LABELS = {
    "three months": "Quarter ended", "six months": "Half year ended",
    "half-year": "Half year ended", "financial year": "Year ended",
}
UNIT = re.compile(r"(?:₹|INR\b|\bRs\.?)\s*(?:in\s+)?(crore|lakh|lac|million|thousand)s?\b", re.I)
NUMBER = re.compile(r"(?:\d+|\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})+,\d{3})(?:\.\d+)?")
METRICS = {
    r"revenue from operations": "Revenue from operations",
    r"total income": "Total income",
    r"profit\s*(?:/\s*\(loss\)|/\s*loss)?\s+after tax": "Profit after tax",
}
ROW_LABEL = re.compile(
    r"^(?:(?:[0-9]{1,2}|[IVX]{1,5}|[a-z])(?:[.)]|\s)\s*)?"
    rf"(?P<metric>{'|'.join(METRICS)})(?:\s*\([\d\s+\-IVX]+\))?$",
    re.I,
)
COMPLETION = re.compile(rf"\bthe Company has completed the Transaction on ({DATE_TEXT})\b", re.I)
ESG_RATING = re.compile(
    r"NSE Sustainability Ratings and Analytics Limited has assigned ESG rating of "
    r"[“\"]?(\d{1,3}(?:\.\d+)?)[”\"]? \(Rating category\s*[-–]\s*([A-Za-z ]{1,30})\) "
    r"to the Company for financial year (\d{4})\b", re.I,
)
RESULTS_SUMMARY = re.compile(rf"Consolidated Financial Results for the quarter ended ({DATE_TEXT})", re.I)
SUMMARY_METRICS = (
    ("revenue", "Consolidated revenue", re.compile(
        rf"\bachieved consolidated revenues? of ₹\s*([\d,.]+) crore for the quarter ended ({DATE_TEXT})\b", re.I)),
    ("profit", "Consolidated profit after tax", re.compile(
        rf"^The Company, for the quarter ended ({DATE_TEXT}), posted a Consolidated Profit After "
        r"Tax \(PAT\) of ₹\s*([\d,.]+) crore\b", re.I)),
)


@dataclass(frozen=True)
class FilingCheck:
    document_date: date | None = None
    findings: tuple[Finding, ...] = ()
    notes: tuple[str, ...] = ()
    unavailable: bool = False


@dataclass(frozen=True)
class PeriodColumn:
    start: int
    end: int
    ended: date
    period: str

    @property
    def center(self):
        return (self.start + self.end) / 2


def fetch_exchange_pdf(url):
    # The NSE archive serves attachments to requests with an exchange referer.
    return fetch_notice_source(url, max_bytes=PDF_BYTES, headers={
        "Accept": "application/pdf",
        "Referer": "https://www.nseindia.in/",
        "User-Agent": "PromptWaves Research/1.0",
    })


def parse_date(text):
    normalized = re.sub(r"(\d)(?:st|nd|rd|th)\b", r"\1", text, flags=re.I)
    normalized = re.sub(r"\bSept\b", "Sep", normalized.replace(",", ""), flags=re.I)
    normalized = " ".join(normalized.split())
    for format_ in ("%B %d %Y", "%b %d %Y", "%d %B %Y", "%d %b %Y", "%Y-%m-%d",
                    "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%Y"):
        day = read_date(normalized, format_)
        if day:
            return day
    return None


def normalized_name(text):
    return re.sub(r"\bltd\b", "limited", " ".join(re.findall(r"\w+", text.casefold().replace("&", " and "))))


def names_issuer(layout, name):
    issuer = normalized_name(name)
    for line in layout.splitlines():
        for part in re.split(r" {3,}", line.strip()):
            heading = normalized_name(part).removeprefix("for ")
            if heading == issuer or heading.startswith(issuer + " formerly known as "):
                return True
    return False


def cover_identity(layout, listing):
    if not EXCHANGE.search(" ".join(layout.split())):
        return False
    symbols = {match["symbol"].upper() for match in SYMBOL.finditer(layout)
               if match["label"].casefold() != "stock code" or not match["symbol"].isdigit()}
    if symbols and symbols != {listing.symbol}:
        return False
    # A signature or letterhead ties the name to the sender, rather than a company
    # merely mentioned in the subject or body.
    return names_issuer(layout, listing.name)


def cover_dates(layout, *, continuation=False):
    dates = set()
    body = continuation
    for line in layout.splitlines():
        if re.match(r"^\s*(?:Sub(?:ject)?[.:\s]|Dear\b|Reg(?:arding)?[.:])", line, re.I):
            body = True
        # Standalone dates above the subject and explicitly labeled signing dates.
        parts = [part.strip() for part in re.split(r" {3,}", line) if part.strip()]
        for part in parts:
            match = DATE_FIELD.fullmatch(" ".join(part.split()))
            if match and (not body or match["label"]):
                day = parse_date(match["date"])
                if day:
                    dates.add(day)
    return dates


def financial_columns(header):
    """Map each printed date to a period only if the grouped labels line up."""
    for line_number, line in enumerate(header):
        if not re.search(r"\bParticulars\b", line, re.I):
            continue
        dates = list(DATE_MATCH.finditer(line))
        groups = list(PERIOD.finditer(header[line_number - 1])) if line_number else []
        if not 2 <= len(dates) <= 12 or not groups or len(groups) > len(dates):
            continue
        ends = [parse_date(match[0]) for match in dates]
        if not all(ends):
            continue
        centers = [(match.start() + match.end()) / 2 for match in dates]
        spacing = min(right - left for left, right in zip(centers, centers[1:]))
        if spacing < 8:
            continue
        layouts = []
        for cuts in combinations(range(1, len(dates)), len(groups) - 1):
            edges = (0, *cuts, len(dates))
            periods = []
            for group, start, stop in zip(groups, edges, edges[1:]):
                label_center = (group.start() + group.end()) / 2
                block_center = (centers[start] + centers[stop - 1]) / 2
                if abs(label_center - block_center) >= spacing / 2:
                    break
                label = " ".join(group[1].lower().split())
                periods.extend([PERIOD_LABELS.get(label, f"{label.capitalize()} ended")] * (stop - start))
            if len(periods) == len(dates) and len(set(zip(periods, ends))) == len(dates):
                layouts.append(periods)
        if len(layouts) == 1:
            columns = tuple(PeriodColumn(match.start(), match.end(), ended, period)
                            for match, ended, period in zip(dates, ends, layouts[0]) if ended is not None)
            return line_number, columns
    return None


def read_amount(value):
    value = value.strip()
    negative = value.startswith(("-", "−", "("))
    if value.startswith("(") and value.endswith(")"):
        digits = value[1:-1].strip()
    elif value.startswith(("-", "−")):
        digits = value[1:]
    else:
        digits = value
    if not NUMBER.fullmatch(digits):
        return None
    amount = Decimal(digits.replace(",", ""))
    return amount.copy_negate() if negative else amount


def observations_for_row(line, columns, unit, scope):
    # Tail cells must be separable in the layout and each value must fit its
    # own date column. Count alone cannot detect a value shifted by extraction.
    parts = tuple(re.finditer(r"\S(?:.*?\S)?(?= {2,}|$)", line.rstrip()))
    cells = parts[-len(columns):]
    if len(parts) <= len(columns):
        return ()
    observations = []
    for index, (column, cell) in enumerate(zip(columns, cells)):
        center = (cell.start() + cell.end()) / 2
        left = (columns[index - 1].center + column.center) / 2 if index else column.start - 3
        right = ((column.center + columns[index + 1].center) / 2
                 if index + 1 < len(columns) else column.end + 3)
        amount = read_amount(cell[0])
        if not left < center < right or amount is None:
            return ()
        observations.append(FinancialObservation(amount, cell[0], unit, column.period, column.ended, scope))
    return tuple(observations)


def make_finding(id_, statement, filing, passage, observations=()):
    citation = f"NSE publication {filing.published.astimezone(IST):%d %b %Y} · PDF page {passage.page}, {passage.locator}"
    return Finding(id_, statement, citation, f"{filing.url}#page={passage.page}", passage, observations)


def results_summary_findings(layout, page, listing, filing, digest):
    paragraphs = index_passages((layout,))
    heading = next((match for paragraph in paragraphs if (match := RESULTS_SUMMARY.fullmatch(paragraph.text))), None)
    if not heading:
        return ()
    if not names_issuer(layout, listing.name):
        # Results releases may show the issuer in the body as its reporting group.
        group = normalized_name(listing.name).removesuffix(" limited") + " group"
        if f" {group} achieved consolidated revenue" not in " " + normalized_name(layout):
            return ()
    ended = parse_date(heading[1])
    if not ended or ended > filing.published.date():
        return ()
    findings = []
    for paragraph in paragraphs:
        for key, metric, pattern in SUMMARY_METRICS:
            match = pattern.search(paragraph.text)
            if not match:
                continue
            value, period = match.groups() if key == "revenue" else match.groups()[::-1]
            amount = read_amount(value)
            if amount is None or parse_date(period) != ended:
                continue
            passage = replace(paragraph, page=page, excerpt=match[0])
            observation = FinancialObservation(amount, value, "₹ crore", "Quarter ended", ended, "consolidated")
            findings.append(make_finding(f"nse:{digest}:summary:{key}", metric, filing, passage, (observation,)))
    return tuple(findings)


def table_findings(layout, page, listing, filing, digest):
    lines = [line for line in layout.splitlines() if line.strip()]
    titles = [i for i, line in enumerate(lines[:14])
              if re.search(r"\bfinancial results\s+for\b", " ".join(line.split()), re.I)]
    if not titles:
        return (), ()
    title = titles[0]
    scope = set(re.findall(r"\b(?:standalone|consolidated)\b", lines[title].lower()))
    if len(titles) != 1 or len(scope) != 1 or not names_issuer("\n".join(lines[:title]), listing.name):
        return (), (f"Page {page} · The financial table’s issuer or reporting scope could not be confirmed.",)
    reporting_scope = scope.pop()
    header = lines[title + 1:title + 12]
    header_result = financial_columns(header)
    if header_result is None:
        return (), (f"Page {page} · The financial table’s reporting periods could not be matched to its columns.",)
    header_line, columns = header_result
    scales = {match[1].lower() for line in header[:header_line] for match in UNIT.finditer(line)}
    if len(scales) != 1:
        return (), (f"Page {page} · The financial table’s currency and unit could not be confirmed.",)
    scale = scales.pop()
    unit = "₹ lakh" if scale == "lac" else f"₹ {scale}"
    body = lines[title + header_line + 2:]
    findings, notes = [], []
    for position, line in enumerate(body):
        # A row ordinal can occupy its own column to the left of the label.
        label = re.sub(r"^\s*(?:\d{1,2}|[IVX]{1,5}|[a-z])[.)]?\s{2,}", "", line.strip())
        label = re.split(r" {2,}", label, maxsplit=1)[0]
        match = ROW_LABEL.fullmatch(" ".join(label.split()))
        if not match:
            continue
        metric = next(name for pattern, name in METRICS.items() if re.fullmatch(pattern, match["metric"], re.I))
        observations = observations_for_row(line, columns, unit, reporting_scope)
        if not observations or any(item.ended > filing.published.astimezone(IST).date() for item in observations):
            notes.append(f"Page {page} · {metric} was omitted because its values could not be matched to every dated column.")
            continue
        statement = f"{reporting_scope.capitalize()} {metric.lower()}"
        passage = FilingPassage(page, position, " ".join(line.split()), f"“{label}” row")
        id_ = f"nse:{digest}:{reporting_scope}:{metric.lower().replace(' ', '-')}"
        findings.append(make_finding(id_, statement, filing, passage, observations))
    if not findings and not notes:
        notes.append(f"Page {page} · No supported financial row could be read.")
    return tuple(findings), tuple(notes)


def verify_nse_filing(listing, filing: Filing, *, fetch=fetch_exchange_pdf):
    if not is_filing_url(filing.url):
        return FilingCheck(notes=("The attachment link is outside the NSE corporate archive.",))
    try:
        content = fetch(filing.url)
    except OSError:
        return FilingCheck(notes=("The NSE PDF could not be downloaded.",), unavailable=True)
    except ValueError:
        return FilingCheck(notes=("The NSE PDF could not be downloaded within the attachment limits.",))
    if not content.startswith(b"%PDF-") or len(content) > PDF_BYTES:
        return FilingCheck(notes=("The attachment was too large or did not contain a PDF.",))
    published = filing.published.astimezone(IST).date()
    digest = hashlib.sha256(content).hexdigest()[:20]
    findings, notes = [], []
    try:
        pdf = PdfReader(BytesIO(content))
        page_count = len(pdf.pages)
        pages = pdf.pages[:PDF_PAGES]
        if not page_count:
            return FilingCheck(notes=("The attachment contained no PDF pages.",))
        layouts = [page.extract_text(extraction_mode="layout") for page in pages[:2]]
        cover = layouts[0]
        if not cover.strip():
            return FilingCheck(notes=("The PDF cover has no readable text. Scanned pages require OCR.",))
        if not cover_identity(cover, listing):
            return FilingCheck(notes=("The PDF cover did not confirm the selected issuer.",))
        dates = cover_dates(cover)
        if not dates and len(layouts) > 1 and names_issuer(layouts[1], listing.name):
            dates = cover_dates(layouts[1], continuation=True)
        if dates != {published}:
            return FilingCheck(notes=("The issuer’s letter date could not be matched to the NSE publication date.",))

        for paragraph in index_passages((cover,)):
            match = COMPLETION.search(paragraph.text)
            if match and (completed := parse_date(match[1])) and completed <= published:
                passage = replace(paragraph, excerpt=match[0])
                findings.append(make_finding(
                    f"nse:{digest}:transaction-completed",
                    f"The issuer reported completing the disclosed transaction on {completed:%d %b %Y}.",
                    filing, passage,
                ))
            rating = ESG_RATING.search(paragraph.text)
            if rating and 0 <= Decimal(rating[1]) <= 100 and int(rating[3]) <= published.year:
                findings.append(make_finding(
                    f"nse:{digest}:esg-rating",
                    f"The issuer disclosed an NSE Sustainability Ratings and Analytics ESG score of "
                    f"{rating[1]} for financial year {rating[3]}, rated {rating[2].strip()}.",
                    filing, replace(paragraph, excerpt=rating[0]),
                ))

        if listing.symbol in ISSUER_NAMES:
            try:
                known = extract_findings(listing.symbol, IssuerFiling(filing.category, filing.url, published), pdf)
            except ValueError:
                # The issuer-specific verifier only accepts its own cover format.
                known = ()
            findings.extend(known)

        summaries = []
        for index, page in enumerate(pages):
            layout = layouts[index] if index < len(layouts) else page.extract_text(extraction_mode="layout")
            page_findings, page_notes = table_findings(layout, index + 1, listing, filing, digest)
            findings.extend(page_findings)
            notes.extend(page_notes)
            if filing.results_candidate:
                summaries.extend(results_summary_findings(layout, index + 1, listing, filing, digest))
        if not any(finding.observations for finding in findings):
            findings.extend(summaries)
    except (PyPdfError, ValueError, IndexError, TypeError, RecursionError):
        return FilingCheck(notes=("The attachment could not be read as a supported PDF.",))

    unique = []
    for finding in findings:
        if sum(other.id == finding.id for other in findings) == 1:
            unique.append(finding)
    if len(unique) != len(findings):
        notes.append("Repeated findings were omitted because the source location or values were ambiguous.")
    if page_count > PDF_PAGES:
        notes.append(f"The check covered the first {PDF_PAGES} of {page_count} PDF pages.")
    if not unique and not notes:
        notes.append("The issuer and date matched. This PDF had no supported fact or confidently readable financial row.")
    return FilingCheck(published, tuple(unique), tuple(dict.fromkeys(notes)))
