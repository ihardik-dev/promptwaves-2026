import unittest
from datetime import date, timedelta
from decimal import Decimal

from forecast_shocks import forecast_after_move
from nifty_moves import NiftyMove, nifty_moves


class NiftyMoveTests(unittest.TestCase):
    def test_cutoff_threshold_and_direction_come_from_closes(self):
        days = [date(2026, 12, day) for day in (7, 8, 9, 10, 11)]
        benchmark = dict(zip(days, (100.0, 98.5, 98.6, 101.0, 1.0)))
        down, quiet, up = nifty_moves(benchmark, days[3])
        self.assertEqual(down.change, Decimal("-0.015"))
        self.assertEqual(down.review().kind, "nifty_drop")
        self.assertEqual(quiet.review().status, "excluded")
        self.assertEqual(up.review().kind, "nifty_rise")
        self.assertEqual(up.previous_day, days[2])

    def test_known_missing_close_cannot_be_treated_as_a_daily_move(self):
        monday, wednesday = date(2026, 12, 7), date(2026, 12, 9)
        self.assertEqual(nifty_moves({monday: 100, wednesday: 95}, wednesday), ())

    def test_forecast_matches_historical_moves_by_direction(self):
        days = [date(2025, 1, 1) + timedelta(days=index) for index in range(261)]
        benchmark = dict.fromkeys(days, 100.0)
        bars = dict.fromkeys(days, (100.0, None))
        up_days = (10, 70, 130, 190)
        down_days = (40, 100, 160, 220)
        for indices, sign in ((up_days, 1), (down_days, -1)):
            for index in indices:
                benchmark[days[index]] = 100 + sign * 2
                benchmark[days[index + 1]] = 100 + sign
        for magnitude, indices, estimate in (("0.02", up_days, 0.75), ("-0.02", down_days, 0.25)):
            move = NiftyMove(days[-2], days[-1], Decimal(magnitude))
            result = forecast_after_move(bars, benchmark, days[-1], move, 0.50)
            self.assertEqual(result.events, tuple(days[index] for index in indices))
            self.assertEqual(result.probability, estimate)
