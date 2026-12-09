"""Verify repo-rate claims and the registered Reliance GST disclosure."""

import re
from datetime import date, datetime
from decimal import Decimal
from html.parser import HTMLParser
from io import BytesIO

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from market_sources import FILING_DATE


RATE_EXAMPLE = "RBI raised the repo rate by 50 bps to 6.00% on 2026-12-04."
TAX_EXAMPLE = "Reliance disclosed a GST penalty on 2026-12-01."
RBI = "https://www.rbi.org.in"
RBI_INDEX = RBI + "/Scripts/Annualpolicy.aspx"
TAX_FILING = "https://www.ril.com/sites/default/files/2026-12/RIL_SE_011226.pdf"
TAX_DAY = date(2026, 12, 1)

ANNOUNCEMENTS = {
    "rate": re.compile(
        r"RBI (raised|increased|hiked|cut|reduced) (?:the )?(?:policy )?repo rate by "
        r"(\d{1,3}) (?:bps|basis points)(?: to (\d{1,2}(?:\.\d{1,2})?)%)? on (\d{4}-\d{2}-\d{2})\.?",
        re.IGNORECASE,
    ),
    "tax": re.compile(
        r"Reliance(?: Industries(?: Limited)?)? disclosed a GST penalty on (\d{4}-\d{2}-\d{2})\.?",
        re.IGNORECASE,
    ),
}
RATE_RELEASE = re.compile(
    r"Resolution of the Monetary Policy Committee \(MPC\)\s+(\w+)\s+\d{1,2}\s+to\s+(\d{1,2}),\s+(\d{4})"
    r'[\s\S]{0,220}?href=["\']https://www\.rbi\.org\.in/scripts/BS_PressReleaseDisplay\.aspx\?prid=(\d+)["\']',
    re.IGNORECASE,
)
RATE_DECISION = re.compile(
    r"MPC voted(?: unanimously)? to (increase|reduce) the policy repo rate under the liquidity adjustment "
    r"facility \(LAF\) by (\d+) bps to (\d+(?:\.\d+)?) per cent\.",
    re.IGNORECASE,
)


class PageText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.ignored = None

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.ignored = tag

    def handle_endtag(self, tag):
        if tag == self.ignored:
            self.ignored = None

    def handle_data(self, data):
        if self.ignored is None:
            self.parts.append(data)


def read_rate_decision(day, fetch):
    index = fetch(RBI_INDEX).decode("utf-8")
    ids = {
        release_id
        for month, last_day, year, release_id in RATE_RELEASE.findall(index)
        if datetime.strptime(f"{month} {last_day}, {year}", "%B %d, %Y").date() == day
    }
    if len(ids) != 1:
        return None, None
    url = f"{RBI}/Scripts/BS_PressReleaseDisplay.aspx?prid={next(iter(ids))}"
    parser = PageText()
    parser.feed(fetch(url).decode("utf-8"))
    text = " ".join(" ".join(parser.parts).split())
    published = re.search(r"Date\s*:\s*(\w{3} \d{1,2}, \d{4})", text)
    if not published or datetime.strptime(published[1], "%b %d, %Y").date() != day:
        return url, None
    _, heading, paragraphs = text.partition("Monetary Policy Decisions")
    matches = RATE_DECISION.findall(paragraphs.split("Growth and Inflation Outlook", 1)[0])
    if not heading or len(matches) != 1:
        return url, None
    direction, amount, level = matches[0]
    return url, (direction.lower(), int(amount), Decimal(level))


def review_rate(match, day, fetch, cache):
    key = "rate", day
    if key not in cache:
        try:
            cache[key] = read_rate_decision(day, fetch)
        except (OSError, ValueError):
            cache[key] = (None, None)
    url, decision = cache[key]
    if decision is None:
        return {
            "status": "unverified", "reason": "No matching rate decision could be verified in the RBI resolution index.",
            "source_url": url, "day": day,
        }

    direction, amount, level = decision
    asserted = "reduce" if match[1].lower() in ("cut", "reduced") else "increase"
    agrees = direction == asserted and amount == int(match[2]) and (match[3] is None or level == Decimal(match[3]))
    action = "raised" if direction == "increase" else "cut"
    return {
        "status": "accepted" if agrees else "contradicted",
        "reason": f"The RBI {action} the repo rate by {amount} basis points to {level:.2f}%.",
        "source_url": url, "day": day, "kind": "repo_hike" if direction == "increase" else "repo_cut",
        "locator": "RBI resolution · Monetary Policy Decisions, paragraph 2",
    }


def review_tax(day, fetch, cache):
    if day != TAX_DAY:
        return {"status": "unverified", "reason": "No registered GST disclosure matches that date."}
    if "tax" not in cache:
        try:
            content = fetch(TAX_FILING)
            if not content.startswith(b"%PDF-"):
                raise ValueError("Expected an issuer PDF.")
            text = " ".join(PdfReader(BytesIO(content)).pages[0].extract_text().split())
            cache["tax"] = all(phrase in text for phrase in (
                "December 1, 2026 BSE Limited",
                "Trading Symbol: RELIANCE",
                "levying on the Company a penalty",
                "alleging incorrect availment of input tax credit",
                "intends to file an appeal against the Order",
            ))
        except (OSError, ValueError, PdfReadError, IndexError):
            cache["tax"] = False
    return {
        "status": "accepted" if cache["tax"] else "unverified",
        "reason": (
            "Reliance disclosed a GST penalty over alleged incorrect input tax credit and said it intended to appeal."
            if cache["tax"] else "The registered GST disclosure could not be verified."
        ),
        "source_url": TAX_FILING + "#page=1", "day": day, "kind": "gst_penalty",
        "locator": "Regulation 30 disclosure · Order and appeal paragraphs, page 1",
    }


def review_announcement(kind, match, day, fetch, cache):
    if day <= FILING_DATE:
        return {"status": "excluded", "reason": "The announcement predates or falls on the baseline filing date."}
    if kind == "rate":
        return review_rate(match, day, fetch, cache)
    return review_tax(day, fetch, cache)
