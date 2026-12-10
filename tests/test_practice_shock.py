import unittest

from debate_cli import replay_practice_debate
from desk import PRACTICE_COMPANIES, analyze
from practice_shock import correction_document, review_feed


class PracticeShockTests(unittest.TestCase):
    def test_pasting_even_the_exact_correction_does_not_authenticate_it(self):
        scenario = review_feed(correction_document()["text"])
        self.assertEqual(scenario["review"]["status"], "unverified")
        self.assertEqual(scenario["updated"]["facts"], scenario["baseline"]["facts"])

    def test_registered_correction_replaces_the_cited_fact_without_inventing_a_forecast(self):
        scenario = review_feed("", use_correction=True)
        self.assertEqual(scenario["review"]["status"], "accepted")
        original, updated = scenario["baseline"], scenario["updated"]
        previous = next(f for f in original["facts"] if f["metric"] == "Net profit")
        corrected = next(f for f in updated["facts"] if f["metric"] == "Net profit")
        self.assertEqual(previous["quote"], "Net profit fell 3% year over year.")
        self.assertEqual(corrected["quote"], "Net profit fell 7% year over year.")
        self.assertEqual(corrected["source"], scenario["review"]["source_id"])
        self.assertNotEqual(previous["source"], corrected["source"])
        self.assertEqual(updated["forecast"], original["forecast"])

    def test_recorded_debate_replays_with_verified_baseline_evidence(self):
        debate = replay_practice_debate()
        self.assertEqual(debate["judge"]["strongest_objection"]["id"], "downside-reply")
        self.assertIn("Net profit fell 3%", debate["judge"]["thesis"])
        self.assertTrue(all(id_.startswith("a17-results:") for id_ in debate["evidence"]))

    def test_only_a17_is_registered_for_the_offline_baseline(self):
        self.assertEqual(set(PRACTICE_COMPANIES), {"A17"})
        with self.assertRaisesRegex(ValueError, "Unknown practice company"):
            analyze("OTHER")
        with self.assertRaisesRegex(ValueError, "Unknown practice company"):
            review_feed("", company="OTHER", use_correction=True)
