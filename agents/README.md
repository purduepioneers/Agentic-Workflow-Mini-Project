# Agents skeleton

A runnable pipeline: Agent 1, Gate 1, Agent 2, Gate 2, Agent 3. Each agent is one file with a
contract in its docstring. The agents are stubs today. They already read and write Supabase,
validate, set statuses and stop at gates. Each owner replaces the marked TODO.

| File | Owner | What to replace |
|---|---|---|
| `agents/agent1.py` | Neil | Finds a dataset with the LLM and web search, downloads it, computes KPIs in code. Prompts are in `prompts/` and are yours to edit |
| `agents/llm.py` | Rubs | LLM client (Anthropic by default, OpenAI optional). Key and model come from `.env` |
| `agents/agent2.py` | Soham, Monish | PDF works. Arthi's `taste.md` sets colours (`primary: #CEB888`, `accent:`, `text:`) |
| `agents/agent3.py` | Emmanuel | Works. Needs the Gmail test account and app password in `.env` |
| `agents/db.py` | Rubs | Shared helper. Change it only through a PR everyone sees |
| `run_all.py` | Rubs | The orchestrator and the gate rules |

## Run it

```bash
pip install -r requirements.txt                                       # once (fpdf2 for the PDF)
python -m unittest discover tests -v                                  # 14 tests, no keys
python run_all.py --local --cli --query "Compare G7 GDP growth"       # demo, no keys
python run_all.py --cli --query "Compare G7 GDP growth"               # real Supabase, approve in terminal
python run_all.py --watch                                             # worker: runs every query submitted on the Vercel page
```

With `--watch`, approve a gate by setting that query's row in the `approvals` table to `approved`
(or `rejected` plus a `reject_reason`) in the Supabase Table Editor, or add `--cli` to approve in the
terminal. The Vercel page has no approve button yet.

Real Supabase needs `SUPABASE_URL` and `SUPABASE_SECRET_KEY` in `.env`. For delivery set
`TEST_INBOXES` (and `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` to really send).
Without SMTP settings Agent 3 prints a dry run. PDFs land in `out/` (git ignored).

## Agent 1 in llm mode

1. SEARCH: the LLM, with web search, proposes one public dataset and why (`prompts/agent1_find_dataset.md`).
2. FETCH: code downloads it. If the link is a login page (Kaggle), the run fails and prints the exact
   file name to save the CSV under in `data/`. Save it there and rerun with `--query-id <id>`.
3. CHOOSE: the LLM sees column names and 5 sample rows and picks KPIs from a short menu (`prompts/agent1_kpi_spec.md`).
4. COMPUTE: code runs those operations on the real rows. The LLM never calculates a number.
At Gate 1 you see the source, the reason, the license and the KPIs. A reject comment steers the next search.

Needs `LLM_API_KEY` in `.env` (optional `LLM_PROVIDER`, `LLM_MODEL`). Default model: Claude Haiku 4.5. The Anthropic organization must have web search enabled in the Console. `AGENT1_MODE=stub` (or `--local`) is the offline demo
with synthetic G7 data. The `data/` folder is git ignored: the dataset license may not allow redistribution.

## Rules the code enforces

- Agents talk only through the database. Nobody calls another agent directly.
- Agent 1 validates before writing. Bad data fails the run, it does not move forward.
- A gate must be approved before the next agent starts.
- Reject reasons: `fix_data` (back to Agent 1), `fix_presentation` (human edit step, then
  Agent 2 reruns), `cancel`. Gate 1 treats any reject as `fix_data`.
- 2 rejects at a gate stop the run and mark the waiting agent `failed` with the reason.
- Agent 3 sends once per query and only to `TEST_INBOXES`.

## Database

The live schema had `query_id` as a bigint in every table except `queries` (a uuid), so no row
could be linked to its query. `db/schema_fix.sql` fixes that and the other mismatches. Run it once
in the Supabase SQL Editor. It empties the child tables (test rows only) and keeps `queries`.
`db/schema.sql` is the resulting schema for reference.

Columns the code uses:
- `queries`: query_id (uuid), prompt, status (pending, running, delivered, stopped)
- `raw_data`: query_id, source_url, payload (json), fetched_at
- `kpis`: query_id, name, value (numeric), unit, source
- `agent_runs`: query_id, agent (agent_1, agent_2, agent_3), status, error, started_at, ended_at
- `approvals`: query_id, gate, status, reject_reason, comment, revision_count, reviewer, decided_at
- `presentations`: query_id, revision, status, pdf_url (a local file for now)

## Known limitations

- A rerun replaces the previous attempt's rows. Keeping history needs an `attempt` column.
- `pdf_url` points at a file on the machine running the worker. Supabase Storage is the next step.
- The LLM calls are untested against the live API until someone runs them with a real key. Expect a fix cycle.
- Agent 1 reads CSV only. Archives, Excel files and login pages need the manual download step.
- Stub mode KPIs are labelled synthetic and must not appear as real data.
