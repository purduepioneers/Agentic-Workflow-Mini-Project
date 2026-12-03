"""Agent 1 in llm mode, with the LLM and the download replaced by stubs. No network, no keys.
Run from the repo root:  python -m unittest discover tests -v"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents import agent1, agent2, llm  # noqa: E402
from agents.db import MemoryStore, get_gate, get_run, set_gate  # noqa: E402
from run_all import run_pipeline  # noqa: E402

QID = "llm-query"
URL = "https://example.org/startup_failures.csv"

SECTORS = ["Fintech", "Health", "Retail", "Fintech", "Health", "Fintech"]
REASONS = ["Ran out of cash", "No market need", "Ran out of cash", "Ran out of cash", "Competition", "No market need"]


def make_csv(rows=40) -> bytes:
    lines = ["Name,Sector,Failure Reason,Funding (USD),Years Active"]
    for i in range(rows):
        lines.append(f"Co{i},{SECTORS[i % 6]},{REASONS[i % 6]},\"${(i + 1) * 1000:,}\",{1 + i % 5}")
    return "\n".join(lines).encode()


PROPOSAL = {"name": "Startup failures", "source_url": URL, "landing_page_url": "https://example.org/page",
            "why": "Counts failures by sector and reason.", "license": "not stated",
            "provenance": "unknown uploader, may be synthetic", "expected_columns": [], "needs_login": False}
SPECS = {"kpis": [
    {"name": "Startups analysed", "op": "row_count"},
    {"name": "Top failure reasons", "op": "top_categories", "column": "Failure Reason", "n": 3},
    {"name": "Share in Fintech", "op": "share_of_value", "column": "Sector", "value": "fintech"},
    {"name": "Median funding", "op": "numeric_stat", "column": "Funding (USD)", "agg": "median"},
    {"name": "Longest lived sector", "op": "group_stat", "group_by": "Sector", "column": "Years Active", "agg": "mean"},
    {"name": "Broken one", "op": "numeric_stat", "column": "No Such Column", "agg": "mean"},
]}


class Agent1LlmTests(unittest.TestCase):
    def setUp(self):
        os.environ["AGENT1_MODE"] = "llm"
        os.environ["TEST_INBOXES"] = "test@example.com"
        os.environ.pop("SMTP_HOST", None)
        self.tmp = tempfile.TemporaryDirectory()
        agent1.DATA = Path(self.tmp.name) / "data"
        agent2.OUT = Path(self.tmp.name) / "out"
        self.store = MemoryStore()
        self.store.insert("queries", {"query_id": QID, "prompt": "One page for startups on why startups fail",
                                      "status": "pending"})
        self.prompts = []
        self.proposals = [dict(PROPOSAL)]
        self.csv = make_csv()
        self.real = (llm.complete, agent1.download)

        def fake_complete(prompt, web_search=False, **_):
            self.prompts.append((prompt, web_search))
            if web_search:
                return "Here you go:\n```json\n" + json.dumps(self.proposals.pop(0)) + "\n```"
            return json.dumps(SPECS)

        llm.complete = fake_complete
        agent1.download = lambda url: self.csv

    def tearDown(self):
        llm.complete, agent1.download = self.real
        os.environ["AGENT1_MODE"] = "stub"
        self.tmp.cleanup()

    def test_extract_json_handles_prose_and_fences(self):
        self.assertEqual(llm.extract_json('text ```json\n{"a": 1}\n``` more'), {"a": 1})
        with self.assertRaises(ValueError):
            llm.extract_json("no json here")

    def test_missing_key_gives_a_clear_error(self):
        os.environ.pop("LLM_API_KEY", None)
        keep = Path(llm.__file__).parent.parent / ".env"
        if keep.exists():
            self.skipTest(".env present, key may load from it")
        for provider in ("anthropic", "openai"):
            os.environ["LLM_PROVIDER"] = provider
            with self.assertRaises(llm.LLMError) as ctx:
                llm.call_llm("hi")
            self.assertIn("LLM_API_KEY", str(ctx.exception))
        os.environ.pop("LLM_PROVIDER", None)

    def test_anthropic_reply_keeps_only_text_blocks_and_continues_a_paused_turn(self):
        import io
        replies = [
            {"stop_reason": "pause_turn", "content": [{"type": "text", "text": "Searching. "},
                                                      {"type": "server_tool_use", "id": "s1", "name": "web_search", "input": {}}]},
            {"stop_reason": "end_turn", "content": [{"type": "web_search_tool_result", "tool_use_id": "s1", "content": []},
                                                    {"type": "text", "text": "{\"ok\": true}"}]},
        ]
        sent = []

        class Resp(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def fake_urlopen(req, timeout=0):
            sent.append((req.headers, json.loads(req.data)))
            return Resp(json.dumps(replies.pop(0)).encode())

        os.environ["LLM_API_KEY"], os.environ["LLM_PROVIDER"] = "k", "anthropic"
        real = llm.urllib.request.urlopen
        llm.urllib.request.urlopen = fake_urlopen
        try:
            text = llm.call_anthropic("find data", web_search=True)
        finally:
            llm.urllib.request.urlopen = real
            os.environ.pop("LLM_API_KEY"); os.environ.pop("LLM_PROVIDER")
        self.assertEqual(llm.extract_json(text), {"ok": True})
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0][1]["model"], "claude-haiku-4-5-20251001")
        self.assertEqual(sent[0][1]["tools"][0]["type"], "web_search_20250305")
        self.assertEqual(sent[1][1]["messages"][1]["role"], "assistant")  # paused turn sent back unchanged

    def test_kpis_come_from_code_not_from_the_model(self):
        columns, rows = agent1.parse_csv(self.csv)
        kpis, chart, skipped = agent1.compute_kpis(SPECS["kpis"], columns, rows, "src")
        by_name = {k["name"]: k["value"] for k in kpis}
        self.assertEqual(by_name["Startups analysed"], 40)
        self.assertAlmostEqual(by_name["Share in Fintech"], 100 * sum(1 for i in range(40) if SECTORS[i % 6] == "Fintech") / 40, 1)
        self.assertEqual(by_name["Median funding"], 20500.0)
        self.assertEqual(len(skipped), 1)  # the spec naming a column that does not exist
        self.assertIn("No Such Column", skipped[0])
        self.assertEqual(chart["labels"][0], "Ran out of cash")
        self.assertEqual(len(chart["labels"]), 3)

    def test_run_writes_source_kpis_and_stops_at_gate_1(self):
        self.assertTrue(agent1.run(self.store, QID))
        raw = self.store.select("raw_data", query_id=QID)
        self.assertEqual(raw[0]["payload"]["proposal"]["name"], "Startup failures")
        self.assertGreaterEqual(len(self.store.select("kpis", query_id=QID)), 3)
        self.assertEqual(get_gate(self.store, QID, 1)["status"], "awaiting_approval")
        self.assertTrue(self.prompts[0][1])       # the search step used web search
        self.assertFalse(self.prompts[1][1])      # the KPI step did not
        self.assertNotIn("Co39", self.prompts[1][0])  # only 5 sample rows reach the model

    def test_login_page_fails_with_the_exact_file_name_then_rerun_uses_the_manual_file(self):
        self.csv = b"<!DOCTYPE html><html><body>Sign in to Kaggle</body></html>"
        self.assertFalse(agent1.run(self.store, QID))
        error = get_run(self.store, QID, "agent_1")["error"]
        self.assertIn("data", error)
        self.assertIn(".csv", error)
        path = agent1.data_path(URL)
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(make_csv())
        self.proposals = []  # a second search would crash: the cached proposal must be reused
        self.assertTrue(agent1.run(self.store, QID))

    def test_reject_comment_reaches_the_search_and_the_old_source_is_avoided(self):
        agent1.run(self.store, QID)
        second = dict(PROPOSAL, name="Other", source_url="https://example.org/other.csv")
        self.proposals = [second]
        self.assertTrue(agent1.run(self.store, QID, feedback="use something with funding amounts"))
        search_prompt = [p for p, web in self.prompts if web][-1]
        self.assertIn("use something with funding amounts", search_prompt)
        self.assertIn(URL, search_prompt)
        self.assertEqual(self.store.select("raw_data", query_id=QID)[0]["payload"]["proposal"]["name"], "Other")

    def test_garbage_from_the_model_fails_visibly(self):
        llm.complete = lambda prompt, web_search=False, **_: "sorry, I cannot do that"
        self.assertFalse(agent1.run(self.store, QID))
        self.assertEqual(get_run(self.store, QID, "agent_1")["status"], "failed")
        self.assertEqual(self.store.select("kpis", query_id=QID), [])

    def test_too_few_kpis_fail_instead_of_moving_forward(self):
        llm_complete = llm.complete
        llm.complete = lambda prompt, web_search=False, **_: (
            llm_complete(prompt, web_search) if web_search else json.dumps({"kpis": [SPECS["kpis"][0]]}))
        self.assertFalse(agent1.run(self.store, QID))
        self.assertIn("at least 3 KPIs", get_run(self.store, QID, "agent_1")["error"])

    def test_whole_pipeline_makes_a_pdf_with_the_chart_and_the_call_to_action(self):
        def decide(store, query_id, gate):
            set_gate(store, query_id, gate, status="approved", reject_reason=None)
        self.assertEqual(run_pipeline(self.store, QID, decide=decide, poll=0, timeout=0), "delivered")
        pdf = agent2.pdf_path(QID, 1).read_bytes()
        self.assertTrue(pdf.startswith(b"%PDF"))

    def test_cta_line_comes_from_taste_md(self):
        self.assertEqual(agent2.cta_from("primary: #112233\ncta: Book a call with Boxsy"), "Book a call with Boxsy")
        self.assertIn("Reply", agent2.cta_from("primary: #112233"))


if __name__ == "__main__":
    unittest.main()
