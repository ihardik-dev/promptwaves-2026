"""Discover Reliance exchange filings and verify supported facts before analysis."""

import hashlib
import re
from dataclasses import dataclass
from datetime import date, datetime
from html.parser import HTMLParser
from io import BytesIO
from urllib.parse import quote, unquote, urlsplit

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from market_sources import FILING_DATE, IST
from reliance_debate import SIGNALS
from reliance_shock import ISSUER, fetch_notice_source


ANNOUNCEMENT_FEED = ISSUER + "/investor/resource-center/corporate-announcements"
ROW_LABEL = re.compile(r"Date: (\w{3} \d{1,2}, \d{4})\. Title: (.+)\.")
ISSUER_PDF = re.compile(r"/sites/default/files/\d{4}-\d{2}/[A-Za-z0-9 _.,()&-]+\.pdf")
LETTER_DATE = re.compile(r"(\w+ \d{1,2}, \d{4})\s+(?:BSE Limited|National Stock Exchange of India Limited)")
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
class Finding:
    id: str
    statement: str
    citation: str
    url: str


@dataclass(frozen=True)
class ResearchCheck:
    checked_at: datetime
    filing: Filing | None
    findings: tuple[Finding, ...] = ()
    digest: str = ""
    warning: str = ""


class AnnouncementIndex(HTMLParser):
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
                self.current = datetime.strptime(match[1], "%b %d, %Y").date(), match[2]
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


def extract_findings(filing, pdf):
    first = " ".join(pdf.pages[0].extract_text().split())
    letter_day = LETTER_DATE.search(first)
    if (
        not letter_day or datetime.strptime(letter_day[1], "%B %d, %Y").date() != filing.published
        or not re.search(r"\bTrading Symbol:\s*RELIANCE\b", first)
        or "For Reliance Industries Limited" not in first
    ):
        raise ValueError("The PDF did not confirm the issuer and publication date in its exchange letter.")

    findings = []
    penalty = GST_PENALTY.search(first)
    if penalty and float(penalty[1].replace(",", "")) > 0:
        findings.append(Finding("tax-penalty", "Reliance disclosed a GST penalty order.",
                                "Page 1 · Tax order paragraph", filing.url + "#page=1"))
        if "The Company intends to file an appeal against the Order." in first:
            findings.append(Finding("tax-appeal", "Reliance said it intended to appeal the GST order.",
                                    "Page 1 · Planned appeal", filing.url + "#page=1"))
        if "There is no impact on operations or other activities of the Company due to the Order." in first:
            findings.append(Finding("tax-operations", "Reliance reported no operational impact from this order.",
                                    "Page 1 · Issuer assessment of impact", filing.url + "#page=1"))

    # Limit results extraction to the quarterly performance section of a matching release.
    if "Media Release" in first and "Financial Results" in first:
        in_performance = False
        for page_no, page in enumerate(pdf.pages[1:4], start=2):
            text = " ".join(page.extract_text().split())
            if "Quarterly Performance (" in text:
                text = text.split("Quarterly Performance (", 1)[1]
                in_performance = True
            if not in_performance:
                continue
            for id_, (metric, pattern) in RESULT_FACTS.items():
                matches = re.findall(re.escape(metric) + " " + pattern, text, re.IGNORECASE)
                if len(matches) == 1 and float(matches[0][1]) > 0:
                    verb = "rose" if matches[0][0].lower() in ("increased", "higher") else "fell"
                    findings.append(Finding(id_, f"{metric} {verb} year over year.",
                                            f"Page {page_no} · Quarterly performance", filing.url + f"#page={page_no}"))
    # Ambiguous repeated metrics are withheld, even when both pages seem to agree.
    return tuple(fact for fact in findings if sum(other.id == fact.id for other in findings) == 1)


def refresh_reliance(as_of, *, fetch=fetch_notice_source):
    as_of = as_of.astimezone(IST)
    index = AnnouncementIndex()
    index.feed(fetch(ANNOUNCEMENT_FEED).decode("utf-8"))
    index.close()
    if not index.rows or not index.filings:
        raise ValueError("The issuer announcement feed did not contain recognizable dated filing links.")
    eligible = [doc for doc in index.filings.values() if FILING_DATE < doc.published < as_of.date()]
    if not eligible:
        return ResearchCheck(as_of, None)
    filing = max(eligible, key=lambda doc: doc.published)
    try:
        content = fetch(filing.url)
        if not content.startswith(b"%PDF-"):
            raise ValueError("Expected an issuer PDF.")
        findings = extract_findings(filing, PdfReader(BytesIO(content)))
    except (OSError, ValueError, PdfReadError, IndexError):
        return ResearchCheck(as_of, filing, warning="The latest PDF could not be verified.")
    warning = "" if findings else "The filing was verified. This release type has no supported fact extraction yet."
    return ResearchCheck(as_of, filing, findings, hashlib.sha256(content).hexdigest(), warning)


def prior_reliance_findings():
    return tuple(
        Finding(id_, f"{signal.metric} {signal.direction} year over year.",
                f"30 Oct 2026 · PDF page {signal.page}, Quarterly Performance", signal.url)
        for id_, signal in SIGNALS.items()
    )
