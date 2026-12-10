import unittest
from datetime import date, timedelta
from decimal import Decimal
from math import sqrt
from statistics import stdev

from portfolio_risk import PAPER_CAPITAL, RiskCandidate, build_risk_snapshot


DAYS = tuple(date(2026, 7, 1) + timedelta(days=index) for index in range(60))
BENCHMARK = {day: 0.001 if index % 2 == 0 else -0.001 for index, day in enumerate(DAYS)}


def candidate(ticker, sector, probability=0.60, beta=1):
    return RiskCandidate(ticker, sector, probability, daily_returns={day: beta * move for day, move in BENCHMARK.items()})


def weights(snapshot):
    return {position.candidate.ticker: position.value / snapshot.portfolio.capital
            for position in snapshot.portfolio.positions}


class PortfolioRiskTests(unittest.TestCase):
    def test_caps_redistribute_to_other_sectors_and_leave_ten_percent_cash(self):
        candidates = [candidate("A", "Banking", 0.99), candidate("B", "BANKING "),
                      candidate("C", "banking"), candidate("D", "Banking")]
        candidates += [candidate(f"X{index}", f"Sector {index}") for index in range(5)]
        result = build_risk_snapshot(candidates, BENCHMARK)
        values = weights(result)
        self.assertEqual(result.portfolio.capital, PAPER_CAPITAL)
        self.assertEqual(result.session, DAYS[-1])
        self.assertEqual(values["A"], Decimal("0.15"))
        self.assertEqual(sum(values[key] for key in "ABCD"), Decimal("0.30"))
        self.assertEqual(values["X0"], Decimal("0.12"))
        self.assertEqual(result.portfolio.cash, Decimal("100000"))
        self.assertEqual(sum(values.values()) + result.portfolio.cash / PAPER_CAPITAL, 1)
        self.assertEqual(result.scenarios[1].loss_fraction, 0.045)
        self.assertEqual(result, build_risk_snapshot(list(reversed(candidates)), BENCHMARK))

    def test_scores_increase_with_probability_and_decrease_with_volatility(self):
        candidates = [candidate("A", "Energy"), candidate("B", "IT", beta=2), candidate("C", "Banking", 0.55)]
        candidates += [candidate(f"X{index}", f"Sector {index}") for index in range(7)]
        values = weights(build_risk_snapshot(candidates, BENCHMARK))
        for ticker, expected in (("A", Decimal("0.10")), ("B", Decimal("0.05")), ("C", Decimal("0.05"))):
            with self.subTest(ticker=ticker):
                self.assertAlmostEqual(values[ticker] * PAPER_CAPITAL, expected * PAPER_CAPITAL, delta=Decimal("0.01"))

    def test_sector_saturation_and_invalid_candidates_leave_extra_cash(self):
        candidates = [candidate(ticker, "Banking") for ticker in "ABC"]
        candidates += [
            candidate("Threshold", "IT", 0.52),
            candidate("Bad probability", "IT", float("nan")),
            candidate("Zero volatility", "IT", beta=0),
            RiskCandidate("Incomplete", "IT", 0.60, daily_returns=dict(list(BENCHMARK.items())[:-1])),
            RiskCandidate("Stale", "IT", 0.60, "Stale forecast"),
            candidate("Missing sector", " "),
        ]
        result = build_risk_snapshot(candidates, BENCHMARK)
        self.assertEqual(result.portfolio.cash, Decimal("700000"))
        excluded = {p.candidate.ticker: p.reason for p in result.portfolio.positions if not p.value}
        self.assertEqual(set(excluded), {item.ticker for item in candidates[3:]})
        self.assertIn("52%", excluded["Threshold"])
        self.assertIn("Incomplete", excluded["Incomplete"])
        self.assertEqual(excluded["Stale"], "Stale forecast")

    def test_missing_benchmark_returns_an_explained_all_cash_portfolio(self):
        result = build_risk_snapshot([candidate("A", "Banking")], {})
        self.assertIsNone(result.session)
        self.assertEqual(result.portfolio.cash, PAPER_CAPITAL)
        self.assertIn("Benchmark", result.portfolio.positions[0].reason)
        self.assertEqual([scenario.loss_fraction for scenario in result.scenarios], [0] * 3)

    def test_drawdown_is_measured_from_the_peak_and_scales_into_cash(self):
        moves = (0.30, -0.20, *([0.0] * 58))
        candidates = [RiskCandidate(f"A{index}", f"Sector {index}", 0.60, daily_returns=dict(zip(DAYS, moves)))
                      for index in range(6)]
        result = build_risk_snapshot(candidates, BENCHMARK)
        invested = 1 - float(result.portfolio.cash / PAPER_CAPITAL)
        self.assertAlmostEqual(result.historical_drawdown_before, 1 - 1.036 / 1.27)
        self.assertLess(result.equity_scale, 1)
        self.assertAlmostEqual(invested, 0.08 / (0.26 - 0.08 * 0.30), places=6)
        self.assertAlmostEqual(result.historical_drawdown, 1 - (1 + 0.04 * invested) / (1 + 0.30 * invested))
        self.assertLessEqual(result.historical_drawdown, 0.08)
        self.assertTrue(all("drawdown" in position.reason for position in result.portfolio.positions))
        self.assertTrue(result.scenarios[2].exceeds_drawdown_budget)

    def test_market_sector_and_volatility_scenarios_use_final_portfolio(self):
        candidates = [candidate(ticker, "Banking", beta=10) for ticker in "AB"]
        result = build_risk_snapshot(candidates, BENCHMARK)
        market, sector, spike = result.scenarios
        self.assertEqual(result.equity_scale, 1)
        self.assertAlmostEqual(market.loss_fraction, 0.30)
        self.assertTrue(market.exceeds_drawdown_budget)
        self.assertEqual(sector.name, "Banking −15%")
        self.assertEqual(sector.loss_fraction, 0.045)
        self.assertFalse(sector.exceeds_drawdown_budget)
        expected_var = 2 * 0.30 * 10 * stdev(BENCHMARK.values()) * sqrt(20) * 1.6448536269514722
        self.assertAlmostEqual(spike.loss_fraction, expected_var)
        self.assertFalse(spike.exceeds_drawdown_budget)

        hedged = build_risk_snapshot([candidate("A", "Banking"), candidate("B", "IT", beta=-1)], BENCHMARK)
        self.assertAlmostEqual(hedged.scenarios[0].loss_fraction, 0)
        self.assertAlmostEqual(hedged.scenarios[2].loss_fraction, 0)

    def test_rejects_duplicate_tickers_and_invalid_capital(self):
        inputs = [candidate("A", "Banking"), candidate("A", "IT")]
        with self.assertRaisesRegex(ValueError, "distinct"):
            build_risk_snapshot(inputs, BENCHMARK)
        for capital in (Decimal(0), Decimal("1.001"), Decimal("NaN")):
            with self.subTest(capital=capital), self.assertRaisesRegex(ValueError, "capital"):
                build_risk_snapshot([], BENCHMARK, capital=capital)
