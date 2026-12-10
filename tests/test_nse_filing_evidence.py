from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from market_sources import IST
from nse_directory import Listing
from nse_discovery import Filing
from nse_filing_evidence import verify_nse_filing


LISTING = Listing("X&Y", "Example & Example Limited")
FILING = Filing(datetime(2026, 11, 5, 14, tzinfo=IST), "Financial Results",
                "https://nsearchives.nseindia.in/corporate/example.pdf")
COVER = """
5th November 2026
National Stock Exchange of India Limited
Scrip Symbol: X&Y

Sub: Board outcome

The Company has completed the Transaction on November 4, 2026.

For Example & Example Limited
"""
COLUMNS = (62, 86, 110)


def placed(label, cells, centers=COLUMNS):
    line = label
    for center, cell in zip(centers, cells):
        line = line.ljust(center - len(cell) // 2) + cell
    return line


def table(scope, unit, cells=("(123.45)", "234.50", "1,23,456.70")):
    return "\n".join((
        "Example & Example Limited",
        f"Statement of {scope} financial results for the quarter and half year",
        f"Rs. in {unit}",
        placed("", ("Quarter ended", "Half year ended"), (74, 110)),
        placed("Particulars", ("30 Sep 2026", "30 Sep 2025", "30 Sep 2026")),
        placed("a. Revenue from operations", cells),
    ))


class NSEFilingEvidenceTests(unittest.TestCase):
    def test_extracts_cited_quarterly_prose_when_columns_are_unreadable(self):
        summary = (
            "Example & Example Limited\n\n"
            "Consolidated Financial Results\nfor the quarter ended September 30, 2026\n\n"
            "The group achieved consolidated revenues of ₹ 56,700 crore for the quarter ended September 30, 2026.\n\n"
            "The Company, for the quarter ended September 30, 2026, posted a Consolidated Profit After "
            "Tax (PAT) of ₹ 4,200 crore.\n\n"
            "The Company, for the quarter ended June 30, 2026, posted a Consolidated Profit After "
            "Tax (PAT) of ₹ 3,100 crore."
        )
        checked = self.verify(summary, filing=Filing(FILING.published, FILING.category, FILING.url, True))
        facts = [fact for fact in checked.findings if fact.observations]
        self.assertEqual([fact.observations[0].amount for fact in facts], [Decimal("56700"), Decimal("4200")])
        self.assertTrue(all(fact.url == FILING.url + "#page=2" for fact in facts))

    def test_esg_rating_must_refer_to_the_issuer(self):
        rating = ('NSE Sustainability Ratings and Analytics Limited has assigned ESG rating of “77.00” '
                  '(Rating category - Leader) to the Company for financial year 2026.')
        checked = self.verify(cover=COVER + "\n\n" + rating)
        self.assertTrue(any(fact.id.endswith(":esg-rating") for fact in checked.findings))
        wrong = self.verify(cover=COVER + "\n\n" + rating.replace("the Company", "its affiliate"))
        self.assertFalse(any(fact.id.endswith(":esg-rating") for fact in wrong.findings))

    def verify(self, *layouts, listing=LISTING, filing=FILING, cover=COVER):
        pdf = SimpleNamespace(pages=[
            SimpleNamespace(extract_text=lambda text=text, **_: text) for text in (cover, *layouts)
        ])
        with patch("nse_filing_evidence.PdfReader", return_value=pdf):
            return verify_nse_filing(listing, filing, fetch=lambda _: b"%PDF-test")

    def test_preserves_column_period_scale_scope_and_citations(self):
        checked = self.verify(table("consolidated", "crore"), table("standalone", "lakh"))
        self.assertEqual(checked.document_date, date(2026, 11, 5))
        self.assertFalse(checked.notes)
        transaction, consolidated, standalone = checked.findings
        self.assertIn("04 Nov 2026", transaction.statement)
        self.assertIn("the Transaction", transaction.passage.excerpt)
        self.assertEqual(consolidated.url, FILING.url + "#page=2")
        self.assertEqual(standalone.url, FILING.url + "#page=3")
        self.assertIn("Revenue from operations", consolidated.passage.locator)
        self.assertEqual([(item.period, item.ended, item.amount, item.scope, item.unit)
                          for item in consolidated.observations], [
            ("Quarter ended", date(2026, 9, 30), Decimal("-123.45"), "consolidated", "₹ crore"),
            ("Quarter ended", date(2025, 9, 30), Decimal("234.50"), "consolidated", "₹ crore"),
            ("Half year ended", date(2026, 9, 30), Decimal("123456.70"), "consolidated", "₹ crore"),
        ])
        self.assertTrue(all(item.unit == "₹ lakh" and item.scope == "standalone" for item in standalone.observations))

    def test_rejects_wrong_issuer_date_or_unreadable_cover(self):
        for bad_cover, reason in (
            (COVER.replace("Scrip Symbol: X&Y", "Scrip Symbol: X&YFIN"), "selected issuer"),
            (COVER.replace("For Example & Example Limited", "For Other Example & Example Limited"), "selected issuer"),
            (COVER.replace("5th November", "4th November"), "publication date"),
            ("", "no readable text"),
        ):
            with self.subTest(reason=reason, cover=bad_cover):
                checked = self.verify(table("consolidated", "crore"), cover=bad_cover)
                self.assertIsNone(checked.document_date)
                self.assertFalse(checked.findings)
                self.assertIn(reason, checked.notes[0])

    def test_omits_missing_misaligned_and_unlabeled_values(self):
        aligned = table("consolidated", "crore")
        shifted = aligned.rsplit("\n", 1)[0] + "\n" + placed("Revenue from operations",
                                                            ("123.45", "234.50", "300"), (62, 72, 110))
        for layout, reason in (
            (table("consolidated", "crore", ("123.45", "-", "300")), "every dated column"),
            (shifted, "every dated column"),
            (aligned.replace("Rs. in crore", "Amounts"), "currency and unit"),
            (aligned.replace("Half year ended", " " * len("Half year ended")), "reporting periods"),
            (aligned.replace("Statement of consolidated", "Statement of standalone and consolidated"), "scope"),
        ):
            with self.subTest(reason=reason, layout=layout):
                checked = self.verify(layout)
                self.assertEqual(len(checked.findings), 1)
                self.assertFalse(checked.findings[0].observations)
                self.assertIn(reason, checked.notes[0])

    def test_rejects_attachments_outside_official_archive_before_fetch(self):
        for url in ("https://example.org/corporate/report.pdf",
                    "https://nsearchives.nseindia.in/corporate/%2e%2e%2freport.pdf"):
            with self.subTest(url=url):
                def no_fetch(_):
                    self.fail("Unapproved URL was fetched")

                checked = verify_nse_filing(LISTING, Filing(FILING.published, "Updates", url), fetch=no_fetch)
                self.assertFalse(checked.findings)
                self.assertIn("outside the NSE", checked.notes[0])
