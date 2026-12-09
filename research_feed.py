"""Read dated regulatory headlines without promoting headlines to evidence."""

from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
from urllib.request import urlopen
from xml.etree import ElementTree

from market_sources import IST


FEED_URL = "https://www.sebi.gov.in/sebirss.xml"
SEBI_ORIGIN = "https://www.sebi.gov.in"


def fetch_regulatory_feed(as_of, *, fetch=urlopen):
    with fetch(FEED_URL, timeout=6) as response:
        data = response.read(800_001)
    if len(data) > 800_000 or b"<!doctype" in data.lower():
        raise ValueError("Unexpected RSS document.")
    root = ElementTree.fromstring(data)
    if root.tag != "rss":
        raise ValueError("Expected a regulator RSS feed.")
    entries = []
    seen = set()
    for item in root.findall("./channel/item"):
        stamp = item.findtext("pubDate", "").strip()
        try:
            published = parsedate_to_datetime(stamp)
            if published.tzinfo is None:
                continue
            allowed = published <= as_of
        except ValueError:
            try:
                published = datetime.strptime(stamp, "%d %b, %Y %z")
            except ValueError:
                continue
            allowed = published.date() < as_of.astimezone(IST).date()
        link = item.findtext("link", "").strip().replace(f"{SEBI_ORIGIN}/{SEBI_ORIGIN}/", f"{SEBI_ORIGIN}/", 1)
        url = urlsplit(link)
        title = item.findtext("title", "").strip()
        if allowed and title and url.scheme == "https" and url.netloc == "www.sebi.gov.in" and link not in seen:
            entries.append((published.date(), title, link))
            seen.add(link)
    return sorted(entries, key=lambda item: item[0], reverse=True)[:8]
