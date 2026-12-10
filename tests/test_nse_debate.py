from datetime import date, datetime
from decimal import Decimal
import unittest

from filing_research import FilingPassage, Finding, FinancialObservation
from live_filing_debate import run_live_debate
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
            response = {name: field["enum"][0] for name, field in fields.items() if name != "question"}
            if "request_context" in fields and len(prompts) == 1:
                response["request_context"] = "E2"
            response["question"] = "What would clarify the impact?"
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

        def fabricated(_, _prompt, fields):
            return {**{name: schema.get("enum", ["What would clarify the impact?"])[0]
                       for name, schema in fields.items()}, "evidence_id": "E999"}

        with self.assertRaisesRegex(ValueError, "outside the verified evidence"):
            run_live_debate("test-key", "Example", packet=packet, generate=fabricated)
