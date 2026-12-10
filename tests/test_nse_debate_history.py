from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
import unittest

from nse_debate import prepare_debate
from nse_debate_history import DebateHistory
from test_nse_debate import checked, event, filing, row


class NSEHistoryTests(unittest.TestCase):
    def setUp(self):
        self.history = DebateHistory()
        self.baseline = filing(5, results=True)
        self.rows = (row(self.baseline, "consolidated", 9),
                     row(self.baseline, "consolidated", 9, "profit after tax"))
        self.model_runs = []

    def generate(self, packet):
        self.model_runs.append(packet)
        return {"judge": {"evidence_id": "E1"}}

    def review(self, *documents, unavailable=False):
        return self.history.review(
            "M&M", lambda: (prepare_debate((checked(self.baseline, *self.rows), *documents)),
                            {self.baseline.url} if unavailable else set()),
            self.generate,
        )

    def test_reopening_ignores_routine_listings_but_verified_event_runs_again(self):
        initial = self.review()
        routine = self.review(checked(filing(8)))
        self.assertIs(initial.saved, routine.saved)
        self.assertEqual(routine.status, "reused")
        self.assertEqual(len(self.model_runs), 1)

        update = filing(9)
        fresh = self.review(checked(update, event(update, "Issuer reported completing a transaction.")))
        self.assertEqual(fresh.status, "generated")
        self.assertEqual(len(self.model_runs), 2)
        self.assertIn("Added · 09 Nov 2026", fresh.saved.changes[0])
        self.assertEqual(fresh.saved.packet.updates, (update,))

    def test_corrected_cited_row_refreshes_but_pdf_bytes_and_outages_do_not(self):
        initial = self.review()
        first, second = self.rows
        self.rows = (replace(first, id="other-pdf-digest:" + first.id), second)
        self.assertIs(initial.saved, self.review().saved)

        item = replace(first.observations[0], amount=first.observations[0].amount + 1, reported_value="124.45")
        self.rows = (replace(first, observations=(item, *first.observations[1:])), second)
        self.assertIs(initial.saved, self.review(unavailable=True).saved)
        self.assertEqual(len(self.model_runs), 1)
        changed = self.review()
        self.assertEqual(changed.status, "generated")
        self.assertIn("Changed", changed.saved.changes[0])
        self.assertIn("124.45", changed.saved.changes[0])

    def test_two_simultaneous_opens_share_one_run(self):
        both_ready = Barrier(2)

        def open_debate():
            both_ready.wait(timeout=2)
            return self.review()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = tuple(pool.map(lambda _: open_debate(), (0, 1)))
        self.assertIs(first.saved, second.saved)
        self.assertEqual({first.status, second.status}, {"generated", "reused"})
        self.assertEqual(len(self.model_runs), 1)
