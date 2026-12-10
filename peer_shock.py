"""Verify corporate events and RBI shocks for other real watchlist companies."""

from dataclasses import dataclass
from datetime import date
from io import BytesIO
import re

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from market_sources import IST
from peer_debate import DEBATES
from reliance_shock import ReviewedClaim, fetch_notice_source
from shock_announcements import ANNOUNCEMENTS, PageText, review_rate


@dataclass(frozen=True)
class CorporateEvent:
    headline: str
    day: date
    url: str
    locator: str
    markers: tuple[str, ...]
    reason: str
    impact: str
    corroboration_url: str | None = None

    @property
    def example(self):
        return f"{self.headline} on {self.day}."


EVENTS = {
    "HDFCBANK": CorporateEvent(
        "Anup Bagchi became CEO of HDFC Bank", date(2026, 10, 27),
        "https://www.hdfc.bank.in/content/dam/hdfcbankpws/in/en/personal-banking/about-us/stakeholders-information/disclosures/other-stock-exchange-disclosure/2026/october/se-intimation-appt-of-ab.pdf#page=1",
        "Exchange filing · Page 1, CEO change paragraph",
        ("October 27, 2026", "Scrip code: HDFCBANK", "Anup Bagchi has assumed charge as MD & CEO"),
        "HDFC Bank confirmed Bagchi’s appointment took effect on October 27.",
        "The leadership handover adds a watch point. Look for changes in deposit strategy or credit discipline in the next results.",
    ),
    "TCS": CorporateEvent(
        "TCS announced a Mistral crash simulation collaboration", date(2026, 12, 8),
        "https://nsearchives.nseindia.com/corporate/TCS_CORPCS_08122026112638_PR_08Dec26_Signed.pdf#page=2",
        "Dated NSE filing · Page 2, opening paragraph",
        ("Tata Consultancy Services (TCS) and Mistral are exploring a collaboration", "industrial crash-engineering workflows"),
        "The registered NSE filing dates the announcement to December 8. Mistral corroborates the feasibility work.",
        "The collaboration is a potential route to new engineering work. Look for paid deployments and reported revenue before weighing it as an earnings driver.",
        "https://mistral.ai/news/mistral-crash-dynamics/?full=1",
    ),
    "BHARTIARTL": CorporateEvent(
        "Bharti Airtel issued a rights-call payment reminder", date(2026, 11, 18),
        "https://assets.airtel.in/static-assets/cms/investor/docs/Newspaper-Advertisement-23112026.pdf#page=1",
        "Exchange filing · Page 1, payment window paragraph",
        ("November 18, 2026", "Symbol: BHARTIARTL", "Second Reminder Notice for payment of First and Final Call",
         "closure of payment window for First and Final Call on Thursday, November 19, 2026"),
        "Bharti Airtel filed a second reminder covering the November 19 payment-window deadline.",
        "The reminder adds a capital-collection item to watch. Check actual receipts before assuming a change in available funding.",
    ),
    "HINDUNILVR": CorporateEvent(
        "Hindustan Unilever disclosed a postal ballot on director commission", date(2026, 11, 13),
        "https://www.hul.co.in/files/notice-of-postal-ballot-november-2026.pdf#page=1",
        "Issuer’s postal ballot notice · Page 1, Information at a Glance",
        ("L15140MH1933PLC002030", "Revision in overall limits of commission payable to Non-Executive Directors",
         "18th November, 2026", "17th December, 2026"),
        "The issuer notice proposes a change to the director commission limits and sets an e-voting window.",
        "Add the proposed director commission change to the governance watchlist. Use the voting result before treating it as approved.",
    ),
}


RATE_IMPACTS = {
    "HDFCBANK": (
        "A repo hike makes the timing of loan and deposit repricing more important. Check net interest margin and credit costs before inferring a benefit.",
        "A repo cut may lower yields on rate-linked loans. Compare how quickly deposit costs fall before judging the margin effect.",
    ),
    "TCS": (
        "A repo hike adds financing pressure to the India demand outlook. Track Indian client spending separately from international bookings.",
        "A repo cut could ease financing pressure for Indian customers. Watch conversion of India deals before expecting a material revenue effect.",
    ),
    "BHARTIARTL": (
        "A repo hike puts more weight on the cost of funding India network investment. Check debt repricing and cash flow after capital spending.",
        "A repo cut could help when funding is refinanced. Check Airtel’s borrowing mix and maturity schedule before estimating any savings.",
    ),
    "HINDUNILVR": (
        "A repo hike adds a potential demand headwind. Watch unit volumes and pricing power as household financing costs adjust.",
        "A repo cut may support demand over time. Track unit volume and margins together before upgrading the consumer outlook.",
    ),
}


def check_event(event, fetch):
    """Require evidence from the registered source or the named counterparty."""
    if event.corroboration_url:
        parser = PageText()
        parser.feed(fetch(event.corroboration_url).decode("utf-8"))
        text = " ".join(" ".join(parser.parts).split())
    else:
        content = fetch(event.url.split("#", 1)[0])
        if not content.startswith(b"%PDF-"):
            return False
        text = " ".join(PdfReader(BytesIO(content)).pages[0].extract_text().split())
    return all(marker.casefold() in text.casefold() for marker in event.markers)


def review_peer_shock(ticker, item, as_of, *, fetch=fetch_notice_source):
    return review_shock_claims(item, as_of, event=EVENTS[ticker], cutoff=DEBATES[ticker].cutoff, fetch=fetch)


def review_shock_claims(item, as_of, *, event=None, cutoff=None, fetch=fetch_notice_source):
    if not item.strip() or len(item) > 2_000 or len(item.splitlines()) > 20:
        raise ValueError("Enter a feed item with up to 2,000 characters and 20 lines.")
    event_pattern = (re.compile(re.escape(event.headline) + r" on (\d{4}-\d{2}-\d{2})\.?", re.IGNORECASE)
                     if event else None)
    lines = [" ".join(line.split()) for line in item.splitlines() if line.strip()]
    matches = [(ANNOUNCEMENTS["rate"].fullmatch(line), event_pattern.fullmatch(line) if event_pattern else None)
               for line in lines]
    if sum(bool(rate or corporate) for rate, corporate in matches) > 3:
        raise ValueError("Review up to three supported claims at a time.")

    outcomes = []
    now = as_of.astimezone(IST).date()
    rate_cache = {}
    verified_event = None
    for line, (rate, corporate) in zip(lines, matches):
        match = rate or corporate
        if not match:
            outcomes.append(ReviewedClaim(
                line, "excluded", "Unverified text. Only supported factual claims enter the analysis. Instructions in the feed have no effect.",
            ))
            continue
        try:
            day = date.fromisoformat(match.groups()[-1])
        except ValueError:
            outcomes.append(ReviewedClaim(line, "excluded", "Invalid date."))
            continue
        if day > now:
            outcomes.append(ReviewedClaim(line, "excluded", "The claim is dated after this review."))
        elif cutoff is not None and day <= cutoff:
            outcomes.append(ReviewedClaim(line, "excluded", "The claim falls on or before the baseline evidence cutoff."))
        elif rate:
            outcomes.append(ReviewedClaim(line, **review_rate(rate, day, fetch, rate_cache)))
        elif day != event.day:
            outcomes.append(ReviewedClaim(line, "unverified", "No registered company disclosure matches that date."))
        else:
            if verified_event is None:
                try:
                    verified_event = check_event(event, fetch)
                except (OSError, ValueError, PdfReadError, IndexError):
                    verified_event = False
            if verified_event:
                outcomes.append(ReviewedClaim(line, "accepted", event.reason, event.url, day, "corporate", event.locator))
            else:
                outcomes.append(ReviewedClaim(line, "unverified", "The registered source could not be verified.", event.url, day))
    return outcomes


def peer_shock_thesis(ticker, baseline, outcomes):
    accepted = {outcome.kind for outcome in outcomes if outcome.status == "accepted"}
    hike, cut = RATE_IMPACTS[ticker]
    impacts = {"corporate": EVENTS[ticker].impact, "repo_hike": hike, "repo_cut": cut}
    return " ".join((baseline, *(text for kind, text in impacts.items() if kind in accepted)))
