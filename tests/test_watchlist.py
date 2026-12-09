import json
import unittest
from datetime import datetime
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from company_sources import COMPANIES
from forecast_cli import HORIZON, METHOD
from judging_cli import freeze_reports, score
from market_sources import BENCHMARK, IST
from research_feed import fetch_regulatory_feed


class WatchlistTests(unittest.TestCase):
    def test_transcript_uses_publication_date_instead_of_call_date(self):
        transcript = COMPANIES["HDFCBANK"].evidence[-1]
        self.assertFalse(transcript.visible(datetime(2026, 10, 18, 18, tzinfo=IST)))
        self.assertTrue(transcript.visible(datetime(2026, 10, 24, 9, tzinfo=IST)))

    def test_regulatory_feed_excludes_future_and_nonofficial_links(self):
        rss = b"""<rss><channel>
        <item><title>Confirmed release</title><link>https://www.sebi.gov.in/item.html</link><pubDate>09 Dec, 2026 +0530</pubDate></item>
        <item><title>Pending</title><link>https://www.sebi.gov.in/next.html</link><pubDate>10 Dec, 2026 +0530</pubDate></item>
        <item><title>Lookalike</title><link>https://www.sebi.gov.in.example.com/post.html</link><pubDate>09 Dec, 2026 +0530</pubDate></item>
        </channel></rss>"""
        result = fetch_regulatory_feed(datetime(2026, 12, 10, 8, tzinfo=IST), fetch=lambda *a, **k: BytesIO(rss))
        self.assertEqual([item[1] for item in result], ["Confirmed release"])

    def test_judging_lock_requires_same_session_and_cannot_be_overwritten(self):
        now = datetime(2026, 12, 10, 8, tzinfo=IST)
        with TemporaryDirectory() as directory:
            local = Path(directory) / "TCS.json"
            report = {
                "ticker": "TCS", "probability": 0.6, "session": "2026-12-08",
                "method": METHOD, "as_of_ist": now.isoformat(), "horizon_sessions": HORIZON,
            }
            local.write_text(json.dumps(report), encoding="utf-8")
            args = {"read_path": lambda _: local, "storage": Path(directory) / "locks"}
            with self.assertRaises(ValueError):
                freeze_reports(("TCS",), now, **args)
            report["session"] = "2026-12-09"
            local.write_text(json.dumps(report), encoding="utf-8")
            path = freeze_reports(("TCS",), now, **args)
            with self.assertRaises(FileExistsError):
                freeze_reports(("TCS",), now, **args)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["predictions"]["TCS"]["probability"], 0.6)

    def test_reveal_requires_matching_outcomes_and_a_closed_maturity(self):
        locked = {"session": "2026-12-09", "benchmark": BENCHMARK.symbol, "horizon_sessions": HORIZON,
                  "predictions": {"TCS": {"probability": 0.6}}}
        revealed = {"session": "2026-12-09", "benchmark": BENCHMARK.symbol, "horizon_sessions": HORIZON,
                    "maturity_session": "2027-01-08", "outcomes": {"TCS": True}}
        with self.assertRaisesRegex(ValueError, "pending"):
            score(locked, revealed, datetime(2027, 1, 8, 12, tzinfo=IST))
        self.assertAlmostEqual(score(locked, revealed, datetime(2027, 1, 8, 18, tzinfo=IST))["mean_brier"], 0.16)
        with self.assertRaisesRegex(ValueError, "benchmark"):
            score(locked, {**revealed, "benchmark": "OTHER"}, datetime(2027, 1, 8, 18, tzinfo=IST))
