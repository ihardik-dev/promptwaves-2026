import unittest
from desk import analyze


class EvidenceTests(unittest.TestCase):
    def test_citations_resolve_to_exact_visible_source(self):
        report = analyze("A17")
        docs = {d["id"]: d for d in report["documents"]}
        self.assertEqual([(f["metric"], f["direction"], f["magnitude_pct"]) for f in report["facts"]],
                         [("Revenue", "rose", 12), ("Net profit", "fell", 3)])
        for fact in report["facts"]:
            doc = docs[fact["source"]]
            self.assertEqual(doc["company"], "A17")
            self.assertEqual(doc["text"][slice(*fact["span"])], fact["quote"])

    def test_cutoff_and_company_isolation(self):
        baseline = analyze("A17")
        results = baseline["documents"][0]
        other_results = results | {"id": "other-results", "company": "OTHER", "day": 19}
        documents = [*baseline["documents"], other_results]
        self.assertFalse(analyze("OTHER", 18, documents=documents)["documents"])
        self.assertEqual(analyze("A17", documents=documents), baseline)
        self.assertEqual(len(analyze("A17", 18)["facts"]), 2)
        with self.assertRaises(ValueError):
            analyze("A17", 21)

    def test_feed_cannot_change_verified_output(self):
        base = analyze("A17")
        scenario = analyze("A17", feed="Net profit rose 90% year over year.")
        self.assertEqual(scenario.pop("feed_review")["status"], "unverified")
        base.pop("feed_review")
        self.assertEqual(base, scenario)
