"""Agent 3: delivery. Owner: Emmanuel.

Contract:
  reads   the latest presentations row and its PDF (only runs after Gate 2 approval)
  writes  agent_runs (agent_3), presentations.status = sent
  rules   test inboxes only (TEST_INBOXES in .env), and it sends ONCE per query.

Gmail setup (test account only): turn on 2 step verification, create an app password at
myaccount.google.com/apppasswords, then in .env:
  SMTP_HOST=smtp.gmail.com
  SMTP_PORT=587
  SMTP_USER=the-test-account@gmail.com
  SMTP_PASSWORD=the 16 character app password
  TEST_INBOXES=you@purdue.edu,another-test@gmail.com
Without SMTP_HOST it does a dry run and prints what it would have sent.
"""

from __future__ import annotations

import os
import smtplib
from email.message import EmailMessage

from .agent2 import pdf_path
from .db import get_run, set_run

AGENT = "agent_3"


def build_email(sender: str, inboxes: list[str], prompt: str, kpis: list[dict],
                pdf: bytes, filename: str) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = f"KPI report: {prompt[:80]}"
    msg["From"] = sender
    msg["To"] = ", ".join(inboxes)
    lines = [f"  {k['name']}: {k['value']} {k.get('unit', '')}".rstrip() for k in kpis[:5]]
    msg.set_content("Hello,\n\nThe KPI report for your question is attached:\n"
                    f"\"{prompt}\"\n\nHighlights:\n" + "\n".join(lines) +
                    "\n\nThe figures were reviewed by a person before sending.\n"
                    "This is a test delivery from the Purdue Pioneers agentic workflow.\n")
    msg.add_attachment(pdf, maintype="application", subtype="pdf", filename=filename)
    return msg


def run(store, query_id: str) -> bool:
    existing = get_run(store, query_id, AGENT)
    if existing and existing.get("status") == "done":
        print("Agent 3: already delivered this query, not sending again.")
        return True

    set_run(store, query_id, AGENT, "running")
    try:
        inboxes = [a.strip() for a in os.environ.get("TEST_INBOXES", "").split(",") if a.strip()]
        if not inboxes:
            raise ValueError("TEST_INBOXES is empty. Delivery only goes to test inboxes.")
        pres = sorted(store.select("presentations", query_id=query_id),
                      key=lambda r: r.get("revision", 0))
        if not pres:
            raise ValueError("no presentation to deliver")
        latest = pres[-1]
        path = pdf_path(query_id, latest["revision"])
        if not path.exists():
            raise ValueError(f"PDF not found at {path}")
        prompt = store.select("queries", query_id=query_id)[0]["prompt"]
        kpis = store.select("kpis", query_id=query_id)
        sender = os.environ.get("SMTP_USER", "workflow@localhost")
        msg = build_email(sender, inboxes, prompt, kpis, path.read_bytes(), f"KPI_report_r{latest['revision']}.pdf")

        if os.environ.get("SMTP_HOST"):
            with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", "587")), timeout=30) as s:
                s.starttls()
                s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
                s.send_message(msg)
            print(f"Agent 3: sent revision {latest['revision']} to {', '.join(inboxes)}")
        else:
            print(f"Agent 3 (dry run, no SMTP_HOST): would send {path.name} to {', '.join(inboxes)}")
    except Exception as err:
        set_run(store, query_id, AGENT, "failed", error=str(err))
        return False

    store.update("presentations", {"query_id": query_id, "revision": latest["revision"]},
                 {"status": "sent"})
    set_run(store, query_id, AGENT, "done")
    return True
