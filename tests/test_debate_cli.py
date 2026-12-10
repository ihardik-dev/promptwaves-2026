from io import BytesIO, StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from debate_cli import main, run_debate
from desk import analyze
from fact_check import fact_id


class DebateTests(unittest.TestCase):
    def setUp(self):
        self.practice = analyze("A17")
        revenue, profit = self.practice["facts"]
        self.revenue_id, self.profit_id = fact_id(revenue), fact_id(profit)
        self.upside = {
            "citation_id": "a17-results", "metric": "Revenue", "direction": "rose",
            "magnitude_pct": 12, "period": "year over year",
        }
        self.downside = self.upside | {"metric": "Net profit", "direction": "fell", "magnitude_pct": 3}

    def replies(self):
        return [
            {"target_id": "downside-opening", "disposition": "rebut", "evidence_id": self.revenue_id},
            {"target_id": "upside-opening", "disposition": "rebut", "evidence_id": self.profit_id},
            {"target_id": "upside-opening", "disposition": "unresolved", "evidence_id": self.revenue_id},
        ]

    def test_cli_runs_all_seven_calls_and_links_the_judgment_to_verified_evidence(self):
        decisions = [
            self.upside, self.downside, self.downside,
            *self.replies(),
            {"emphasis": "profitability", "strongest_objection_id": "downside-reply",
             "evidence_needed": "cost_breakdown"},
        ]
        responses = [BytesIO(json.dumps({"candidates": [{
            "finishReason": "STOP", "content": {"parts": [{"text": json.dumps(value)}]},
        }]}).encode()) for value in decisions]
        with (
            TemporaryDirectory() as directory,
            patch("debate_cli.CHECKPOINT_PATH", Path(directory) / "checkpoint.json"),
            patch("sys.argv", ["debate_cli.py"]),
            patch.dict("os.environ", {"GEMINI_API_KEY": "fake-test-key"}),
            patch("gemini_client.urlopen", side_effect=responses) as send,
            patch("sys.stdout", new_callable=StringIO) as stdout,
            patch("sys.stderr", new_callable=StringIO),
        ):
            self.assertEqual(main(), 0)
            self.assertFalse((Path(directory) / "checkpoint.json").exists())

        report = json.loads(stdout.getvalue())
        self.assertEqual(send.call_count, 7)
        self.assertEqual(report["dataset"], "Fictional practice data")
        self.assertEqual({opening["role"] for opening in report["openings"]}, {"upside", "downside", "risk"})
        self.assertEqual(
            [(reply["role"], reply["responds_to"]) for reply in report["replies"]],
            [("upside", "downside-opening"), ("downside", "upside-opening"), ("risk", "upside-opening")],
        )
        judge = report["judge"]
        self.assertEqual(judge["emphasis"], "profitability")
        self.assertEqual(judge["strongest_objection"]["id"], "downside-reply")
        self.assertIn("reconciliation", judge["what_would_change_the_view"])
        self.assertIn("Revenue rose 12%", judge["thesis"])
        self.assertIn("Net profit fell 3%", judge["thesis"])
        documents = {doc["id"]: doc["text"] for doc in self.practice["documents"]}
        for evidence_id in judge["evidence_ids"]:
            citation = report["evidence"][evidence_id]
            self.assertEqual(documents[citation["document_id"]][slice(*citation["span"])], citation["quote"])
        for call in send.call_args_list:
            self.assertNotIn(b"a17-call", call.args[0].data)

    def test_rejects_false_profit_claim_with_correct_document_before_judge(self):
        false_profit = self.downside | {"direction": "rose", "magnitude_pct": 12}
        with patch("debate_cli.generate_json", side_effect=[self.upside, false_profit]) as generate:
            with self.assertRaisesRegex(ValueError, "downside opening rejected"):
                run_debate("fake-test-key")
        self.assertEqual(generate.call_count, 2)

    def test_debate_handles_profit_growth_alongside_lower_revenue(self):
        revised = self.practice["documents"][0] | {
            "id": "revised-results",
            "text": "Revenue fell 4% year over year. Net profit rose 8% year over year.",
        }
        snapshot = analyze("A17", documents=[revised])
        revenue, profit = snapshot["facts"]

        def claim(fact):
            return {**{key: fact[key] for key in ("metric", "direction", "magnitude_pct", "period")},
                    "citation_id": fact["source"]}

        responses = [
            claim(profit), claim(revenue), claim(revenue),
            {"target_id": "downside-opening", "disposition": "rebut", "evidence_id": fact_id(profit)},
            {"target_id": "upside-opening", "disposition": "rebut", "evidence_id": fact_id(revenue)},
            {"target_id": "upside-opening", "disposition": "unresolved", "evidence_id": fact_id(profit)},
            {"emphasis": "balanced", "strongest_objection_id": "risk-reply", "evidence_needed": "cost_breakdown"},
        ]
        with patch("debate_cli.generate_json", side_effect=responses) as generate:
            debate = run_debate("fake-test-key", snapshot=snapshot)
        for call in generate.call_args_list:
            self.assertNotIn("a17-results", call.args[1])
            self.assertIn("revised-results", call.args[1])
        self.assertEqual(debate["openings"][0]["claim"]["metric"], "Net profit")
        self.assertEqual(debate["openings"][1]["claim"]["metric"], "Revenue")
        self.assertIn("Profit rose despite lower revenue", debate["judge"]["thesis"])

    def test_rejects_a_rebuttal_that_cites_only_the_claim_it_is_responding_to(self):
        invalid_reply = self.replies()[0] | {"evidence_id": self.profit_id}
        with patch("debate_cli.generate_json", side_effect=[
            self.upside, self.downside, self.downside, invalid_reply,
        ]) as generate:
            with self.assertRaisesRegex(ValueError, "does not support its disposition"):
                run_debate("fake-test-key")
        self.assertEqual(generate.call_count, 4)

    def test_resume_after_risk_response_timeout_reuses_only_verified_turns(self):
        judge = {"emphasis": "balanced", "strongest_objection_id": "risk-reply",
                 "evidence_needed": "cost_breakdown"}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "checkpoint.json"
            with patch("debate_cli.generate_json", side_effect=[
                self.upside, self.downside, self.downside, *self.replies()[:2], TimeoutError(),
            ]):
                with self.assertRaises(TimeoutError):
                    run_debate("fake-test-key", checkpoint=path)
            saved = path.read_text(encoding="utf-8")
            self.assertEqual(len(json.loads(saved)), 5)
            self.assertNotIn("fake-test-key", saved)

            with patch("debate_cli.generate_json", side_effect=[self.replies()[2], judge]) as generate:
                report = run_debate("fake-test-key", checkpoint=path)
            self.assertEqual(generate.call_count, 2)
            self.assertTrue(generate.call_args_list[0].args[1].startswith("risk response"))
            self.assertEqual(len(report["resumed_stages"]), 5)
            self.assertEqual(report["judge"]["strongest_objection"]["id"], "risk-reply")
