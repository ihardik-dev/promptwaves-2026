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
    def test_results_with_dates_wrapped_across_two_header_lines(self):
        centers = (62, 86, 110, 134, 158, 182)
        annex = "\n".join((
            LISTING.name,
            "Standalone financial results for the quarter and half year ended 30 September 2026",
            "₹ in crore",
            placed("", ("Quarter ended", "Quarter ended", "Quarter ended", "Half Year", "Half Year", "Year ended"), centers),
            placed("Particulars", ("30.09.2026", "30.06.2026", "30.09.2025", "", "", "31.03.2026"), centers),
            placed("", ("", "", "", "30.09.2026", "30.09.2025", ""), centers),
            placed("Revenue from operations", ("100", "90", "80", "190", "150", "300"), centers),
            placed("Total income", ("110", "95", "85", "205", "160", "320"), centers),
        ))
        findings = [item for item in self.verify(annex).findings if item.observations]
        self.assertEqual(len(findings), 2)
        self.assertEqual([item.ended for item in findings[0].observations],
                         [date(2026, 9, 30), date(2026, 6, 30), date(2025, 9, 30),
                          date(2026, 9, 30), date(2025, 9, 30), date(2026, 3, 31)])
        self.assertEqual(findings[0].observations[2].amount, Decimal("80"))
        self.assertEqual(findings[0].observations[3].period, "Half year ended")

    def test_damaged_comparison_date_keeps_only_verified_current_quarter(self):
        annex = "\n".join((
            LISTING.name,
            "Standalone financial results for the quarter and half year ended September 30, 2026",
            "In crore",
            placed("", ("Quarter ended", "Half year ended"), (74, 110)),
            placed("Particulars", ("30.09.2026", "39.09.2025", "30.09.2026")),
            placed("Total income (1)+(2)", ("123.45", "100.00", "250.00")),
            placed("Interest expended", ("20.00", "15.00", "40.00")),
        ))
        financial = [fact for fact in self.verify(annex).findings if fact.observations]
        self.assertEqual(len(financial), 2)
        self.assertEqual([fact.observations[0].amount for fact in financial],
                         [Decimal("123.45"), Decimal("20.00")])
        for fact in financial:
            self.assertEqual(len(fact.observations), 1)
            self.assertEqual(fact.observations[0].ended, date(2026, 9, 30))
            self.assertEqual(fact.observations[0].unit, "crore (currency unspecified)")
        conflicting = annex.replace("September 30, 2026", "June 30, 2026")
        self.assertFalse(any(fact.observations for fact in self.verify(conflicting).findings))

    def test_dated_release_highlights_use_only_current_quarter_money_figures(self):
        release = Filing(FILING.published, "Press Release", FILING.url, True)
        page = (
            f"{LISTING.name} reported its consolidated financial results for the quarter ending September 30, 2026.\n\n"
            "Highlights of the Quarter Ended September 30, 2026\n\n"
            "• Q2 Revenue at ₹73,188 crore; Growth 11.2%\n"
            "• Net Profit at ₹13,884 crore | Net Margin at 19.0%\n\n"
            "Subsidiary Revenue at ₹200 crore."
        )
        facts = [fact for fact in self.verify(page, filing=release).findings if fact.observations]
        self.assertEqual([fact.observations[0].amount for fact in facts],
                         [Decimal("73188"), Decimal("13884")])
        self.assertTrue(all(fact.observations[0].scope == "consolidated" for fact in facts))

    def test_results_release_preserves_parent_scope_and_ignores_subsidiary(self):
        release = Filing(FILING.published, "Press Release", FILING.url, True)
        highlights = (
            "Financial Highlights for Q2FY27 – Example & Example Limited (Consolidated)\n"
            "• Consolidated Revenue stood at Rs 2,298 crore\n"
            "• Net Profit Rs 1,301 crore\n\n"
            "Financial Highlights for Q2FY27 – Subsidiary Limited (Consolidated)\n"
            "• Net Profit Rs 752 crore\n"
        )
        facts = [fact for fact in self.verify(highlights, filing=release).findings if fact.observations]
        self.assertEqual([fact.observations[0].amount for fact in facts], [Decimal("2298"), Decimal("1301")])
        self.assertTrue(all(fact.url == release.url + "#page=2" for fact in facts))
        self.assertTrue(all(fact.observations[0].ended == date(2026, 9, 30) for fact in facts))
        contradictory = "For the quarter ended June 30, 2026.\n" + highlights
        self.assertFalse(any(fact.observations for fact in self.verify(contradictory, filing=release).findings))

    def test_release_table_uses_quarterly_columns_and_excludes_growth_and_half_year(self):
        release = Filing(FILING.published, "Press Release", FILING.url)
        centers = (40, 55, 70, 85, 100, 115)
        layout = "\n".join((
            "Example & Example Limited announced results for the quarter and half year ended September 30, 2026.",
            "Key Performance Highlights (Consolidated):",
            placed("Particulars (₹ crores)", ("Q2FY26", "Q2FY27", "Growth", "H1FY26", "H1FY27", "Growth"), centers),
            placed("Net Sales", ("3,540", "4,285", "21.1%", "7,283", "8,826", "21.2%"), centers),
            placed("Profit After Tax", ("585", "626", "7.1%", "1,263", "1,510", "19.6%"), centers),
        ))
        rows = [fact.observations for fact in self.verify(layout, filing=release).findings if fact.observations]
        self.assertEqual([[item.amount for item in row] for row in rows], [[3540, 4285], [585, 626]])
        self.assertTrue(all(item.scope == "consolidated" for row in rows for item in row))

    def test_scanned_release_requires_financial_rows_to_agree_across_reads(self):
        release = Filing(FILING.published, "Press Release", FILING.url, True)
        layout = "\n".join((
            "Example & Example Limited announced results for the quarter ended September 30, 2026.",
            "Consolidated Financial Performance",
            "Particulars",
            placed("(in INR Millions)", ("Q2FY27", "Q2FY26", "YoY")),
            placed("Revenue", ("4,588.6", "3,233.1", "41.9%")),
            placed("PAT", ("808.1", "532.4", "51.8%")),
        ))
        second = layout.replace("808.1", "806.1")
        with patch("nse_filing_evidence.read_scanned_layout", side_effect=[COVER, layout, second]):
            check = self.verify("", cover="", filing=release)
        self.assertEqual([item.statement for item in check.findings], ["Consolidated revenue (issuer results release)"])
        self.assertEqual(check.findings[0].observations[0].unit, "₹ million")
        self.assertEqual(check.findings[0].observations[0].amount, Decimal("4588.6"))
        self.assertEqual(check.findings[0].url, f"{release.url}#page=2")

    def test_scanned_results_annex_requires_latest_quarter_to_agree(self):
        filing = Filing(FILING.published, FILING.category, FILING.url, True)
        layout = "\n".join((
            "Example & ExampleLimited",
            "Statement of Unaudited Financial Results for the Quarter and Six Month",
            "(Rs.inLakhs)",
            placed("", ("Quarter ended", "Six Month ended"), (74, 110)),
            placed("Particulars", ("30.09.2026", "30.09.2025", "30.09.2026")),
            placed("(a)  Revenue from operations", ("123.45", "105.60", "205.00")),
            placed("Total Income", ("125.90", "108.50", "220.00")),
            placed("Operating Profit", ("16.90", "12.50", "28.00")),
        ))
        with patch("nse_filing_evidence.read_scanned_layout",
                   side_effect=["Auditor's review", layout, layout.replace("16.90", "18.90")]):
            checked = self.verify("", "", filing=filing)
        rows = [finding for finding in checked.findings if finding.observations]
        self.assertEqual([row.observations[0].amount for row in rows], [Decimal("123.45"), Decimal("125.90")])
        self.assertTrue(all(row.url.endswith("#page=3") for row in rows))
        self.assertTrue(all(row.observations[0].scope == "unspecified" for row in rows))
        self.assertTrue(all(row.observations[0].unit == "₹ lakh" for row in rows))

    def test_results_annex_uses_separately_printed_years(self):
        filing = Filing(FILING.published, FILING.category, FILING.url, True)
        cover = "National Stock Exchange of India Limited\nNovember 5, 2026\nDear Sir/Madam"
        signature = "For Example & Example Li    mited\n\nA. Person\n\nCompany Secretary"
        annex = "\n".join((
            "Example & Example Limited and Subsidiaries",
            "Extracted from the Condensed Consolidated Statement of Comprehensive Income under IFRS for:",
            "(In ₹ crore)",
            placed("", ("3 months ended", "3 months ended", "6 months ended")),
            placed("Particulars", ("September 30,", "September 30,", "September 30,")),
            placed("", ("2026", "2025", "2026")),
            placed("Revenues", ("19,100", "18,500", "35,600")),
            placed("Operating profit", ("2,050", "1,985", "4,550")),
        ))
        checked = self.verify(signature, annex, cover=cover, filing=filing)
        rows = [finding for finding in checked.findings if finding.observations]
        self.assertEqual(len(rows), 2)
        self.assertEqual([item.period for item in rows[0].observations],
                         ["Quarter ended", "Quarter ended", "Half year ended"])
        self.assertTrue(all(row.url.endswith("#page=3") for row in rows))
        denied = self.verify(signature.replace("Company Secretary", "External Auditor"), annex, cover=cover, filing=filing)
        self.assertFalse(denied.findings)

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

    def test_extracts_pat_and_expenses_from_dated_columns(self):
        layout = table("consolidated", "crore") + "\n" + "\n".join((
            placed("Net profit after tax", ("20.00", "15.00", "35.00")),
            placed("Total expenses", ("80.00", "70.00", "150.00")),
        ))
        checked = self.verify(layout)
        self.assertEqual(
            [(fact.statement, fact.observations[0].amount, fact.url) for fact in checked.findings[-2:]],
            [("Consolidated profit after tax", Decimal("20"), FILING.url + "#page=2"),
             ("Consolidated total expenses", Decimal("80"), FILING.url + "#page=2")],
        )

    def test_two_page_cover_uses_exact_symbol_and_continuation_signature(self):
        cover = COVER.replace("For Example & Example Limited", "")
        continuation = "Yours faithfully\nFor Example & Example Limited"
        checked = self.verify(continuation, table("consolidated", "crore"), cover=cover)
        self.assertEqual(checked.document_date, date(2026, 11, 5))
        wrong = self.verify(continuation, cover=cover.replace("Scrip Symbol: X&Y", "Scrip Symbol: OTHER"))
        self.assertIsNone(wrong.document_date)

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
