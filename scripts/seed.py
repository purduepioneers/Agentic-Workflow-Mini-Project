#!/usr/bin/env python3
"""Load one synthetic query into Supabase so Agent 2, the KPI work and the
Vercel page can be built and tested before Agent 1 is finished.

Run from the repo root:

    python scripts/seed.py             replace the seed query's rows with fresh ones
    python scripts/seed.py --dry-run   print what would be written, touch nothing
    python scripts/seed.py --delete    remove the seed query's rows and stop

It needs SUPABASE_URL and SUPABASE_SECRET_KEY, either exported in your shell
or in a .env file at the repo root (.env is git ignored, never commit it).

Every number here is SYNTHETIC. The rows are shaped like OECD country
indicators so the KPI and chart code gets realistic input, but they are not
real figures and must never appear in a deliverable as real data.

Only the Python standard library is used, so there is nothing to install.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

# A fixed ID so every run replaces the same rows instead of piling up copies.
# It is a valid v4 UUID, so the Vercel page can open it with ?queryId=...
SEED_QUERY_ID = "5eed0000-0000-4000-8000-000000000001"
SEED_PROMPT = "Compare GDP growth, unemployment and inflation across the G7 from 2021 to 2025"
SOURCE_LABEL = "synthetic seed data (not real OECD figures)"

COUNTRIES = ["Canada", "France", "Germany", "Italy", "Japan", "United Kingdom", "United States"]
YEARS = [2021, 2022, 2023, 2024, 2025]

# Children first, so deletes never trip a foreign key back to queries.
CHILD_TABLES = ["approvals", "meetings", "presentations", "agent_runs", "kpis", "raw_data"]
OPTIONAL_TABLES = {"approvals", "meetings", "presentations", "agent_runs"}


class TableMissing(Exception):
    """The table does not exist (yet) in the Supabase project."""


class SupabaseError(Exception):
    pass


# ---------------------------------------------------------------- config

def load_dotenv(path: Path) -> None:
    """Read KEY=VALUE lines from .env without overriding real env vars."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def read_config() -> tuple[str, str]:
    repo_root = Path(__file__).resolve().parent.parent
    load_dotenv(repo_root / ".env")
    url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    key = os.environ.get("SUPABASE_SECRET_KEY", "")
    problems = []
    local = url.startswith(("http://127.0.0.1", "http://localhost"))  # local Supabase CLI
    if not (url.startswith("https://") or local):
        problems.append("SUPABASE_URL is missing or does not start with https://")
    if not (key.startswith("sb_secret_") or key.startswith("eyJ")):
        problems.append(
            "SUPABASE_SECRET_KEY is missing. Use the secret key (sb_secret_...) from "
            "Project Settings > API Keys, not the publishable or anon key."
        )
    if problems:
        sys.exit("Config error:\n  " + "\n  ".join(problems))
    return url, key


# ---------------------------------------------------------------- HTTP

class Supabase:
    def __init__(self, url: str, key: str):
        self.base = f"{url}/rest/v1"
        self.headers = {"apikey": key, "Content-Type": "application/json"}
        if key.startswith("eyJ"):  # legacy service_role JWT key
            self.headers["Authorization"] = f"Bearer {key}"

    def _call(self, method: str, table: str, params: dict | None = None,
              body: object = None, prefer: str | None = None):
        query = "?" + urllib.parse.urlencode(params) if params else ""
        data = json.dumps(body).encode() if body is not None else None
        headers = dict(self.headers)
        if prefer:
            headers["Prefer"] = prefer
        req = urllib.request.Request(f"{self.base}/{table}{query}", data=data,
                                     headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as err:
            raw = err.read().decode(errors="replace")
            try:
                detail = json.loads(raw)
            except ValueError:
                detail = {"message": raw}
            code = detail.get("code", "")
            msg = detail.get("message", raw)
            if code in ("PGRST205", "42P01") or (err.code == 404 and not code):
                raise TableMissing(table) from None
            hint = {
                "PGRST204": "a column in this script does not exist in the table. "
                            "Rename it here or add it to the schema.",
                "23502": "the table has a required column this script does not fill. "
                         "Give it a default or add it here.",
                "42501": "the key cannot write to this table. Check you used the SECRET key.",
                "22P02": "a value has the wrong type for its column (for example text into a number).",
            }.get(code, "")
            if err.code == 401:
                hint = "the key was rejected. Check SUPABASE_SECRET_KEY."
            raise SupabaseError(
                f"{method} {table} failed ({err.code} {code}): {msg}"
                + (f"\n  Likely cause: {hint}" if hint else "")
            ) from None
        except urllib.error.URLError as err:
            raise SupabaseError(f"Could not reach Supabase: {err.reason}") from None

    def delete_query(self, table: str, query_id: str) -> None:
        self._call("DELETE", table, {"query_id": f"eq.{query_id}"})

    def insert(self, table: str, rows: list[dict]) -> int:
        result = self._call("POST", table, body=rows, prefer="return=representation")
        return len(result or [])


# ---------------------------------------------------------------- data

def build_rows() -> dict[str, list[dict]]:
    rng = random.Random(42)  # fixed seed, so the numbers are identical on every run
    now = datetime.now(timezone.utc)

    raw_data = []
    for country in COUNTRIES:
        growth, unemp, infl = rng.uniform(0.5, 2.5), rng.uniform(3.0, 9.0), rng.uniform(1.0, 3.0)
        series = {}
        for i, year in enumerate(YEARS):
            # Rough post 2020 shape: strong rebound, inflation spike in 2022, then cooling.
            series[str(year)] = {
                "gdp_growth_pct": round(growth + [3.5, 1.0, -0.3, 0.0, 0.2][i] + rng.uniform(-0.4, 0.4), 2),
                "unemployment_pct": round(unemp + [0.8, 0.0, -0.3, -0.2, -0.1][i] + rng.uniform(-0.2, 0.2), 2),
                "inflation_pct": round(infl + [1.5, 5.0, 2.5, 0.8, 0.3][i] + rng.uniform(-0.3, 0.3), 2),
            }
        raw_data.append({
            "query_id": SEED_QUERY_ID,
            "source_url": f"synthetic://seed/{country.lower().replace(' ', '-')}",
            "payload": {"country": country, "source": SOURCE_LABEL, "indicators": series},
            "fetched_at": now.isoformat(),
        })

    # KPIs are computed from the raw rows above, so kpis.py can be checked against them.
    latest = {r["payload"]["country"]: r["payload"]["indicators"]["2025"] for r in raw_data}
    first = {r["payload"]["country"]: r["payload"]["indicators"]["2021"] for r in raw_data}

    def avg(values):
        values = list(values)
        return round(sum(values) / len(values), 2)

    top = max(latest, key=lambda c: latest[c]["gdp_growth_pct"])
    kpi_specs = [
        ("G7 average GDP growth, 2025", avg(v["gdp_growth_pct"] for v in latest.values()), "%"),
        (f"Highest GDP growth, 2025 ({top})", latest[top]["gdp_growth_pct"], "%"),
        ("G7 average unemployment, 2025", avg(v["unemployment_pct"] for v in latest.values()), "%"),
        ("G7 average inflation, 2025", avg(v["inflation_pct"] for v in latest.values()), "%"),
        ("Change in G7 average inflation, 2021 to 2025",
         round(avg(v["inflation_pct"] for v in latest.values())
               - avg(v["inflation_pct"] for v in first.values()), 2), "percentage points"),
        ("G7 countries with GDP growth above 2%, 2025",
         sum(1 for v in latest.values() if v["gdp_growth_pct"] > 2), "countries"),
    ]
    kpis = [{"query_id": SEED_QUERY_ID, "name": n, "value": v, "unit": u, "source": SOURCE_LABEL}
            for n, v, u in kpi_specs]

    # The run is paused at Gate 1: Agent 1 is done and waiting for a person.
    agent_runs = [
        {"query_id": SEED_QUERY_ID, "agent": "agent_1", "status": "done",
         "started_at": (now - timedelta(minutes=3)).isoformat(), "ended_at": now.isoformat()},
        {"query_id": SEED_QUERY_ID, "agent": "agent_2", "status": "awaiting_approval",
         "started_at": None, "ended_at": None},
    ]
    approvals = [{"query_id": SEED_QUERY_ID, "gate": 1, "status": "awaiting_approval"}]

    return {
        "queries": [{"query_id": SEED_QUERY_ID, "prompt": SEED_PROMPT, "status": "awaiting_approval"}],
        "raw_data": raw_data,
        "kpis": kpis,
        "agent_runs": agent_runs,
        "approvals": approvals,
    }


# ---------------------------------------------------------------- main

def delete_seed(db: Supabase) -> None:
    for table in CHILD_TABLES + ["queries"]:
        try:
            db.delete_query(table, SEED_QUERY_ID)
        except TableMissing:
            pass  # a table that does not exist yet has nothing to clean up


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="print rows, write nothing")
    parser.add_argument("--delete", action="store_true", help="remove the seed rows and stop")
    args = parser.parse_args()

    rows = build_rows()
    if args.dry_run:
        print(json.dumps(rows, indent=2))
        return 0

    db = Supabase(*read_config())
    try:
        delete_seed(db)
        if args.delete:
            print(f"Removed seed query {SEED_QUERY_ID} and its rows.")
            return 0

        for table in ["queries", "raw_data", "kpis", "agent_runs", "approvals"]:
            try:
                count = db.insert(table, rows[table])
                print(f"  {table:<11} {count} row(s)")
            except TableMissing:
                if table in OPTIONAL_TABLES:
                    print(f"  {table:<11} skipped, table does not exist yet")
                else:
                    raise SupabaseError(
                        f"Table '{table}' does not exist. Create it from the state model first."
                    ) from None
    except SupabaseError as err:
        print(f"\nSeed failed. {err}", file=sys.stderr)
        print("Fix the issue and run it again. The script clears this query's rows "
              "first, so a partial seed is safe to redo.", file=sys.stderr)
        return 1

    print(f"\nSeeded query {SEED_QUERY_ID}")
    print(f'  "{SEED_PROMPT}"')
    print("Open the Vercel page with ?queryId=" + SEED_QUERY_ID + " to see it paused at Gate 1.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
