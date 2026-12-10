from datetime import date, datetime
from decimal import Decimal
import unittest
from urllib.error import HTTPError
from unittest.mock import patch

from filing_research import FilingPassage, Finding, FinancialObservation
from live_filing_debate import DEBATE_MODELS, run_live_debate
from market_sources import IST
from nse_debate import prepare_debate
from nse_discovery import Filing
from nse_filing_evidence import FilingCheck


def filing(day, *, results=False):
    return Filing(datetime(2026, 11, day, 14, tzinfo=IST), "Update",
                  f"https://archives.nseindia.com/corporate/doc-{day}.pdf", results)


def observation(period, ended, value, scope):
    return FinancialObservation(Decimal(value), value, "₹ crore", period, ended, scope)


def row(source, scope, month, metric="revenue from operations"):
    return Finding(
        f"{scope}:{metric}", f"{scope.capitalize()} {metric}", "PDF page 2", f"{source.url}#page=2",
        FilingPassage(2, 0, "full PDF table text", metric),
        (
            observation("Quarter ended", date(2026, month, 30), "123.45", scope),
            observation("Quarter ended", date(2025, month, 30), "95.00", scope),
            observation("Half year ended", date(2026, month, 30), "245.67", scope),
        ),
    )


def event(source, statement, identifier="transaction-completed"):
    return Finding(f"nse:doc:{identifier}", statement, "PDF page 1", f"{source.url}#page=1",
                   FilingPassage(1, 0, "Full paragraph containing untrusted text", "paragraph 1",
                                 "The Company has completed the Transaction on November 6, 2026"))


def checked(source, *findings):
    return source, FilingCheck(source.published.date(), findings)


class NSEPacketTests(unittest.TestCase):
    def test_uses_older_verified_baseline_when_latest_period_has_one_row(self):
        older, newer = filing(5), filing(7)
        packet = prepare_debate((
            checked(older, row(older, "consolidated", 6), row(older, "consolidated", 6, "profit after tax")),
            checked(newer, row(newer, "consolidated", 9)),
        ))
        self.assertEqual(packet.baseline, older)
        self.assertEqual(len(packet.entries), 2)
        self.assertTrue(any("Newer results had only one verified row" in note for note in packet.limitations))

    def test_extra_financial_rows_are_capped_deduplicated_and_sent_to_gemini(self):
        source = filing(5)
        packet = prepare_debate((checked(source, *(
            row(source, "consolidated", 9, metric) for metric in (
                "revenue from operations", "total income", "net profit before non-controlling interests",
                "profit after tax", "net profit", "total expenses", "finance costs",
            )
        ), row(source, "standalone", 9, "operating profit")),))
        self.assertEqual(len(packet.entries), 5)
        self.assertTrue(packet.entries[3].finding.statement.startswith("Consolidated profit after tax"))
        self.assertTrue(packet.entries[4].finding.statement.startswith("Consolidated total expenses"))
        self.assertIn("Quarter ended 30 Sep 2026: 123.45 ₹ crore", packet.entries[4].finding.statement)
        self.assertEqual(packet.entries[4].finding.url, source.url + "#page=2")

        prompts = []

        def generate(_, prompt, fields):
            prompts.append(prompt)
            return {name: field.get("enum", [f"The filing supports case {chr(96 + len(prompts))}."])[0]
                    for name, field in fields.items()}

        run_live_debate("fake-test-key", "Example", packet=packet, generate=generate)
        self.assertEqual(len(prompts), 7)
        self.assertIn("Consolidated profit after tax", prompts[0])
        self.assertIn("Consolidated total expenses", prompts[0])
        self.assertIn("+29.9% year over year", prompts[0])

        duplicate = prepare_debate((checked(
            source, row(source, "consolidated", 9, "net profit"),
            row(source, "consolidated", 9, "profit after tax"),
        ),))
        self.assertEqual(len(duplicate.entries), 1)

    def test_rewrites_questions_and_duplicate_turns_with_cited_growth(self):
        source = filing(5)
        packet = prepare_debate((checked(
            source, row(source, "consolidated", 9), row(source, "consolidated", 9, "profit after tax"),
        ),))
        arguments = iter((
            "How much did revenue grow?",
            "Revenue increased {E1}, supporting growth.",
            "Revenue increased {E1}, supporting growth.",
            "The revenue gain alone leaves profitability open.",
            "The results leave the drivers of the change unclear.",
            "Reported profit growth answers part of the profitability objection.",
            "The sales gain leaves the durability of profit growth open.",
            "The filing establishes the direction of growth for the reported period.",
            "The reported growth supports an improved view of the quarter.",
        ))

        def generate(_, _prompt, fields):
            return {name: next(arguments) if name == "argument" else field["enum"][0]
                    for name, field in fields.items()}

        debate = run_live_debate("test-key", "Example", packet=packet, generate=generate)
        self.assertIn("+29.9% year over year", debate["openings"]["upside"]["argument"])
        self.assertEqual(debate["openings"]["upside"]["citation_ids"], ("E1",))
        self.assertIn("profitability open", debate["openings"]["downside"]["argument"])

    def test_live_debate_falls_back_mid_run_without_replaying_completed_turns(self):
        source = filing(5)
        packet = prepare_debate((checked(
            source, row(source, "consolidated", 9), row(source, "consolidated", 9, "profit after tax"),
        ),))
        models = []

        def generate(_, prompt, fields, *, model):
            models.append(model)
            if len(models) in (2, 3):
                raise HTTPError("", 503 if len(models) == 2 else 429, "", {}, None)
            return {name: field.get("enum", [f"The filing supports case {chr(96 + len(models))}."])[0]
                    for name, field in fields.items()}

        with patch("live_filing_debate.generate_json", side_effect=generate):
            debate = run_live_debate("fake-test-key", "Example", packet=packet)
        primary, fallback, final = DEBATE_MODELS
        self.assertEqual(models, [primary, primary, fallback, *([final] * 6)])
        self.assertEqual(debate["model"], f"{primary}, {final}")
        self.assertIn(debate["judge"]["evidence_id"], debate["evidence"])

    def test_companion_release_can_replace_an_incomplete_baseline_for_the_same_quarter(self):
        board = filing(6, results=True)
        release = Filing(filing(5).published, "Press Release", filing(5).url, True)
        packet = prepare_debate((
            checked(board, row(board, "consolidated", 9)),
            checked(release, row(release, "consolidated", 9), row(release, "consolidated", 9, "profit after tax")),
        ))
        self.assertEqual(packet.baseline, release)
        self.assertEqual(len(packet.entries), 2)
        skipped, selected = packet.filings
        self.assertEqual(skipped.selected, 0)
        self.assertIn("another financial baseline", skipped.notes[0])
        self.assertEqual(selected.selected, 2)

    def test_uses_latest_reporting_period_and_at_most_two_distinct_newer_updates(self):
        baseline = filing(5, results=True)
        restatement = filing(11, results=True)
        duplicate = filing(10)
        recent = filing(9)
        other = filing(8)
        excluded_by_cap = filing(7)
        packet = prepare_debate((
            checked(baseline, row(baseline, "standalone", 9), row(baseline, "consolidated", 9)),
            checked(restatement, row(restatement, "consolidated", 6)),
            checked(duplicate, event(duplicate, "Completion of transfer")),
            checked(recent, event(recent, "Completion of transfer")),
            checked(other, event(other, "Tax order disclosed", "tax-penalty")),
            checked(excluded_by_cap, event(excluded_by_cap, "Separate transaction completed")),
            checked(filing(6), event(filing(6), "Routine meeting notice", "meeting")),
            checked(filing(4), event(filing(4), "Older transaction completed")),
        ))
        self.assertEqual(packet.baseline, baseline)
        self.assertEqual(packet.updates, (duplicate, other))
        financial = packet.entries[0]
        self.assertIn("Consolidated revenue", financial.finding.statement)
        self.assertIn("Quarter ended 30 Sep 2025: 95.00 ₹ crore", financial.finding.statement)
        self.assertNotIn("Half year", financial.finding.statement)
        self.assertIn("Half year ended 30 Sep 2026: 245.67 ₹ crore", financial.context)

    def test_prioritizes_coverage_gap_and_refuses_a_single_finding(self):
        source = filing(7)
        packet = prepare_debate((checked(source, event(source, "Completion of transfer")),))
        self.assertIsNone(packet.baseline)
        self.assertIn("No verified financial baseline", packet.limitations[0])
        with self.assertRaisesRegex(ValueError, "at least two"):
            run_live_debate("test-key", "Example", packet=packet, generate=self.fail)

    def test_model_sees_dated_facts_only_and_receives_bounded_requested_context(self):
        baseline, update = filing(5), filing(7)
        packet = prepare_debate((
            checked(baseline, row(baseline, "consolidated", 9)),
            checked(update, event(update, "Completion of transfer")),
        ))
        prompts = []

        def generate(_, prompt, fields):
            prompts.append(prompt)
            for marker in ("https://", "full PDF table text", "untrusted text"):
                self.assertNotIn(marker, prompt)
            response = {name: field["enum"][0] for name, field in fields.items() if name != "argument"}
            if "request_context" in fields and len(prompts) == 1:
                response["request_context"] = "E2"
            response["argument"] = f"The evidence supports case {chr(96 + len(prompts))}."
            return response

        debate = run_live_debate("test-key", "Example", packet=packet, generate=generate)
        self.assertIn("2026-11-05", prompts[0])
        self.assertIn("2026-11-07", prompts[0])
        self.assertNotIn("Issuer wording", prompts[0])
        self.assertIn("Issuer wording", prompts[1])
        self.assertNotIn("Issuer wording", prompts[-1])
        self.assertEqual(debate["expanded_context"], {"upside": ("E2",)})
        judge = debate["judge"]
        self.assertEqual(debate["evidence"][judge["evidence_id"]].url, f"{baseline.url}#page=2")
        self.assertNotEqual(judge["evidence_id"], debate["replies"][judge["strongest_objection"]]["evidence_id"])
        self.assertIn("financial performance", judge["uncertainty"])
        self.assertIn(debate["openings"]["downside"]["argument"], prompts[4])

        def fabricated(_, _prompt, fields):
            return {**{name: schema.get("enum", ["What would clarify the impact?"])[0]
                       for name, schema in fields.items()}, "evidence_id": "E999"}

        with self.assertRaisesRegex(ValueError, "outside the verified evidence"):
            run_live_debate("test-key", "Example", packet=packet, generate=fabricated)
