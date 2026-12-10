from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
import json
import unittest
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

from market_sources import IST
from nse_discovery import competing_news_names, discover_filings, latest_equity_report, read_equity_report, search_news


NOW = datetime(2026, 12, 10, 10, tzinfo=IST)


class SourceDiscoveryTests(unittest.TestCase):
    def test_filings_match_exact_symbol_date_and_exchange_document(self):
        item = {
            "symbol": "X&Y", "an_dt": "09-Dec-2026 14:00:00", "desc": "Updates",
            "attchmntFile": "https://nsearchives.nseindia.in/corporate/new.pdf",
        }

        def fetch(url, **_):
            self.assertEqual(parse_qs(urlsplit(url).query)["symbol"], ["X&Y"])
            return json.dumps([
                item, item, dict(item, symbol="X&YFIN"),
                dict(item, an_dt="10-Dec-2026 23:00:00"),
                dict(item, an_dt="09-Oct-2026 14:00:00"),
                dict(item, attchmntFile="https://example.org/corporate/wrong.pdf"),
            ]).encode()

        results = discover_filings("X&Y", NOW, fetch=fetch)
        self.assertEqual([result.url for result in results], [item["attchmntFile"]])

    def test_results_candidates_extend_the_window_without_displacing_recent_announcements(self):
        def item(filename, day, description="", category="Outcome of Board Meeting"):
            return {
                "symbol": "XYZ", "an_dt": f"{day} 14:00:00", "desc": category,
                "attchmntText": description, "attchmntFile": f"https://archives.nseindia.com/corporate/{filename}.pdf",
            }

        recent = item("recent", "08-Dec-2026", category="Updates")
        results = item("results", "27-Oct-2026", "The company submitted unaudited financial results.")
        unrelated = item("appointment", "28-Oct-2026", "Appointment of a director.")
        too_old = item("older", "09-Aug-2026", "The company submitted unaudited financial results.")
        release = item("release", "27-Oct-2026", "Press Release", "Press Release")
        unrelated_release = item("product", "30-Oct-2026", "A product announcement", "Press Release")
        filings = discover_filings("XYZ", NOW, include_results=True,
                                   fetch=lambda *_, **__: json.dumps([
                                       unrelated, results, too_old, recent, release, unrelated_release,
                                   ]).encode())
        self.assertEqual([filing.url for filing in filings],
                         [recent["attchmntFile"], results["attchmntFile"], release["attchmntFile"]])
        self.assertTrue(filings[1].results_candidate)
        self.assertTrue(filings[2].results_release)

    def test_report_uses_completed_session_and_prefers_regular_equity_series(self):
        session = date(2026, 12, 8)
        report_bytes = BytesIO()
        filename = "BhavCopy_NSE_CM_0_0_0_20261208_F_0000.csv"
        with ZipFile(report_bytes, "w") as archive:
            archive.writestr(filename, "TradDt,TckrSymb,SctySrs,ClsPric,TtlTradgVol\n"
                             "2026-12-08,XYZ,BE,16,2000\n"
                             "2026-12-08,XYZ,EQ,15.20,4000\n"
                             "2026-12-08,XYZOTHER,EQ,9,1500\n")
        report = read_equity_report(session, fetch=lambda *_args, **_kwargs: report_bytes.getvalue())
        checked = []

        def read(day):
            checked.append(day)
            return report if day == session else None

        result = latest_equity_report(NOW, read=read)
        self.assertEqual(checked, [date(2026, 12, 9), session])
        self.assertEqual(result.session, session)
        self.assertEqual(result.quotes["XYZ"].price, Decimal("15.20"))
        self.assertEqual(result.quotes["XYZ"].volume, 4000)
        with self.assertRaisesRegex(ValueError, "trade date"):
            with ZipFile(report_bytes, "w") as archive:
                archive.writestr(filename, "TradDt,TckrSymb,SctySrs,ClsPric,TtlTradgVol\n"
                                 "2026-12-07,XYZ,EQ,15.20,4000\n")
            read_equity_report(session, fetch=lambda *_args, **_kwargs: report_bytes.getvalue())

    def test_news_filters_other_listed_issuers_with_overlapping_names(self):
        name = "Atlas & Atlas Limited"
        competitors = competing_news_names(name, [
            name, "Atlas & Atlas Financial Services Ltd", "Tech Atlas Limited",
        ])
        titles = [
            "Atlas &amp; Atlas Financial Services shares rise",
            "Tech Atlas &amp; Atlas Racing announce sponsorship",
            "Atlas &amp; Atlas reports quarterly results",
            "Atlas &amp; Atlas Financial Services and Atlas &amp; Atlas report results",
        ]
        items = "".join(
            f"<item><title>{title} - Publisher</title><source>Publisher</source>"
            f"<link>https://news.google.com/rss/articles/{index}</link>"
            "<pubDate>Wed, 09 Dec 2026 10:00:00 GMT</pubDate></item>"
            for index, title in enumerate(titles)
        )
        leads = search_news(name, NOW, competitors=competitors,
                            fetch=lambda *_args, **_kwargs: f"<rss><channel>{items}</channel></rss>".encode())
        self.assertEqual([lead.url.rsplit("/", 1)[1] for lead in leads], ["2", "3"])
