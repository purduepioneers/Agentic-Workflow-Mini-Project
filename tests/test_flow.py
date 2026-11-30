"""Run from the repo root:  python -m unittest discover tests -v"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents import agent1, agent2, agent3  # noqa: E402
from agents.db import MemoryStore, get_gate, get_run, set_gate, set_run  # noqa: E402
from run_all import RunStopped, pending_queries, run_pipeline  # noqa: E402

QID = "test-query"


def scripted(*decisions):
    """Decisions are consumed one per gate visit: 'approve', or (reason, comment)."""
    queue = list(decisions)

    def decide(store, query_id, gate):
        d = queue.pop(0)
        if d == "approve":
            set_gate(store, query_id, gate, status="approved", reject_reason=None)
        else:
            reason, comment = d
            set_gate(store, query_id, gate, status="rejected", reject_reason=reason, comment=comment)
    return decide


def finish_edit(store, query_id):
    set_run(store, query_id, agent2.AGENT, "pending")


class FlowTests(unittest.TestCase):
    def setUp(self):
        os.environ["TEST_INBOXES"] = "test@example.com"
        os.environ["AGENT1_MODE"] = "stub"  # offline synthetic data, no LLM
        os.environ.pop("SMTP_HOST", None)
        self.store = MemoryStore()
        self.store.insert("queries", {"query_id": QID, "prompt": "G7 GDP growth", "status": "pending"})
        self.tmp = tempfile.TemporaryDirectory()
        agent2.OUT = Path(self.tmp.name)  # keep test PDFs out of the repo

    def tearDown(self):
        self.tmp.cleanup()

    def go(self, *decisions):
        return run_pipeline(self.store, QID, decide=scripted(*decisions),
                            finish_edit=finish_edit, poll=0, timeout=0)

    def test_happy_path_delivers_once(self):
        self.assertEqual(self.go("approve", "approve"), "delivered")
        self.assertEqual(get_run(self.store, QID, "agent_3")["status"], "done")
        self.assertEqual(len(self.store.select("kpis", query_id=QID)), 9)

    def test_gate1_reject_then_approve_reruns_agent1(self):
        self.go(("fix_data", "use another year"), "approve", "approve")
        self.assertEqual(len(self.store.select("raw_data", query_id=QID)), 3)  # replaced, not doubled
        self.assertEqual(get_gate(self.store, QID, 1)["revision_count"], 1)

    def test_two_rejects_at_gate1_stop_the_run(self):
        with self.assertRaises(RunStopped):
            self.go(("fix_data", "a"), ("fix_data", "b"))
        self.assertEqual(get_run(self.store, QID, "agent_2")["status"], "failed")  # never started
        self.assertIsNone(get_run(self.store, QID, "agent_3"))  # delivery never started

    def test_fix_presentation_goes_through_human_edit_then_agent2(self):
        self.go("approve", ("fix_presentation", "bigger title"), "approve")
        revisions = [p["revision"] for p in self.store.select("presentations", query_id=QID)]
        self.assertEqual(revisions, [1, 2])

    def test_gate2_fix_data_goes_back_to_agent1_and_gate1(self):
        self.go("approve", ("fix_data", "wrong countries"), "approve", "approve")
        self.assertEqual(get_run(self.store, QID, "agent_3")["status"], "done")

    def test_cancel_stops_without_delivery(self):
        with self.assertRaises(RunStopped):
            self.go("approve", ("cancel", ""))
        self.assertEqual(get_run(self.store, QID, "agent_3")["status"], "failed")  # never delivered

    def test_agent3_never_sends_twice(self):
        self.go("approve", "approve")
        self.store.update("presentations", {"query_id": QID}, {"status": "draft"})
        agent3.run(self.store, QID)
        self.assertEqual(self.store.select("presentations", query_id=QID)[0]["status"], "draft")

    def test_agent3_refuses_without_test_inboxes(self):
        os.environ["TEST_INBOXES"] = ""
        with self.assertRaises(RunStopped):
            self.go("approve", "approve")

    def test_watch_picks_up_only_untouched_queries(self):
        self.store.insert("queries", {"query_id": "second", "prompt": "another question", "status": "pending"})
        self.assertEqual({q["query_id"] for q in pending_queries(self.store)}, {QID, "second"})
        self.go("approve", "approve")  # runs QID only
        self.assertEqual([q["query_id"] for q in pending_queries(self.store)], ["second"])

    def test_query_status_tracks_the_run(self):
        self.go("approve", "approve")
        self.assertEqual(self.store.select("queries", query_id=QID)[0]["status"], "delivered")

    def test_stopped_run_is_marked_and_not_picked_up_again(self):
        with self.assertRaises(RunStopped):
            self.go(("cancel", ""))
        self.assertEqual(self.store.select("queries", query_id=QID)[0]["status"], "stopped")
        self.assertEqual(pending_queries(self.store), [])

    def test_agent2_writes_a_real_pdf(self):
        self.go("approve", "approve")
        pdf = agent2.pdf_path(QID, 1).read_bytes()
        self.assertTrue(pdf.startswith(b"%PDF"))

    def test_email_goes_only_to_test_inboxes_with_pdf_attached(self):
        msg = agent3.build_email("bot@x.com", ["test@example.com"], "q", [], b"%PDF-1.4", "r.pdf")
        self.assertEqual(msg["To"], "test@example.com")
        self.assertEqual([a.get_filename() for a in msg.iter_attachments()], ["r.pdf"])

    def test_bad_agent1_data_fails_instead_of_moving_forward(self):
        original = agent1.build_kpis
        agent1.build_kpis = lambda records: [{"name": "x", "value": "n/a", "source": "s"}] * 3
        try:
            with self.assertRaises(RunStopped):
                self.go("approve", "approve")
            self.assertEqual(self.store.select("kpis", query_id=QID), [])
        finally:
            agent1.build_kpis = original


if __name__ == "__main__":
    unittest.main()
