"""Check NSE attachments and retain evidence with page and row citations."""

from calendar import monthrange
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
import hashlib
from io import BytesIO
from itertools import combinations
import re
from unicodedata import normalize

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from filing_ocr import OCRUnavailable, read_scanned_layout
from filing_research import (
    ISSUER_NAMES, Filing as IssuerFiling, FilingPassage, Finding, FinancialObservation,
    extract_findings, index_passages, read_date,
)
from market_sources import FILING_MAX_AGE_DAYS, IST
from nse_discovery import Filing, is_filing_url
from reliance_shock import fetch_notice_source


PDF_BYTES = 16_000_000
RESULTS_PDF_BYTES = 32_000_000
PDF_PAGES = 24
RESULTS_PDF_PAGES = 32
MONTH = r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?"
DAY = r"\d{1,2}(?:st|nd|rd|th)?"
WORD_DATE = rf"(?:(?:{MONTH}) {DAY}|{DAY} (?:{MONTH})),? +\d{{4}}"
DATE_TEXT = rf"(?:{WORD_DATE}|\d{{1,2}}[./-]\d{{1,2}}[./-]\d{{4}}|\d{{4}}-\d{{2}}-\d{{2}})"
DATE_MATCH = re.compile(rf"(?<!\w){DATE_TEXT}(?!\w)", re.I)
DATE_FIELD = re.compile(rf"(?:(?P<label>Date(?:d)?)(?:\s*[:.-]\s*|\s+))?(?P<date>{DATE_TEXT})[.]?", re.I)
SYMBOL = re.compile(r"\b(?P<label>(?:NSE\s+)?(?:Scrip|Trading|Stock)\s+Symbol|Symbol|Stock Code)"
                    r"\s*[:=-]\s*(?P<symbol>[A-Z0-9&-]+)", re.I)
EXCHANGE = re.compile(r"National\s+Stock\s+Exchange|\bNSE\s+Limited\b", re.I)
PERIOD = re.compile(r"\b(quarter|three months|3 months|half[ -]year|six months?|6 months|nine months|financial year|year)\s+ended\b", re.I)
PERIOD_LABELS = {
    "three months": "Quarter ended", "3 months": "Quarter ended",
    "six months": "Half year ended", "six month": "Half year ended", "6 months": "Half year ended",
    "half-year": "Half year ended", "financial year": "Year ended",
}
UNIT = re.compile(r"(?:₹|INR\b|\bRs\.?)\s*(?:in\s+)?(crore|lakh|lac|million|thousand)s?\b", re.I)
NUMBER = re.compile(r"(?:\d+|\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})+,\d{3})(?:\.\d+)?")
METRICS = {
    r"revenue from operations|revenues": "Revenue from operations",
    r"total income": "Total income",
    r"(?:net )?profit\s*(?:/\s*\(loss\)|/\s*loss)?\s+after tax|PAT": "Profit after tax",
    r"total expenses": "Total expenses",
    r"finance costs?": "Finance costs",
    r"operating profit": "Operating profit",
    r"net profit \(before non-controlling interests\)": "Net profit before non-controlling interests",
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
RELEASE_CATEGORIES = {"press release", "media release"}
FISCAL_QUARTER = re.compile(r"\bQ([1-4])\s*FY\s*(\d{4}|\d{2})\b", re.I)
RELEASE_SECTION = re.compile(r"^((?:key performance|financial) highlights.*?)\s*\((consolidated|standalone)\):?$", re.I)
RELEASE_TABLE_SECTION = re.compile(
    r"^(?:key )?(consolidated|standalone) financial (?:highlights|performance)\s*:?$", re.I,
)
RELEASE_METRICS = (
    r"net sales|(?:consolidated )?revenue(?: from operations)?|net profit|profit after tax|PAT|total income|operating income"
    r"|total expenses|operating profit|finance costs"
)
RELEASE_AMOUNT = re.compile(
    rf"^(?P<label>{RELEASE_METRICS})\s+(?:stood at\s+|at\s+)?"
    r"(?:₹|INR|Rs\.?)\s*(?P<value>[\d,.]+)\s*(?:crores?|cr\.?)$", re.I,
)
RELEASE_QUARTER_DATE = re.compile(rf"\bquarter(?: and half[ -]year)? ended\s+({DATE_TEXT})", re.I)
RELEASE_UNIT = re.compile(r"\((?:₹|INR|Rs\.?)?\s*Cr\.?\s*\)", re.I)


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


def fetch_exchange_pdf(url, *, max_bytes=PDF_BYTES):
    # The NSE archive serves attachments to requests with an exchange referer.
    return fetch_notice_source(url, max_bytes=max_bytes, headers={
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


def cover_identity(layout, listing, continuation=""):
    if not EXCHANGE.search(" ".join(layout.split())):
        return False
    symbols = {match["symbol"].upper() for match in SYMBOL.finditer(layout)
               if match["label"].casefold() != "stock code" or not match["symbol"].isdigit()}
    if symbols and symbols != {listing.symbol}:
        return False
    # A signature or letterhead ties the name to the sender, rather than a company
    # merely mentioned in the subject or body.
    if names_issuer(layout, listing.name):
        return True
    # A multi-page cover letter can carry the sender's signature on page two.
    # Require the exact exchange symbol from page one as independent evidence.
    signature = f"for {normalized_name(listing.name)}"
    lines = [line for line in continuation.splitlines() if line.strip()]
    if symbols == {listing.symbol} and any(normalized_name(line) == signature for line in lines):
        return True
    # Letters addressed to several exchanges may omit a ticker and sign on
    # page two. Allow split PDF glyphs in a signature above the secretary title.
    return not symbols and any(
        normalized_name(line).replace(" ", "") == signature.replace(" ", "")
        and any(normalized_name(role) == "company secretary" for role in lines[index + 1:index + 5])
        for index, line in enumerate(lines)
    )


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


def cover_issue(cover, continuation, listing, published):
    if not cover_identity(cover, listing, continuation):
        return "The PDF cover did not confirm the selected issuer."
    dates = cover_dates(cover)
    if not dates and names_issuer(continuation, listing.name):
        dates = cover_dates(continuation, continuation=True)
    if dates != {published}:
        return "The issuer’s letter date could not be matched to the NSE publication date."
    return None


def read_announcement_passages(listing, filing, *, fetch=fetch_exchange_pdf):
    """Read the first six text pages of a dated, issuer-verified NSE disclosure."""
    if not is_filing_url(filing.url):
        raise ValueError("The PDF link is outside the NSE corporate archive.")
    content = fetch(filing.url)
    if not content.startswith(b"%PDF-") or len(content) > PDF_BYTES:
        raise ValueError("The attachment was too large or did not contain a PDF.")
    try:
        pdf = PdfReader(BytesIO(content))
        layouts = [page.extract_text(extraction_mode="layout") for page in pdf.pages[:6]]
    except PyPdfError as error:
        raise ValueError("The attachment could not be read as a PDF.") from error
    if not layouts or not layouts[0].strip():
        raise ValueError("The PDF cover has no readable text.")
    cover, *rest = layouts
    issue = cover_issue(cover, rest[0] if rest else "", listing, filing.published.astimezone(IST).date())
    if issue:
        raise ValueError(issue)
    return tuple(index_passages(layouts))


def financial_columns(header):
    """Map each printed date to a period only if the grouped labels line up."""
    for line_number, line in enumerate(header):
        if not re.search(r"\bParticulars\b", line, re.I):
            continue
        dates = [(match.start(), match.end(), parse_date(match[0])) for match in DATE_MATCH.finditer(line)]
        groups = list(PERIOD.finditer(header[line_number - 1])) if line_number else []
        if not dates and line_number + 1 < len(header):
            # Some result tables print the month/day and the year on separate
            # lines. Accept only a one-to-one horizontal match.
            months = list(re.finditer(rf"\b(?:{MONTH}) {DAY},?(?!\w)", line, re.I))
            years = list(re.finditer(r"\b\d{4}\b", header[line_number + 1]))
            if len(months) == len(years) == len(groups) and all(
                month.start() <= year.start() <= month.end() + 3 for month, year in zip(months, years)
            ):
                dates = [(year.start(), year.end(), parse_date(f"{month[0]} {year[0]}"))
                         for month, year in zip(months, years)]
        if not 2 <= len(dates) <= 12 or not groups or len(groups) > len(dates):
            continue
        ends = [ended for _, _, ended in dates]
        if not all(ends):
            continue
        centers = [(start + end) / 2 for start, end, _ in dates]
        spacing = min(right - left for left, right in zip(centers, centers[1:]))
        if spacing < 8:
            continue
        layouts, descending_layouts = [], []
        for cuts in combinations(range(1, len(dates)), len(groups) - 1):
            edges = (0, *cuts, len(dates))
            periods = []
            descending = True
            for group, start, stop in zip(groups, edges, edges[1:]):
                label_center = (group.start() + group.end()) / 2
                block_center = (centers[start] + centers[stop - 1]) / 2
                if abs(label_center - block_center) >= spacing / 2:
                    break
                descending &= all(left > right for left, right in zip(ends[start:stop - 1], ends[start + 1:stop]))
                label = " ".join(group[1].lower().split())
                periods.extend([PERIOD_LABELS.get(label, f"{label.capitalize()} ended")] * (stop - start))
            if len(periods) == len(dates) and len(set(zip(periods, ends))) == len(dates):
                layouts.append(periods)
                if descending:
                    descending_layouts.append(periods)
        if len(layouts) > 1 and len(descending_layouts) == 1:
            layouts = descending_layouts
        if len(layouts) == 1:
            columns = tuple(PeriodColumn(start, end, ended, period)
                            for (start, end, ended), period in zip(dates, layouts[0]) if ended is not None)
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


def scanned_results_findings(content, listing, filing, digest, page_indexes):
    # Read the same page at two resolutions. A row is usable only when its
    # latest observation agrees, including the date, unit, and scope.
    findings = []
    for index in page_indexes:
        def read(width):
            layout = read_scanned_layout(content, index, width=width, top_fraction=0.9)
            if filing.results_release:
                return release_findings(layout, index + 1, listing, filing, digest, scanned=True)
            return table_findings(layout, index + 1, listing, filing, digest, scanned=True)[0]

        candidates = read(1450)
        if not candidates:
            continue
        repeats = read(1650)
        for candidate in candidates:
            matches = [item for item in repeats if item.id == candidate.id]
            if len(matches) != 1:
                continue
            confirmed = tuple(item for item in candidate.observations if item in matches[0].observations)
            latest = max(candidate.observations, key=lambda item: (item.ended, item.period == "Quarter ended"))
            if latest in confirmed:
                findings.append(replace(candidate, observations=confirmed))
        if len(findings) >= 2:
            break
    return tuple(findings)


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


def fiscal_quarter_end(quarter):
    number, year = map(int, quarter.groups())
    if year < 100:
        year += 2000
    month = (6, 9, 12, 3)[number - 1]
    year -= month != 3
    return date(year, month, monthrange(year, month)[1]) if year > 0 else None


def release_findings(layout, page, listing, filing, digest, *, scanned=False):
    """Read issuer results highlights from a separately filed press release."""
    lines = normalize("NFKC", layout).splitlines()
    published = filing.published.astimezone(IST).date()
    issuer = normalized_name(listing.name)
    introduction = " ".join(normalized_name(line) for line in lines[:30])
    stated_dates = {parse_date(match[1]) for match in RELEASE_QUARTER_DATE.finditer(" ".join(" ".join(lines[:30]).split()))}
    intro_names_issuer = (
        f" {issuer} " in f" {introduction} "
        or re.search(rf"\bNSE\s*:\s*{re.escape(listing.symbol)}(?![\w&-])", " ".join(lines[:30]), re.I)
    )
    findings = []
    for index, line in enumerate(lines):
        text = " ".join(line.split())
        table_heading = RELEASE_TABLE_SECTION.fullmatch(text)
        if table_heading and intro_names_issuer:
            findings.extend(release_table_rows(
                lines, index, page, filing, digest, table_heading[1].lower(), published, stated_dates, scanned=scanned,
            ))
            continue
        heading = RELEASE_SECTION.fullmatch(text)
        if not heading:
            continue
        title, scope = heading.groups()
        scope = scope.lower()
        # Issuer-named sections must match exactly. An unnamed section requires
        # a release that explicitly identifies the issuer in the introduction.
        quarter = FISCAL_QUARTER.search(title)
        if quarter is not None:
            if normalized_name(title[quarter.end():]) != issuer:
                continue
            ended = fiscal_quarter_end(quarter)
            if ended is None or not 0 <= (published - ended).days <= FILING_MAX_AGE_DAYS:
                continue
            if stated_dates and stated_dates != {ended}:
                continue
            for row, raw in enumerate(lines[index + 1:], index + 1):
                text = " ".join(raw.split()).lstrip("▪•–- ").strip()
                if not text:
                    if row > index + 1:
                        break
                    continue
                if RELEASE_SECTION.fullmatch(text):
                    break
                match = RELEASE_AMOUNT.fullmatch(text)
                if match and (amount := read_amount(match["value"])) is not None:
                    label = match["label"]
                    observation = FinancialObservation(amount, match["value"], "₹ crore", "Quarter ended", ended, scope)
                    findings.append(release_finding(filing, digest, page, row, text, label, (observation,)))
        elif title.casefold() == "key performance highlights" and intro_names_issuer:
            findings.extend(release_table_rows(
                lines, index, page, filing, digest, scope, published, stated_dates, scanned=scanned,
            ))
    return tuple(findings)


def release_finding(filing, digest, page, row, text, label, observations):
    scope = observations[0].scope
    metric = "profit after tax" if label.casefold() == "pat" else label.lower().removeprefix(scope + " ")
    id_ = f"nse:{digest}:{scope}:release-{metric.replace(' ', '-')}"
    passage = FilingPassage(page, row, text, f"results release, “{label}” line")
    return make_finding(id_, f"{scope.capitalize()} {metric} (issuer results release)", filing, passage, observations)


def release_table_rows(lines, index, page, filing, digest, scope, published, stated_dates, *, scanned):
    # Quarterly columns can be adjacent to growth percentages and half-year
    # columns. Read only numbers aligned with a labeled fiscal quarter.
    header_lines = range(index + 1, min(index + 7, len(lines)))
    particulars = next((row for row in header_lines if re.search(r"\bParticulars\b", lines[row], re.I)), None)
    if particulars is None:
        return ()
    header_index = next((row for row in range(particulars, min(particulars + 3, len(lines)))
                         if FISCAL_QUARTER.search(lines[row])), None)
    if header_index is None:
        return ()
    labels = " ".join(lines[particulars:header_index + 1])
    scales = {match[1].casefold() for match in UNIT.finditer(labels)}
    if RELEASE_UNIT.search(labels):
        scales.add("crore")
    if len(scales) != 1:
        return ()
    scale = scales.pop().replace("lac", "lakh")
    header = lines[header_index]
    columns = [PeriodColumn(m.start(), m.end(), ended, "Quarter ended")
               for m in FISCAL_QUARTER.finditer(header) if (ended := fiscal_quarter_end(m)) is not None]
    if not columns or len({column.ended for column in columns}) != len(columns):
        return ()
    latest = max(column.ended for column in columns)
    if not 0 <= (published - latest).days <= FILING_MAX_AGE_DAYS or (stated_dates and stated_dates != {latest}):
        return ()
    findings = []
    for index, line in enumerate(lines[header_index + 1:header_index + 20], header_index + 1):
        if not line.strip() or RELEASE_SECTION.fullmatch(" ".join(line.split())) or RELEASE_TABLE_SECTION.fullmatch(" ".join(line.split())):
            break
        cells = tuple(re.finditer(r"\S(?:.*?\S)?(?= {2,}|$)", line.rstrip()))
        if not cells or not re.fullmatch(RELEASE_METRICS, cells[0][0], re.I):
            continue
        observations = []
        for column in columns:
            aligned = [
                cell[0] for cell in cells[1:]
                if column.start - 3 <= (cell.start() + cell.end()) / 2 <= column.end + 3
            ]
            if len(aligned) != 1 or (amount := read_amount(aligned[0])) is None:
                continue
            observations.append(FinancialObservation(amount, aligned[0], f"₹ {scale}", column.period, column.ended, scope))
        # An unreadable comparison in a scan can be omitted. The latest quarter
        # still needs an aligned value, which must match the second OCR pass.
        if len(observations) == len(columns) or (scanned and any(item.ended == latest for item in observations)):
            findings.append(release_finding(filing, digest, page, index, " ".join(line.split()), cells[0][0],
                                            tuple(observations)))
    return tuple(findings)


def table_findings(layout, page, listing, filing, digest, *, scanned=False):
    lines = [line for line in layout.splitlines() if line.strip()]
    titles = [i for i, line in enumerate(lines[:14])
              if re.search(r"\bfinancial results\s+for\b", " ".join(line.split()), re.I)]
    embedded = False
    if not titles and filing.results_candidate and not scanned:
        titles = [i for i, line in enumerate(lines[:60]) if re.fullmatch(
            r"Extracted from the Condensed Consolidated Statement of Comprehensive Income under IFRS for:",
            " ".join(line.split()), re.I,
        )]
        embedded = bool(titles)
    if not titles:
        return (), ()
    title = titles[0]
    scope = set(re.findall(r"\b(?:standalone|consolidated)\b", lines[title].lower()))
    header_text = "\n".join(lines[:title])
    issuer = names_issuer(header_text, listing.name)
    expected = normalized_name(listing.name)
    if embedded:
        issuer = any(normalized_name(line) == expected + " and subsidiaries" for line in lines[:title])
    if scanned and not issuer:
        issuer = any(normalized_name(line).replace(" ", "") == expected.replace(" ", "") for line in lines[:title])
    if len(titles) != 1 or len(scope) > 1 or (not scope and not scanned) or not issuer:
        return (), (f"Page {page} · The financial table’s issuer or reporting scope could not be confirmed.",)
    reporting_scope = scope.pop() if scope else "unspecified"
    header = lines[title + 1:title + 12]
    if scanned:
        header = [re.sub(r"\bYoar(?=\s+ended\b)", "Year", line, flags=re.I) for line in header]
        header = [re.sub(r"\b(Rs\.)\s*in\s*(crores?|lakhs?|lacs?|millions?|thousands?)\b",
                         r"\1 in \2", line, flags=re.I) for line in header]
        header = [re.sub(r"\b(\d{1,2}\.\d{1,2}):(\d{4})\b", r"\1.\2", line)
                  for line in header]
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
        label = re.sub(r"^\s*(?:\([a-z]\)|(?:\d{1,2}|[IVX]{1,5}|[a-z])[.)]?)\s{2,}", "", line.strip())
        label = re.split(r" {2,}", label, maxsplit=1)[0]
        match = ROW_LABEL.fullmatch(" ".join(label.split()))
        if not match:
            continue
        metric = next(name for pattern, name in METRICS.items() if re.fullmatch(pattern, match["metric"], re.I))
        observations = observations_for_row(line, columns, unit, reporting_scope)
        if not observations or any(item.ended > filing.published.astimezone(IST).date() for item in observations):
            notes.append(f"Page {page} · {metric} was omitted because its values could not be matched to every dated column.")
            continue
        statement = (f"{metric} (reporting scope unspecified)" if reporting_scope == "unspecified"
                     else f"{reporting_scope.capitalize()} {metric.lower()}")
        passage = FilingPassage(page, position, " ".join(line.split()), f"“{label}” row")
        id_ = f"nse:{digest}:{reporting_scope}:{metric.lower().replace(' ', '-')}"
        findings.append(make_finding(id_, statement, filing, passage, observations))
    if not findings and not notes:
        notes.append(f"Page {page} · No supported financial row could be read.")
    return tuple(findings), tuple(notes)


def verify_nse_filing(listing, filing: Filing, *, fetch=fetch_exchange_pdf):
    if not is_filing_url(filing.url):
        return FilingCheck(notes=("The attachment link is outside the NSE corporate archive.",))
    max_bytes = RESULTS_PDF_BYTES if filing.results_candidate and not filing.results_release else PDF_BYTES
    max_pages = RESULTS_PDF_PAGES if max_bytes == RESULTS_PDF_BYTES else PDF_PAGES
    try:
        content = fetch_exchange_pdf(filing.url, max_bytes=max_bytes) if fetch is fetch_exchange_pdf else fetch(filing.url)
    except OSError:
        return FilingCheck(notes=("The NSE PDF could not be downloaded.",), unavailable=True)
    except ValueError:
        return FilingCheck(notes=(f"The NSE PDF exceeded the {max_bytes // 1_000_000} MB download limit.",))
    if not content.startswith(b"%PDF-") or len(content) > max_bytes:
        return FilingCheck(notes=("The attachment was too large or did not contain a PDF.",))
    published = filing.published.astimezone(IST).date()
    digest = hashlib.sha256(content).hexdigest()[:20]
    findings, notes = [], []
    try:
        pdf = PdfReader(BytesIO(content))
        page_count = len(pdf.pages)
        pages = pdf.pages[:max_pages]
        if not page_count:
            return FilingCheck(notes=("The attachment contained no PDF pages.",))
        layouts = [page.extract_text(extraction_mode="layout") for page in pages[:2]]
        cover = layouts[0]
        scanned_release = not cover.strip() and filing.results_release
        if scanned_release:
            try:
                cover = read_scanned_layout(content, 0)
            except OCRUnavailable:
                return FilingCheck(notes=("The results release cover is scanned and OCR could not read it.",))
            if not cover.strip():
                return FilingCheck(notes=("OCR found no readable text on the scanned results release cover.",))
        elif not cover.strip():
            return FilingCheck(notes=("The PDF cover has no readable text. OCR is available for results releases.",))
        continuation = layouts[1] if len(layouts) > 1 else ""
        if issue := cover_issue(cover, continuation, listing, published):
            return FilingCheck(notes=(issue,))

        if scanned_release:
            try:
                recovered = scanned_results_findings(content, listing, filing, digest, range(1, min(page_count, 3)))
            except OCRUnavailable:
                return FilingCheck(published, notes=("The cover matched, but OCR could not read the results pages.",))
            if not recovered:
                return FilingCheck(published, notes=(
                    "OCR confirmed the scanned cover, but no financial row in the first two results pages passed both reads.",
                ))
            return FilingCheck(published, recovered, notes=(
                "The scanned cover matched. The cited figures agreed across two OCR reads at different resolutions.",
            ))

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

        summaries, scanned_pages = [], []
        for index, page in enumerate(pages):
            layout = layouts[index] if index < len(layouts) else page.extract_text(extraction_mode="layout")
            if 0 < index < 4 and not layout.strip():
                scanned_pages.append(index)
            page_findings, page_notes = table_findings(layout, index + 1, listing, filing, digest)
            findings.extend(page_findings)
            notes.extend(page_notes)
            if filing.results_candidate:
                summaries.extend(results_summary_findings(layout, index + 1, listing, filing, digest))
            if filing.category.strip().casefold() in RELEASE_CATEGORIES:
                summaries.extend(release_findings(layout, index + 1, listing, filing, digest))
        if not any(finding.observations for finding in findings):
            findings.extend(summaries)
        if filing.results_candidate and scanned_pages and sum(bool(finding.observations) for finding in findings) < 2:
            try:
                recovered = scanned_results_findings(content, listing, filing, digest, scanned_pages)
            except OCRUnavailable:
                notes.append("The cover matched, but OCR could not read the scanned results pages.")
            else:
                findings.extend(recovered)
                notes.append(
                    "The cited scanned figures agreed across two OCR reads at different resolutions." if recovered
                    else "The scanned results pages yielded no financial row that passed both OCR reads."
                )
    except (PyPdfError, ValueError, IndexError, TypeError, RecursionError):
        return FilingCheck(notes=("The attachment could not be read as a supported PDF.",))

    unique = []
    for finding in findings:
        if sum(other.id == finding.id for other in findings) == 1:
            unique.append(finding)
    if len(unique) != len(findings):
        notes.append("Repeated findings were omitted because the source location or values were ambiguous.")
    if page_count > max_pages:
        notes.append(f"The check covered the first {max_pages} of {page_count} PDF pages.")
    if not unique and not notes:
        if filing.results_candidate:
            notes.append("Issuer and date matched, but the results PDF had no financial row with readable labels and values.")
        else:
            notes.append("The issuer and date matched. This PDF had no supported fact or confidently readable financial row.")
    return FilingCheck(published, tuple(unique), tuple(dict.fromkeys(notes)))
