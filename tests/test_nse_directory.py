import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from nse_directory import load_equity_directory, parse_equity_list, search_equities


LISTING_CSV = b"""\
SYMBOL,NAME OF COMPANY, SERIES
HDFCAMC,HDFC Asset Management Company Limited,EQ
HDFCBANK,HDFC Bank Limited,EQ
HDFCLIFE,HDFC Life Insurance Company Limited,EQ
INFY,Infosys Limited,EQ
M&M,Mahindra & Mahindra Limited,EQ
"""


class NSEDirectoryTests(unittest.TestCase):
    def test_search_ranks_exact_symbols_and_keeps_similar_companies_distinct(self):
        listings = parse_equity_list(LISTING_CSV)
        self.assertEqual([row.symbol for row in search_equities(listings, "HDFC")],
                         ["HDFCAMC", "HDFCBANK", "HDFCLIFE"])
        self.assertEqual(search_equities(listings, "infy.ns")[0].symbol, "INFY")
        self.assertEqual(search_equities(listings, "Mahindra Mahindra")[0].symbol, "M&M")
        self.assertFalse(search_equities(listings, "unknown"))

    def test_fresh_cache_avoids_second_request(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "equities.csv"
            first = load_equity_directory(path=path, fetch=lambda: LISTING_CSV)
            second = load_equity_directory(path=path, fetch=lambda: self.fail("Unexpected NSE request"))
            self.assertEqual(first.listings, second.listings)
            self.assertFalse(second.stale)

    def test_invalid_refresh_falls_back_to_stale_cache(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "equities.csv"
            path.write_bytes(LISTING_CSV)
            now = datetime.now(UTC)
            old = (now - timedelta(days=2)).timestamp()
            os.utime(path, (old, old))
            directory = load_equity_directory(path=path, fetch=lambda: b"<html>Unavailable</html>", now=now)
            self.assertTrue(directory.stale)
            self.assertEqual(search_equities(directory.listings, "Infosys")[0].symbol, "INFY")
            self.assertEqual(path.read_bytes(), LISTING_CSV)
