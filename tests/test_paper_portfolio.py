import json
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from forecast_cli import HORIZON, METHOD
from market_sources import IST
from paper_portfolio import Candidate, allocate, read_candidates, sample_candidates, stress


class PaperPortfolioTests(unittest.TestCase):
    def test_stale_and_missing_reports_stay_in_cash(self):
        now = datetime(2026, 12, 9, 19, tzinfo=IST)
        with TemporaryDirectory() as directory:
            def path(ticker):
                return Path(directory) / f"{ticker}.json"

            stale = {"session": "2026-12-08", "as_of_ist": "2026-12-08T19:00:00+05:30",
                     "ticker": "TCS", "method": METHOD, "horizon_sessions": HORIZON,
                     "close": 3000, "probability": 0.8}
            path("TCS").write_text(json.dumps(stale), encoding="utf-8")
            portfolio = allocate(read_candidates(now, read_path=path))
            self.assertEqual(portfolio.cash, portfolio.capital)
            self.assertTrue(any("Stale close" in p.reason for p in portfolio.positions))
            self.assertTrue(any("Forecast unavailable" in p.reason for p in portfolio.positions))
            current = {**stale, "session": "2026-12-09", "as_of_ist": now.isoformat()}
            path("TCS").write_text(json.dumps(current), encoding="utf-8")
            portfolio = allocate(read_candidates(now, read_path=path))
            self.assertEqual(portfolio.capital - portfolio.cash, Decimal(10000))

    def test_caps_apply_in_priority_order_and_residual_stays_in_cash(self):
        candidates = (
            Candidate("C", "Banking", 0.60), Candidate("A", "Banking", 0.72),
            Candidate("B", "Banking", 0.65), Candidate("D", "Banking", 0.57),
            Candidate("E", "IT", 0.50),
        )
        portfolio = allocate(candidates)
        self.assertEqual({p.candidate.ticker: p.value for p in portfolio.positions},
                         {"A": 10000, "B": 10000, "C": 5000, "D": 0, "E": 0})
        self.assertEqual(portfolio.cash, Decimal(75000))

    def test_sample_selloff_triggers_cash_target(self):
        candidates = sample_candidates()
        portfolio = allocate(candidates)
        result = stress(portfolio, 30)
        self.assertEqual(portfolio.cash, Decimal(70000))
        self.assertEqual(result.ending_equity, Decimal(91000))
        self.assertEqual(result.drawdown, Decimal("0.09"))
        self.assertEqual([loss for _, loss in result.changes], [Decimal(-3000)] * 3)
        self.assertTrue(result.paused)
        self.assertEqual(allocate(candidates, capital=result.ending_equity, paused=result.paused).cash,
                         result.ending_equity)

    def test_sector_shock_hits_only_its_holdings_and_threshold_is_inclusive(self):
        portfolio = allocate(sample_candidates())
        normal = stress(portfolio, 30, sector="Banking")
        self.assertEqual(normal.ending_equity, Decimal(97000))
        self.assertFalse(normal.paused)
        boundary = stress(portfolio, 80, sector="Banking")
        self.assertEqual(boundary.drawdown, Decimal("0.08"))
        self.assertTrue(boundary.paused)
