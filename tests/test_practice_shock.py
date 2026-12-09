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

    def test_each_company_uses_only_its_own_filing_and_correction(self):
        self.assertEqual(set(PRACTICE_COMPANIES), {"A17", "B04", "C12", "D28", "E43"})
        for company in PRACTICE_COMPANIES:
            with self.subTest(company=company):
                baseline = analyze(company)
                scenario = review_feed("", company=company, use_correction=True)
                self.assertEqual(scenario["baseline"], baseline)
                self.assertEqual({doc["company"] for doc in scenario["updated"]["documents"]}, {company})
                expected = f"{company.lower()}-results"
                self.assertEqual({fact["source"] for fact in baseline["facts"]}, {expected})
                self.assertEqual({fact["source"] for fact in scenario["updated"]["facts"]},
                                 {f"{expected}-amendment"})
