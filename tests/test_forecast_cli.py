import unittest
from datetime import date, datetime, timedelta
from statistics import mean
from types import SimpleNamespace
from unittest.mock import patch

from forecast_cli import HOLDOUT, HORIZON, MIN_TRAIN, build_forecast, forecast_symbols
from market_sources import IST
from nse_directory import Listing


class ForecastSymbolTests(unittest.TestCase):
    def test_exact_directory_symbol_can_use_existing_price_provider(self):
        directory = SimpleNamespace(listings=(Listing("M&M", "Mahindra & Mahindra"),))
        with patch("forecast_cli.load_equity_directory", return_value=directory):
            self.assertEqual(forecast_symbols("m&m.ns"), {"M&M": "M&M.NS"})
            with self.assertRaisesRegex(ValueError, "not a ticker"):
                forecast_symbols("m")


class ForecastTests(unittest.TestCase):
    session = date(2026, 12, 9)
    as_of = datetime(2026, 12, 9, 18, tzinfo=IST)

    def history(self, training=MIN_TRAIN):
        intervals = (training + HOLDOUT) * HORIZON
        first = self.session - timedelta(days=intervals)
        equity, benchmark = {}, {}
        for offset in range(intervals + 1):
            day = first + timedelta(days=offset)
            completed = offset // HORIZON
            equity[day] = 100 + min(completed, training) - max(0, completed - training)
            benchmark[day] = 100
        return equity, benchmark

    def test_walk_forward_uses_only_mature_outcomes(self):
        equity, benchmark = self.history()
        report = build_forecast(equity, benchmark, self.as_of)
        self.assertEqual(report["historical_wins"], MIN_TRAIN)
        self.assertEqual(report["historical_windows"], MIN_TRAIN + HOLDOUT)
        self.assertEqual(report["probability"], (MIN_TRAIN + 1) / (MIN_TRAIN + HOLDOUT + 2))
        expected_errors = [(25 / (26 + prior_losses)) ** 2 for prior_losses in range(HOLDOUT)]
        self.assertAlmostEqual(report["holdout"]["brier_score"], mean(expected_errors))

    def test_future_bar_is_ignored_and_missing_interior_bar_invalidates_a_window(self):
        equity, benchmark = self.history(MIN_TRAIN + 1)
        equity[self.session + timedelta(days=1)] = 1000
        initial = build_forecast(equity, benchmark, self.as_of)
        self.assertEqual(initial["session"], self.session.isoformat())
        self.assertEqual(initial["holdout"]["last_maturity"], self.session.isoformat())
        del equity[min(benchmark) + timedelta(days=1)]
        report = build_forecast(equity, benchmark, self.as_of)
        self.assertEqual(report["skipped_windows"], 1)
        self.assertEqual(report["historical_windows"], initial["historical_windows"] - 1)

    def test_stale_or_insufficient_history_abstains(self):
        equity, benchmark = self.history(MIN_TRAIN - 1)
        with self.assertRaisesRegex(ValueError, "complete historical windows"):
            build_forecast(equity, benchmark, self.as_of)
        del benchmark[self.session]
        with self.assertRaisesRegex(ValueError, "missing or stale"):
            build_forecast(equity, benchmark, self.as_of)
