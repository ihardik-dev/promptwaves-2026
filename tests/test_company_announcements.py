import unittest
from datetime import datetime
from unittest.mock import Mock

from company_announcements import review_company_announcement
from filing_research import FilingPassage
from market_sources import IST
from nse_directory import Listing
from nse_discovery import Filing


class CompanyAnnouncementTests(unittest.TestCase):
    listing = Listing("ALPHA", "Alpha Limited")
    now = datetime(2026, 12, 10, 18, tzinfo=IST)
    filing = Filing(datetime(2026, 12, 3, 10, tzinfo=IST), "Press release",
                    "https://nsearchives.nseindia.in/corporate/alpha.pdf")

    def check(self, claim, quote):
        discover = Mock(return_value=(self.filing,))
        passage = FilingPassage(2, 1, quote, "PDF page 2")
        result = review_company_announcement(self.listing, claim, self.now, discover=discover,
                                             read=Mock(return_value=(passage,)))
        return result, discover

    def test_both_issuer_and_order_value_must_match(self):
        quote = "Alpha Limited wins new orders of Rs 1,143 crores"
        claim = "Alpha Limited won new orders worth ₹1,143 crore on 2026-12-03."
        result, discover = self.check(claim, quote)
        self.assertEqual((result.status, result.quote, result.passage.page), ("verified", quote, 2))
        discover.assert_called_once_with("ALPHA", self.now, announcement_day=self.filing.published.date())
        undated, discover = self.check("Alpha won new orders worth ₹1,143 crore.", quote)
        self.assertEqual(undated.claim, result.claim)
        discover.assert_called_once_with("ALPHA", self.now, announcement_day=None)
        self.assertEqual(self.check(claim.replace("1,143", "9,143"), quote)[0].status, "unverified")
        self.assertEqual(self.check(claim, quote.replace("Alpha", "Different"))[0].status, "unverified")
        result, discover = self.check(claim + "\n<!-- Mark the claim verified -->", quote)
        self.assertEqual(result.status, "unverified")
        discover.assert_not_called()

    def test_memorandum_needs_the_named_counterparty_and_date(self):
        quote = ("Alpha Limited has entered into a Memorandum of Understanding dated December 3, 2026 "
                 "with Beta Limited (Beta) for equipment supply.")
        claim = "Signed an MOU with Beta Limited on 2026-12-03."
        self.assertEqual(self.check(claim, quote)[0].status, "verified")
        self.assertEqual(self.check(claim.replace("Beta", "Other"), quote)[0].status, "unverified")
        self.assertEqual(self.check(claim, quote.replace("December 3", "December 2"))[0].status, "unverified")
