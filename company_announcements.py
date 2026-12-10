"""Match supported company claims to text in dated NSE disclosures."""

from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
import re

from filing_research import FilingPassage
from market_sources import IST
from nse_discovery import FILING_DAYS, Filing, discover_filings, is_filing_url
from nse_filing_evidence import DATE_TEXT, NUMBER, normalized_name, parse_date, read_announcement_passages


MONEY = rf"(?:₹\s*|(?:Rs\.?|INR)\s*)(?P<amount>{NUMBER.pattern})\s*(?:crores?|cr\.?)"
ORDER = r"(?:an?\s+)?(?:(?:fresh|new|repeat|significant|landmark)\s+)*\b(?:orders?|contracts?|order win)"
ORDER_CLAIM = re.compile(
    rf"(?:announced|won|secured|received|bagged)\s+{ORDER}\s+(?:of|worth|valued at)\s+{MONEY}", re.I,
)
COUNTERPARTY = r"[\w&.,'’() -]{2,100}"
MOU_CLAIM = re.compile(rf"signed (?:an? )?(?:MOU|memorandum of understanding) with (?P<party>{COUNTERPARTY})", re.I)
DATED = re.compile(r"(.+) on (\d{4}-\d{2}-\d{2})\.?", re.I)


@dataclass(frozen=True)
class AnnouncementClaim:
    day: date | None
    kind: str
    value: Decimal | str


@dataclass(frozen=True)
class AnnouncementReview:
    status: str
    reason: str
    claim: AnnouncementClaim | None = None
    filing: Filing | None = None
    passage: FilingPassage | None = None
    quote: str = ""
    thesis_change: str = ""


def issuer_pattern(listing):
    name = re.sub(r"\s+(?:Limited|Ltd\.?)$", "", listing.name, flags=re.I)
    return rf"(?:{re.escape(name)}(?:\s+(?:Limited|Ltd\.?))?|{re.escape(listing.symbol)})"


def parse_claim(listing, item):
    line = item.strip()
    if len(line) > 300 or len(line.splitlines()) != 1:
        return None
    predicate = " ".join(line.split()).removesuffix(".")
    day = None
    if dated := DATED.fullmatch(predicate):
        day = parse_date(dated[2])
        if day is None:
            return None
        predicate = dated[1]
    predicate = re.sub(rf"^{issuer_pattern(listing)}\s+", "", predicate, count=1, flags=re.I)
    if order := ORDER_CLAIM.fullmatch(predicate):
        return AnnouncementClaim(day, "order", Decimal(order["amount"].replace(",", "")))
    if mou := MOU_CLAIM.fullmatch(predicate):
        return AnnouncementClaim(day, "mou", normalized_name(mou["party"]))
    return None


def find_quote(listing, claim, passage):
    issuer = issuer_pattern(listing)
    if claim.kind == "order":
        direct = (rf"^(?:{issuer}|the company) (?:has )?(?:wins?|won|secures?|secured|receives?|received|bags?|bagged|"
                  rf"announced) {ORDER} (?:of|worth|valued at) {MONEY}(?=\s+(?:for|from)\b|[.,;]|$)")
        # A dated press-release lead may place the stock exchange codes after the issuer name.
        release = (rf"^(?:(?:[\w .-]+, )?{DATE_TEXT}\s*[:–—]\s+)?{issuer}(?: \([^)]{{1,100}}\))? "
                   rf"is pleased to announce {ORDER} (?:of|worth|valued at) {MONEY}(?=\s+(?:for|from)\b|[.,;]|$)")
        match = re.search(direct, passage.text, re.I) or re.search(release, passage.text, re.I)
        if match and Decimal(match["amount"].replace(",", "")) == claim.value:
            return match[0], (f"The disclosed ₹{claim.value:,} crore order adds to the work to track. "
                              "Check execution timing, revenue recognition, and margins in later filings.")
        return None

    mou = re.search(
        rf"(?:^|\bwe wish to inform you that ){issuer}(?: \([“\"]the Company[”\"]\))? "
        rf"(?:has )?(?:signed|entered into) (?:an? )?(?:MOU|Memorandum of Understanding)"
        rf"(?: dated (?P<day>{DATE_TEXT}))? with (?P<party>.+?)(?= \(| for | to |\.$|$)",
        passage.text, re.I,
    )
    if mou and normalized_name(mou["party"]) == claim.value and (
        mou["day"] is None or parse_date(mou["day"]) == claim.day
    ):
        return mou[0], (f"The signed memorandum with {mou['party']} adds a commercial development to track. "
                        "Check for binding orders and delivery terms before estimating revenue.")
    return None


def review_company_announcement(listing, item, now, *, discover=discover_filings, read=read_announcement_passages):
    claim = parse_claim(listing, item)
    if claim is None:
        return AnnouncementReview("unverified", "Enter one order-value or signed-memorandum claim in the format shown.")
    today = now.astimezone(IST).date()
    start = today - timedelta(days=FILING_DAYS)
    if claim.day is not None and not start <= claim.day <= today:
        return AnnouncementReview("unverified", f"Use an NSE publication date within the last {FILING_DAYS} days.")
    try:
        filings = discover(listing.symbol, now, announcement_day=claim.day)
    except (OSError, ValueError):
        return AnnouncementReview("unavailable", "The NSE announcements feed could not be checked.")

    skipped = 0
    for filing in filings:
        published = filing.published.astimezone(IST).date()
        if not start <= published <= today or (claim.day is not None and published != claim.day):
            continue
        if filing.published > now or not is_filing_url(filing.url):
            continue
        try:
            passages = read(listing, filing)
        except (OSError, ValueError):
            skipped += 1
            continue
        dated_claim = replace(claim, day=published)
        for passage in passages:
            if matched := find_quote(listing, dated_claim, passage):
                quote, change = matched
                return AnnouncementReview("verified", "The issuer's dated NSE filing confirms the claim.",
                                          dated_claim, filing, passage, quote, change)

    if not filings:
        when = "on that date" if claim.day else f"in the last {FILING_DAYS} days"
        return AnnouncementReview("unverified", f"No NSE PDF filing was found for the selected company {when}.")
    reason = "No checked NSE passage supports the submitted claim."
    if skipped:
        reason += f" {skipped} PDF(s) could not be read or verified."
    return AnnouncementReview("unavailable" if skipped == len(filings) else "unverified", reason)
