"""Shared database helper. Every agent talks to Supabase only through this file.

Two stores with the same four methods (select, insert, update, delete):
  SupabaseStore  the real thing, plain REST, standard library only
  MemoryStore    an in memory copy used by tests and `run_all.py --local`
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class StoreError(Exception):
    pass


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_dotenv(path: Path = ROOT / ".env") -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


class SupabaseStore:
    def __init__(self, url: str, key: str):
        self.base = f"{url.rstrip('/')}/rest/v1"
        self.headers = {"apikey": key, "Content-Type": "application/json"}
        if key.startswith("eyJ"):
            self.headers["Authorization"] = f"Bearer {key}"

    def _call(self, method, table, params=None, body=None, prefer=None):
        query = "?" + urllib.parse.urlencode(params) if params else ""
        data = json.dumps(body).encode() if body is not None else None
        headers = dict(self.headers)
        if prefer:
            headers["Prefer"] = prefer
        req = urllib.request.Request(f"{self.base}/{table}{query}", data=data,
                                     headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else []
        except urllib.error.HTTPError as err:
            detail = err.read().decode(errors="replace")
            raise StoreError(f"{method} {table} failed ({err.code}): {detail}") from None
        except urllib.error.URLError as err:
            raise StoreError(f"Could not reach Supabase: {err.reason}") from None

    @staticmethod
    def _eq(where: dict) -> dict:
        return {k: f"eq.{v}" for k, v in where.items()}

    def select(self, table, **where):
        return self._call("GET", table, {"select": "*", **self._eq(where)})

    def insert(self, table, rows):
        rows = [rows] if isinstance(rows, dict) else rows
        return self._call("POST", table, body=rows, prefer="return=representation")

    def update(self, table, where, values):
        return self._call("PATCH", table, self._eq(where), body=values,
                          prefer="return=representation")

    def delete(self, table, **where):
        self._call("DELETE", table, self._eq(where))


class MemoryStore:
    def __init__(self):
        self.tables: dict[str, list[dict]] = {}

    @staticmethod
    def _match(row, where):
        return all(str(row.get(k)) == str(v) for k, v in where.items())

    def select(self, table, **where):
        return [dict(r) for r in self.tables.get(table, []) if self._match(r, where)]

    def insert(self, table, rows):
        rows = [rows] if isinstance(rows, dict) else rows
        self.tables.setdefault(table, []).extend(dict(r) for r in rows)
        return [dict(r) for r in rows]

    def update(self, table, where, values):
        hit = [r for r in self.tables.get(table, []) if self._match(r, where)]
        for row in hit:
            row.update(values)
        return [dict(r) for r in hit]

    def delete(self, table, **where):
        self.tables[table] = [r for r in self.tables.get(table, []) if not self._match(r, where)]


def connect() -> SupabaseStore:
    load_dotenv()
    url = os.environ.get("SUPABASE_URL", "")
    key = os.environ.get("SUPABASE_SECRET_KEY", "")
    if not url or not key:
        raise SystemExit("Set SUPABASE_URL and SUPABASE_SECRET_KEY in .env (see .env.example), "
                         "or run with --local.")
    return SupabaseStore(url, key)


# ---- helpers every agent and the orchestrator share ------------------------------

def set_run(store, query_id: str, agent: str, status: str, error: str | None = None) -> None:
    """Create or update this agent's agent_runs row. Status values: pending, running,
    awaiting_approval, awaiting_edit, done, failed."""
    values: dict = {"status": status}
    if status == "running":
        values["started_at"] = now()
    if status in ("done", "failed"):
        values["ended_at"] = now()
    if error:
        values["error"] = error
    if not store.update("agent_runs", {"query_id": query_id, "agent": agent}, values):
        store.insert("agent_runs", {"query_id": query_id, "agent": agent, **values})


def get_run(store, query_id: str, agent: str) -> dict | None:
    rows = store.select("agent_runs", query_id=query_id, agent=agent)
    return rows[0] if rows else None


def set_gate(store, query_id: str, gate: int, **values) -> None:
    where = {"query_id": query_id, "gate": gate}
    if not store.update("approvals", where, values):
        store.insert("approvals", {**where, **values})


def get_gate(store, query_id: str, gate: int) -> dict | None:
    rows = store.select("approvals", query_id=query_id, gate=gate)
    return rows[0] if rows else None
