import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace

from market_sources import IST
from reliance_debate import SIGNALS, run_reliance_debate, verify_signals


class RelianceDebateTests(unittest.TestCase):
    checked_at = datetime(2026, 12, 9, 18, tzinfo=IST)

    def pdf(self, finance="Finance Costs increased by 10% Y-o-Y to ₹ 3,000 crore"):
        pages = [
            "", "",
            "Quarterly Performance (2Q FY27 vs 2Q FY26) "
            "Gross Revenue increased by 12% Y-o-Y to ₹ 4,000 crore "
            "Oil and Gas segment EBITDA was lower by 5% on Y-o-Y basis",
            f"Media Release {finance}",
        ]
        return SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda text=text: text) for text in pages])

    def test_verified_check_contains_directions_and_citations_resolve(self):
        check = verify_signals(self.pdf(), self.checked_at)
        self.assertEqual(
            check,
            {
                "filing_date": "2026-10-30",
                "checked_at_ist": "2026-12-09T18:00:00+05:30",
                "directions": {"revenue": "rose", "finance": "rose", "oil_gas": "fell"},
            },
        )
        debate = run_reliance_debate(check, self.checked_at)
        self.assertEqual([turn["role"] for turn in debate["turns"]], ["Upside", "Downside", "Risk"])
        self.assertEqual([SIGNALS[turn["evidence"]].page for turn in debate["turns"]], [3, 4, 3])
        for turn in debate["turns"]:
            self.assertIn(turn["reply_evidence"], check["directions"])
            self.assertNotEqual(turn["role"], turn["responds_to"])

    def test_missing_or_zero_finance_increase_cannot_produce_check(self):
        for finance in ("Finance Costs decreased", "Finance Costs increased by 0% Y-o-Y to ₹ 3,000 crore"):
            with self.subTest(finance=finance), self.assertRaisesRegex(ValueError, "Finance costs"):
                verify_signals(self.pdf(finance), self.checked_at)

    def test_future_or_contradictory_checks_cannot_produce_debate(self):
        check = verify_signals(self.pdf(), self.checked_at)
        with self.assertRaises(ValueError):
            run_reliance_debate(check, self.checked_at - timedelta(seconds=1))
        check["directions"]["oil_gas"] = "rose"
        with self.assertRaises(ValueError):
            run_reliance_debate(check, self.checked_at)
