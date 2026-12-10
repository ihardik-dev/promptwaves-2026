"""Search a cached copy of NSE's main-board equity list."""

import csv
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from io import StringIO
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen


NSE_EQUITY_PAGE = "https://www.nseindia.in/static/market-data/securities-available-for-trading"
EQUITY_CSV = "https://archives.nseindia.com/content/equities/EQUITY_L.csv"
CACHE_PATH = Path(__file__).with_name(".promptwaves") / "nse_equity.csv"
MAX_BYTES = 1_000_000
CACHE_AGE = timedelta(days=1)
RESULT_LIMIT = 12


@dataclass(frozen=True)
class Listing:
    symbol: str
    name: str
    face_value: Decimal | None = None

    @property
    def label(self):
        return f"{self.name} · {self.symbol}"


@dataclass(frozen=True)
class EquityDirectory:
    listings: tuple[Listing, ...]
    downloaded_at: datetime
    stale: bool = False


def parse_equity_list(content):
    reader = csv.DictReader(StringIO(content.decode("utf-8-sig")))
    columns = {name.strip().upper(): name for name in reader.fieldnames or ()}
    if not {"SYMBOL", "NAME OF COMPANY"} <= columns.keys():
        raise ValueError("The NSE response did not contain an equity directory.")

    listings = {}
    face_value_column = columns.get("FACE VALUE", "")
    for row in reader:
        symbol = (row[columns["SYMBOL"]] or "").strip().upper()
        name = " ".join((row[columns["NAME OF COMPANY"]] or "").split())
        if name and re.fullmatch(r"[A-Z0-9&-]{1,24}", symbol):
            try:
                value = Decimal(row.get(face_value_column) or "")
                face_value = value if value.is_finite() and value > 0 else None
            except InvalidOperation:
                face_value = None
            listings.setdefault(symbol, Listing(symbol, name, face_value))
    if not listings:
        raise ValueError("The NSE equity directory contained no companies.")
    return tuple(listings.values())


def fetch_equity_list():
    request = Request(EQUITY_CSV, headers={"Accept": "text/csv"})
    with urlopen(request, timeout=6) as response:
        content = response.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise ValueError("The NSE equity directory exceeded the download limit.")
    return content


def load_equity_directory(*, path=CACHE_PATH, fetch=fetch_equity_list, now=None):
    now = now or datetime.now(UTC)
    cached = None
    try:
        content = path.read_bytes()
        downloaded = datetime.fromtimestamp(path.stat().st_mtime, UTC)
        listings = parse_equity_list(content)
        cached = EquityDirectory(listings, downloaded, stale=not timedelta() <= now - downloaded < CACHE_AGE)
    except (OSError, ValueError, csv.Error):
        pass
    if cached is not None and not cached.stale:
        return cached

    try:
        content = fetch()
        directory = EquityDirectory(parse_equity_list(content), now)
    except (OSError, ValueError):
        if cached is not None:
            return cached
        raise
    except csv.Error as error:
        if cached is not None:
            return cached
        raise ValueError("The NSE equity directory could not be parsed.") from error

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=path.parent) as folder:
            temporary = Path(folder) / path.name
            temporary.write_bytes(content)
            temporary.replace(path)
    except OSError:
        # The fetched directory is still usable if the host cannot save the cache.
        pass
    return directory


def search_equities(listings, query):
    raw = query.strip().upper().removesuffix(".NS")
    words = re.findall(r"[^\W_]+", raw.casefold())
    if not words:
        return ()
    term = " ".join(words)
    matches = []
    for listing in listings:
        name = " ".join(re.findall(r"[^\W_]+", listing.name.casefold()))
        if listing.symbol == raw:
            rank = 0
        elif name == term:
            rank = 1
        elif listing.symbol.startswith(raw) or name.startswith(term):
            rank = 2
        elif any(len(word) > 1 for word in words) and all(word in name for word in words):
            rank = 3
        else:
            continue
        matches.append((rank, listing))
    matches.sort(key=lambda item: (item[0], item[1].name.casefold(), item[1].symbol))
    return tuple(listing for _, listing in matches[:RESULT_LIMIT])
