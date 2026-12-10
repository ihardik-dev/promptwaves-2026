"""Check judge-supplied repayment claims against Reliance's published notices."""

import re
from dataclasses import dataclass
from datetime import date, datetime
from html.parser import HTMLParser
from io import BytesIO
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from market_sources import IST
from shock_announcements import ANNOUNCEMENTS, review_announcement


ISSUER = "https://www.ril.com"
NOTICES = ISSUER + "/investors/resource-center/notices"
EXAMPLE = "Reliance repaid commercial paper INE002A14MC2 on 2026-12-04."
RUMOUR = "Reliance missed repayment of commercial paper INE002A14MC2 on 2026-12-04."
CLAIM = re.compile(
    r"Reliance(?: Industries(?: Limited)?)? (repaid|missed repayment of) commercial paper "
    r"(?:ISIN[ :]+)?(INE002[A-Z0-9]{6}) on (\d{4}-\d{2}-\d{2})\.?",
    re.IGNORECASE,
)
NOTICE = re.compile(
    r"Date: (\w{3} \d{1,2}, \d{4})\. Title: Re-payment .*?\b(INE002[A-Z0-9]{6})\b",
    re.IGNORECASE,
)
PDF_PATH = re.compile(r"/sites/default/files/\d{4}-\d{2}/[\w-]+\.pdf", re.ASCII)


class IssuerOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or target.netloc != urlsplit(req.full_url).netloc:
            raise OSError("The official source redirected outside the issuer site.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_notice_source(url, *, max_bytes=2_000_000, headers=None):
    request = Request(url, headers=headers or {})
    with build_opener(IssuerOnly()).open(request, timeout=5) as response:
        content = response.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise ValueError("The source exceeded the size limit.")
    return content


class RepaymentNotices(HTMLParser):
    def __init__(self):
        super().__init__()
        self.current = None
        self.links = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get("role") == "row":
            self.current = None
            match = NOTICE.match(attrs.get("aria-label") or "")
            if match:
                day = datetime.strptime(match[1], "%b %d, %Y").date()
                self.current = day, match[2].upper()
        if tag == "a" and self.current is not None:
            target = urlsplit(attrs.get("href") or "")
            if (
                target.netloc in ("", "rilstaticasset.akamaized.net", "www.ril.com")
                and target.scheme in ("", "https")
                and PDF_PATH.fullmatch(target.path)
            ):
                self.links.setdefault(self.current, set()).add(ISSUER + target.path)
            self.current = None


@dataclass(frozen=True)
class ReviewedClaim:
    text: str
    status: str
    reason: str
    source_url: str | None = None
    day: date | None = None
    kind: str | None = None
    locator: str = "Issuer payment confirmation · PDF page 1"


def confirms_repayment(content, day, isin):
    if not content.startswith(b"%PDF-"):
        return False
    text = " ".join(PdfReader(BytesIO(content)).pages[0].extract_text().split())
    if "For Reliance Industries Limited" not in text or "BSE Limited" not in text:
        return False
    pattern = (
        r"We (?:hereby )?confirm that the maturity proceeds of (?:the )?Commercial Papers?"
        r"(?: \(CP\))? bearing ISIN\s*[-–:]?\s*" + re.escape(isin)
        + r" ha(?:ve|s) been duly paid to all the holders of the said (?:Commercial Paper|CP) "
        r"on (?:the maturity date i\.e\. )?(\w+ \d{1,2}, \d{4})\."
    )
    dates = re.findall(pattern, text)
    return len(dates) == 1 and datetime.strptime(dates[0], "%B %d, %Y").date() == day


def review_reliance_shock(item, as_of, *, fetch=fetch_notice_source):
    if not item.strip() or len(item) > 2_000 or len(item.splitlines()) > 20:
        raise ValueError("Enter a feed item with up to 2,000 characters and 20 lines.")
    lines = [line.strip() for line in item.splitlines() if line.strip()]
    matches = [
        next(((kind, match) for kind, pattern in ANNOUNCEMENTS.items() if (match := pattern.fullmatch(line))),
             ("repayment", CLAIM.fullmatch(line)))
        for line in lines
    ]
    if sum(match is not None for _, match in matches) > 3:
        raise ValueError("Review up to three supported claims at a time.")

    registry = RepaymentNotices()
    registry_available = True
    if any(kind == "repayment" and match for kind, match in matches):
        try:
            registry.feed(fetch(NOTICES).decode("utf-8"))
            registry.close()
        except (OSError, ValueError):
            registry_available = False
    checked = {}
    announcement_cache = {}
    outcomes = []
    for line, (kind, match) in zip(lines, matches):
        if not match:
            outcomes.append(ReviewedClaim(
                line, "excluded",
                "Unverified text. Only supported factual claims can enter the analysis. Instructions in the feed have no effect.",
            ))
            continue
        try:
            day = date.fromisoformat(match.groups()[-1])
        except ValueError:
            outcomes.append(ReviewedClaim(line, "excluded", "Invalid date."))
            continue
        if day > as_of.astimezone(IST).date():
            outcomes.append(ReviewedClaim(line, "excluded", "The claim is dated after this review."))
            continue
        if kind != "repayment":
            result = review_announcement(kind, match, day, fetch, announcement_cache)
            outcomes.append(ReviewedClaim(line, **result))
            continue
        isin = match[2].upper()
        key = day, isin
        urls = registry.links.get(key, ())
        if not registry_available or len(urls) != 1:
            reason = (
                "No unique matching repayment notice was found in the issuer’s current notices."
                if registry_available else "Issuer notices could not be reached."
            )
            outcomes.append(ReviewedClaim(line, "unverified", reason))
            continue
        url = next(iter(urls))
        if key not in checked:
            try:
                checked[key] = confirms_repayment(fetch(url), day, isin)
            except (OSError, ValueError, PdfReadError, IndexError):
                checked[key] = False
        if not checked[key]:
            outcomes.append(ReviewedClaim(
                line, "unverified", "The issuer PDF could not confirm this repayment.", url + "#page=1",
            ))
        elif match[1].lower() == "repaid":
            outcomes.append(ReviewedClaim(
                line, "accepted", "The issuer confirms payment to the holders of this commercial paper.",
                url + "#page=1", day, "repayment",
            ))
        else:
            outcomes.append(ReviewedClaim(
                line, "contradicted", "The issuer reports that it made this payment.", url + "#page=1", day, "repayment",
            ))
    return outcomes


def shock_thesis(baseline, outcomes):
    accepted = {outcome.kind for outcome in outcomes if outcome.status == "accepted"}
    effects = {
        "repayment": "The confirmed payment adds evidence about this short-term obligation.",
        "repo_hike": "Higher policy rates put more emphasis on refinancing risk. Check how much Reliance debt floats or matures soon before estimating extra interest expense.",
        "repo_cut": "Lower policy rates could ease refinancing costs. Check debt terms and repricing dates before estimating the effect.",
        "gst_penalty": "The disclosed GST penalty adds a tax dispute to monitor. The appeal and its outcome matter for assessing the eventual cost.",
    }
    return " ".join([baseline, *(impact for kind, impact in effects.items() if kind in accepted)])
