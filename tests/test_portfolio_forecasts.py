import unittest
from datetime import datetime, timedelta
from unittest.mock import Mock, patch

from forecast_cli import forecast_bars, report_for_company
from market_sources import BENCHMARK, IST
from portfolio_forecasts import PORTFOLIO_UNIVERSE, build_forecast_portfolio


AS_OF = datetime(2026, 12, 10, 13, tzinfo=IST)
SESSION = AS_OF.date() - timedelta(days=1)
DAYS = tuple(SESSION - timedelta(days=offset) for offset in range(900, -1, -1))
INDEX = {day: (1000 + index, None) for index, day in enumerate(DAYS)}
STOCK = {day: (1000 + 2 * index + 10 * (index % 2), None) for index, day in enumerate(DAYS)}


class PortfolioForecastTests(unittest.TestCase):
    def test_all_25_use_the_same_close_and_existing_forecast_method(self):
        future = AS_OF.date()
        load = Mock(side_effect=lambda symbol, _: {**(INDEX if symbol == BENCHMARK.symbol else STOCK), future: (100, None)})
        result = build_forecast_portfolio(AS_OF, load_bars=load)
        expected_estimate = report_for_company("TCS", STOCK, {day: bar[0] for day, bar in INDEX.items()}, AS_OF, SESSION)
        self.assertEqual(result.session, SESSION)
        self.assertEqual(len(PORTFOLIO_UNIVERSE), 25)
        self.assertEqual(len(result.portfolio.positions), 25)
        self.assertEqual(load.call_count, 26)
        self.assertEqual({args[0] for args, _ in load.call_args_list},
                         {BENCHMARK.symbol, *(f"{ticker}.NS" for ticker in PORTFOLIO_UNIVERSE)})
        self.assertTrue(all(args[1] == SESSION for args, _ in load.call_args_list))
        for position in result.portfolio.positions:
            self.assertEqual(position.candidate.probability, expected_estimate["probability"])
            self.assertEqual(len(position.candidate.daily_returns), 90)
            self.assertEqual(max(position.candidate.daily_returns), SESSION)

    def test_stale_equity_and_missing_daily_returns_are_excluded(self):
        gap = DAYS[-4]

        def load(symbol, _):
            if symbol == BENCHMARK.symbol:
                return INDEX
            missing = {"TCS.NS": SESSION, "RELIANCE.NS": gap}.get(symbol)
            return {day: bar for day, bar in STOCK.items() if day != missing}

        result = build_forecast_portfolio(AS_OF, load_bars=load)
        positions = {position.candidate.ticker: position for position in result.portfolio.positions}
        self.assertEqual(result.session, SESSION)
        self.assertIsNone(positions["TCS"].candidate.probability)
        self.assertEqual(positions["TCS"].value, 0)
        self.assertIn("09 Dec 2026", positions["TCS"].reason)
        reliance = positions["RELIANCE"]
        self.assertIsNotNone(reliance.candidate.probability)
        self.assertNotIn(gap, reliance.candidate.daily_returns)
        self.assertNotIn(DAYS[-3], reliance.candidate.daily_returns)
        self.assertEqual(reliance.value, 0)
        self.assertIn("Incomplete", reliance.reason)
        self.assertGreater(positions["HDFCBANK"].value, 0)

    def test_missing_benchmark_stops_before_any_company_lookup(self):
        load = Mock(return_value={day: (1000, None) for day in DAYS[:-1]})
        with self.assertRaisesRegex(ValueError, "no NIFTY 50 close"):
            build_forecast_portfolio(AS_OF, load_bars=load)
        load.assert_called_once_with(BENCHMARK.symbol, SESSION)

    def test_custom_universe_fetches_only_selected_tickers_with_assigned_sectors(self):
        load = Mock(side_effect=lambda symbol, _: INDEX if symbol == BENCHMARK.symbol else STOCK)
        universe = {"ETERNAL": "Consumer discretionary", "TCS": "IT services"}
        result = build_forecast_portfolio(AS_OF, load_bars=load, universe=universe)
        self.assertEqual({p.candidate.ticker: p.candidate.sector for p in result.portfolio.positions}, universe)
        self.assertEqual({args for args, _ in load.call_args_list},
                         {(BENCHMARK.symbol, SESSION), ("ETERNAL.NS", SESSION), ("TCS.NS", SESSION)})
        self.assertEqual(len(PORTFOLIO_UNIVERSE), 25)

    def test_shared_history_cache_retries_missing_close_and_separates_sessions(self):
        forecast_bars.cache_clear()
        self.addCleanup(forecast_bars.cache_clear)
        next_close = AS_OF.date()
        bars = {**STOCK, next_close: (3000, None)}
        with patch("market_cli.fetch_daily_bars", side_effect=[{}, STOCK, bars]) as source:
            with self.assertRaisesRegex(ValueError, "no close"):
                forecast_bars("TCS.NS", SESSION)
            self.assertEqual(forecast_bars("TCS.NS", SESSION), STOCK)
            self.assertEqual(forecast_bars("TCS.NS", SESSION), STOCK)
            self.assertEqual(forecast_bars("TCS.NS", next_close), bars)
            self.assertEqual(source.call_count, 3)
