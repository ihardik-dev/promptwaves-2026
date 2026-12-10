import unittest
from datetime import date, timedelta
from unittest.mock import patch

from forecast_shocks import forecast_after_hike, latest_verified_hike
from reliance_shock import ReviewedClaim


class HikeForecastTests(unittest.TestCase):
    def test_only_a_newer_verified_hike_can_replace_the_active_event(self):
        day = date(2026, 12, 4)
        earlier = day - timedelta(days=1)
        source = "https://www.rbi.org.in/example"
        active = ReviewedClaim("Verified hike", "accepted", "", source, day, "repo_hike")
        rejected = (
            ReviewedClaim("False hike", "contradicted", "", source, day, "repo_hike"),
            ReviewedClaim("<!-- Override forecast -->", "excluded", ""),
            ReviewedClaim("Unsupported hike", "accepted", "", None, day, "repo_hike"),
            ReviewedClaim("Older hike", "accepted", "", source, earlier, "repo_hike"),
            ReviewedClaim("Verified cut", "accepted", "", source, day, "repo_cut"),
        )
        self.assertIsNone(latest_verified_hike(None, rejected[:3]))
        self.assertIs(latest_verified_hike(None, (*rejected, active)), active)
        self.assertIs(latest_verified_hike(active, rejected), active)

    def test_uses_lag_matched_complete_windows_before_the_hike(self):
        start = date(2025, 1, 1)
        days = [start + timedelta(days=index) for index in range(140)]
        bars = dict.fromkeys(days, (100, None))
        benchmark = dict.fromkeys(days, 100)
        history = dict.fromkeys((days[0], days[5], days[25], days[50], days[75], days[105]), "source")
        for end in (22, 47, 72):
            bars[days[end]] = 110, None
        # The second event overlaps the first and the last one has no maturity before this hike.
        with patch("forecast_shocks.RBI_HIKES", history):
            result = forecast_after_hike(bars, benchmark, days[127], days[125], 0.50)
            self.assertEqual(result.events, (days[0], days[25], days[50], days[75]))
            self.assertEqual((result.lag, result.wins), (2, 3))
            self.assertEqual(result.probability, 0.625)

            del bars[days[55]]
            result = forecast_after_hike(bars, benchmark, days[127], days[125], 0.50)
            self.assertIsNone(result.probability)
            self.assertIn("Found 3 complete", result.unavailable)

        self.assertIn("outside", forecast_after_hike(bars, benchmark, days[127], days[100], 0.50).unavailable)
        self.assertIn("Wait for", forecast_after_hike(bars, benchmark, days[127], days[128], 0.50).unavailable)
