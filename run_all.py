#!/usr/bin/env python3
"""Orchestrator: runs Agent 1, Gate 1, Agent 2, Gate 2, Agent 3 for one query.

  python run_all.py --local --cli --query "Compare G7 GDP growth"   demo, no keys needed
  python run_all.py --cli --query "..."        real Supabase, you type the approvals here
  python run_all.py --query "..."              real Supabase, approvals come from the Vercel
                                               page (this script polls the approvals table)
  python run_all.py --query-id <uuid>          continue an existing query
  python run_all.py --watch                    worker: runs every new query from the Vercel page
                                               (add --cli to approve in this terminal, otherwise
                                               set approvals.status to 'approved' in Supabase)

Rules enforced here: agents talk only through the database, a gate must be approved before
the next agent starts, and 2 rejects at a gate stop the run and report.
"""

from __future__ import annotations

import argparse
import os
import time
import uuid

from agents import agent1, agent2, agent3
from agents.db import MemoryStore, connect, get_gate, get_run, now, set_gate, set_run

MAX_REJECTS = 2
REASONS = ("fix_data", "fix_presentation", "cancel")


class RunStopped(Exception):
    pass


def wait_for_decision(store, query_id, gate, decide, poll, timeout):
    """Return the approvals row once a human approved or rejected this gate."""
    if decide:
        decide(store, query_id, gate)
    waited = 0.0
    while True:
        row = get_gate(store, query_id, gate)
        if row and row["status"] in ("approved", "rejected"):
            return row
        if timeout is not None and waited >= timeout:
            raise RunStopped(f"timed out waiting for Gate {gate}")
        time.sleep(poll)
        waited += poll


def wait_for_edit(store, query_id, finish_edit, poll, timeout):
    """Human edit step after 'fix_presentation'. Ends when agent_2 leaves awaiting_edit."""
    set_run(store, query_id, agent2.AGENT, "awaiting_edit")
    if finish_edit:
        finish_edit(store, query_id)
    waited = 0.0
    while get_run(store, query_id, agent2.AGENT)["status"] == "awaiting_edit":
        if timeout is not None and waited >= timeout:
            raise RunStopped("timed out waiting for the human edit")
        time.sleep(poll)
        waited += poll


def set_query_status(store, query_id, status):
    store.update("queries", {"query_id": query_id}, {"status": status})


def run_pipeline(store, query_id, decide=None, finish_edit=None, poll=5.0, timeout=None):
    """Returns 'delivered' or raises RunStopped with the reason. queries.status goes
    pending -> running -> delivered or stopped, so the worker never picks a query twice."""
    set_query_status(store, query_id, "running")
    try:
        result = _pipeline(store, query_id, decide, finish_edit, poll, timeout)
    except RunStopped:
        set_query_status(store, query_id, "stopped")
        raise
    set_query_status(store, query_id, result)
    return result


def _pipeline(store, query_id, decide, finish_edit, poll, timeout):
    rejects = {1: 0, 2: 0}
    feedback = None
    stage = 1

    def stop(gate, why):
        waiting = agent2.AGENT if gate == 1 else agent3.AGENT  # the agent that was waiting on the gate
        set_run(store, query_id, waiting, "failed", error=f"run stopped at Gate {gate}: {why}")
        raise RunStopped(f"Gate {gate}: {why}")

    def reject(row, gate):
        rejects[gate] += 1
        set_gate(store, query_id, gate, revision_count=rejects[gate])
        reason = row.get("reject_reason") or "fix_data"
        if reason == "cancel":
            stop(gate, "cancelled by reviewer")
        if rejects[gate] >= MAX_REJECTS:
            stop(gate, f"rejected {rejects[gate]} times")
        return reason, row.get("comment")

    while True:
        if stage == 1:
            if not agent1.run(store, query_id, feedback):
                raise RunStopped("Agent 1 failed: " + str(get_run(store, query_id, agent1.AGENT).get("error")))
            set_run(store, query_id, agent2.AGENT, "awaiting_approval")
            row = wait_for_decision(store, query_id, 1, decide, poll, timeout)
            if row["status"] == "approved":
                stage = 2
                feedback = None
            else:
                _, feedback = reject(row, 1)  # any reject at Gate 1 means fix the data
        else:
            if not agent2.run(store, query_id, feedback):
                raise RunStopped("Agent 2 failed: " + str(get_run(store, query_id, agent2.AGENT).get("error")))
            set_run(store, query_id, agent3.AGENT, "awaiting_approval")
            row = wait_for_decision(store, query_id, 2, decide, poll, timeout)
            if row["status"] == "approved":
                break
            reason, comment = reject(row, 2)
            if reason == "fix_data":
                stage, feedback = 1, comment  # back to Agent 1, then Gate 1 again
            else:  # fix_presentation: a human edits first, then Agent 2 reruns
                wait_for_edit(store, query_id, finish_edit, poll, timeout)
                feedback = comment

    if not agent3.run(store, query_id):
        raise RunStopped("Agent 3 failed: " + str(get_run(store, query_id, agent3.AGENT).get("error")))
    return "delivered"


# ---- terminal approvals (--cli) ----------------------------------------------------

def cli_decide(store, query_id, gate):
    label = "KPIs from Agent 1" if gate == 1 else "the presentation from Agent 2"
    print(f"\n=== Gate {gate}: review {label} ===")
    if gate == 1:
        for r in store.select("raw_data", query_id=query_id):
            prop = (r.get("payload") or {}).get("proposal")
            if prop:
                print(f"  Source:   {prop['name']}  {prop['source_url']}")
                print(f"  Why:      {prop['why']}")
                print(f"  License:  {prop['license']}")
                print(f"  Origin:   {prop['provenance']}")
                print(f"  Rows:     {r['payload'].get('rows')}")
                for reason in r["payload"].get("skipped_kpis") or []:
                    print(f"  Skipped KPI: {reason}")
                break
        for k in store.select("kpis", query_id=query_id):
            print(f"  {k['name']}: {k['value']} {k.get('unit', '')}  [{k.get('source', '')}]")
    else:
        pres = sorted(store.select("presentations", query_id=query_id), key=lambda r: r["revision"])
        print(f"  open {agent2.pdf_path(query_id, pres[-1]['revision'])}")
    while True:
        answer = input("approve / reject / cancel > ").strip().lower()
        if answer == "approve":
            set_gate(store, query_id, gate, status="approved", reject_reason=None,
                     reviewer="terminal", decided_at=now())
            return
        if answer == "cancel":
            set_gate(store, query_id, gate, status="rejected", reject_reason="cancel",
                     reviewer="terminal", decided_at=now())
            return
        if answer == "reject":
            options = REASONS[:2] if gate == 2 else REASONS[:1]
            reason = input(f"reason ({' / '.join(options)}) > ").strip()
            if reason in options:
                comment = input("comment for the next attempt > ").strip()
                set_gate(store, query_id, gate, status="rejected", reject_reason=reason, comment=comment,
                         reviewer="terminal", decided_at=now())
                return


def cli_finish_edit(store, query_id):
    input("\nHuman edit step: make your changes, then press Enter when done > ")
    set_run(store, query_id, agent2.AGENT, "pending")


def pending_queries(store):
    """Queries from the Vercel page that the worker has not started (status 'pending')."""
    return store.select("queries", status="pending")


def watch(store, decide, finish_edit, poll):
    """Worker loop: pick up new queries one at a time and run the whole pipeline.
    While a run waits at a gate, later queries wait their turn (fine for a demo)."""
    print("Watching for new queries. Press Ctrl+C to stop.")
    while True:
        for q in pending_queries(store):
            print(f"\nNew query {q['query_id']}: {q['prompt']}")
            try:
                print("Done:", run_pipeline(store, q["query_id"], decide=decide,
                                            finish_edit=finish_edit, poll=poll))
            except RunStopped as stopped:
                print(f"Run stopped. {stopped}")
        time.sleep(poll)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--watch", action="store_true",
                   help="keep running and process every new query from the Vercel page")
    p.add_argument("--query", help="research question; creates a new query")
    p.add_argument("--query-id", help="continue an existing query")
    p.add_argument("--local", action="store_true", help="in memory store, no Supabase needed")
    p.add_argument("--cli", action="store_true", help="type approvals in this terminal")
    p.add_argument("--poll", type=float, default=5.0, help="seconds between approval checks")
    args = p.parse_args()
    if not (args.query or args.query_id or args.watch):
        p.error("give --watch, --query or --query-id")

    if args.local:
        os.environ.setdefault("AGENT1_MODE", "stub")  # offline demo, synthetic data
    store = MemoryStore() if args.local else connect()
    if args.watch:
        try:
            watch(store, cli_decide if args.cli else None,
                  cli_finish_edit if args.cli else None, args.poll)
        except KeyboardInterrupt:
            print("\nStopped.")
        return 0

    query_id = args.query_id or str(uuid.uuid4())
    if args.query:
        store.insert("queries", {"query_id": query_id, "prompt": args.query, "status": "pending"})
    print(f"query_id {query_id}")

    try:
        result = run_pipeline(store, query_id,
                              decide=cli_decide if args.cli else None,
                              finish_edit=cli_finish_edit if args.cli else None,
                              poll=args.poll)
        print(f"\nDone: {result}")
        return 0
    except RunStopped as stopped:
        print(f"\nRun stopped. {stopped}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
