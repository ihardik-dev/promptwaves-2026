import unittest
from datetime import date, datetime

from market_cli import BENCHMARK, EQUITY, IST, filing_report, latest_expected_session, market_report, public_check


class MarketSnapshotTests(unittest.TestCase):
    def snapshot(self, equity, benchmark, as_of=None):
        prices = {EQUITY.symbol: equity, BENCHMARK.symbol: benchmark}
        as_of = as_of or datetime(2026, 12, 9, 18, tzinfo=IST)
        return market_report(as_of, 1, history=lambda symbol, _: prices[symbol])

    def test_holiday_then_weekend_keeps_last_trading_session(self):
        as_of = datetime(2026, 12, 27, 12, tzinfo=IST)
        session = date(2026, 12, 24)
        self.assertEqual(latest_expected_session(as_of), session)
        self.assertTrue(self.snapshot({session: 110}, {session: 26000}, as_of)["comparison_ready"])

    def test_same_day_bar_is_excluded_during_closing_auction(self):
        prior, today = date(2026, 12, 8), date(2026, 12, 9)
        result = self.snapshot(
            {prior: 100, today: 111}, {prior: 26000, today: 26100},
            datetime(2026, 12, 9, 15, 35, tzinfo=IST),
        )
        self.assertEqual(result["paired_session"], "2026-12-08")
        self.assertTrue(result["comparison_ready"])

    def test_provider_lag_selects_older_shared_date_and_labels_it_stale(self):
        prior, today = date(2026, 12, 8), date(2026, 12, 9)
        result = self.snapshot({prior: 100, today: 101}, {prior: 26000})
        self.assertFalse(result["comparison_ready"])
        self.assertEqual(result["paired_session"], "2026-12-08")
        equity, benchmark = result["observations"]
        self.assertEqual(equity["close"], 100)
        self.assertEqual(equity["latest_available_session"], "2026-12-09")
        self.assertEqual(benchmark["freshness"], "stale")

    def test_different_sessions_are_never_paired(self):
        result = self.snapshot({date(2026, 12, 9): 100}, {date(2026, 12, 8): 26000})
        self.assertIsNone(result["paired_session"])
        self.assertFalse(result["comparison_ready"])

    def test_benchmark_timeout_preserves_equity_and_identifies_unavailability(self):
        def history(symbol, _):
            if symbol == BENCHMARK.symbol:
                raise TimeoutError
            return {date(2026, 12, 9): 100}

        result = market_report(datetime(2026, 12, 9, 18, tzinfo=IST), 1, history)
        self.assertFalse(result["comparison_ready"])
        self.assertEqual(result["observations"][0]["close"], 100)
        self.assertEqual(result["observations"][1]["freshness"], "unavailable")

    def test_unparseable_filing_has_no_fabricated_passage(self):
        result = filing_report(datetime(2026, 12, 9, 18, tzinfo=IST), 1, lambda _: b"broken")
        self.assertEqual(result["freshness"], "unavailable")
        self.assertNotIn("passage", result)

    def test_public_check_keeps_dates_without_prices_or_filing_text(self):
        session = date(2026, 12, 9)
        timestamp = "2026-12-09T18:00:00+05:30"
        filing = {"published_date": "2026-10-30", "passage": "Private filing text"}
        market = self.snapshot({session: 100}, {session: 26000})
        self.assertEqual(
            public_check({"as_of_ist": timestamp, "market": market, "filing": filing}),
            {
                "checked_at_ist": timestamp,
                "paired_session": "2026-12-09",
                "sessions": {EQUITY.symbol: "2026-12-09", BENCHMARK.symbol: "2026-12-09"},
                "verified_filing_date": "2026-10-30",
            },
        )
