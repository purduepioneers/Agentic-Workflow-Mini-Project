"""Agent 1: find a dataset and draw KPIs. Owner: Neil.

Contract (do not change without telling the team):
  reads   queries (prompt), and the reviewer comment when this is a rerun
  writes  raw_data, kpis, agent_runs (agent_1), approvals gate 1 = awaiting_approval
  stops   after writing. A human approves at Gate 1 before anything else runs.

How it works (AGENT1_MODE=llm, the default):
  1. SEARCH   the LLM, with web search, proposes ONE public dataset and says why (prompts/agent1_find_dataset.md).
  2. FETCH    code downloads the file. If the link is a login page (Kaggle) the run fails with the exact
              file name to save the CSV under in data/, then you rerun with --query-id.
  3. CHOOSE   the LLM sees only the column names and 5 sample rows and picks KPIs from a short menu of
              operations (prompts/agent1_kpi_spec.md). It never calculates anything.
  4. COMPUTE  code runs those operations on the real rows. Every number comes from code.
  At Gate 1 the human sees the proposed source, why it was chosen, its license and the KPIs. A reject with a
  comment sends Agent 1 back to search again, steered by the comment and avoiding the rejected source.

AGENT1_MODE=stub is the offline demo and test mode. It returns the synthetic G7 table, clearly labelled.

Raw record shape (Agent 2's chart depends on it):
  llm mode: {"source_url": str, "payload": {"kind": "table", "source": "name (url)", "proposal": {...},
              "rows": int, "columns": [...], "chart": {"title": str, "unit": str, "labels": [...], "values": [...]}}}
  stub mode (same as scripts/seed.py): {"source_url": str, "payload": {"country": ..., "country_code": ...,
              "source": ..., "indicators": {"2021": {"gdp_growth_pct": 5.3, ...}}}}
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import statistics
import urllib.error
import urllib.request

from . import llm
from .db import ROOT, now, set_gate, set_run

AGENT = "agent_1"
DATA = ROOT / "data"
MAX_BYTES = 25 * 1024 * 1024
MIN_ROWS = 20
SYNTHETIC = "synthetic placeholder (not real OECD figures)"
METRICS = {"gdp_growth_pct": "GDP growth", "unemployment_pct": "unemployment",
           "inflation_pct": "inflation"}
OPS = ("row_count", "top_categories", "share_of_value", "numeric_stat", "group_stat")
AGGS = {"mean": statistics.fmean, "median": statistics.median, "min": min, "max": max, "sum": sum}


class NeedsManualDownload(ValueError):
    """The proposed link is not a plain CSV (login page, zip, ...). The message says what to do."""


# ---------------------------------------------------------------- stub mode (offline demo and tests)

def fetch(prompt: str, feedback: str | None) -> list[dict]:
    """Offline placeholder. Returns synthetic records, labelled as such."""
    table = {
        ("Canada", "CAN"): [(5.3, 7.5, 3.4), (3.8, 5.3, 6.8), (1.2, 5.4, 3.9), (1.5, 6.4, 2.4), (1.7, 6.6, 2.1)],
        ("France", "FRA"): [(6.4, 7.9, 1.6), (2.5, 7.3, 5.2), (0.9, 7.3, 4.9), (1.1, 7.4, 2.0), (0.9, 7.5, 1.3)],
        ("Germany", "DEU"): [(3.7, 3.6, 3.1), (1.4, 3.1, 6.9), (-0.3, 3.0, 5.9), (-0.2, 3.4, 2.3), (0.3, 3.6, 2.1)],
    }
    records = []
    for (country, code), rows in table.items():
        indicators = {str(year): dict(zip(METRICS, values))
                      for year, values in zip(range(2021, 2026), rows)}
        records.append({"source_url": f"synthetic://placeholder/{code.lower()}",
                        "payload": {"country": country, "country_code": code,
                                    "source": SYNTHETIC, "indicators": indicators}})
    return records


def _avg(values) -> float:
    values = list(values)
    return round(sum(values) / len(values), 2)


def build_kpis(records: list[dict]) -> list[dict]:
    """Stub mode KPIs, computed in code from the records, never typed by hand.
    For each metric: the average in the latest year that every country has, the top country,
    and the change in that average since the first common year."""
    kpis = []
    for metric, label in METRICS.items():
        by_country = {r["payload"]["country"]: {y: v[metric] for y, v in r["payload"]["indicators"].items()
                                                 if metric in v}
                      for r in records}
        by_country = {c: s for c, s in by_country.items() if s}
        if not by_country:
            continue
        common = sorted(set.intersection(*(set(s) for s in by_country.values())))
        if not common:
            continue
        first, last = common[0], common[-1]
        source = records[0]["payload"]["source"]
        latest = {c: s[last] for c, s in by_country.items()}
        top = max(latest, key=latest.get)
        unit = "%"
        kpis.append({"name": f"Average {label}, {last}", "value": _avg(latest.values()),
                     "unit": unit, "source": source})
        kpis.append({"name": f"Highest {label}, {last} ({top})", "value": latest[top],
                     "unit": unit, "source": source})
        if first != last:
            kpis.append({"name": f"Change in average {label}, {first} to {last}",
                         "value": round(_avg(latest.values()) - _avg(s[first] for s in by_country.values()), 2),
                         "unit": "percentage points", "source": source})
    return kpis


# ---------------------------------------------------------------- llm mode: search, fetch, choose, compute

def _clean(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def data_path(url: str):
    slug = re.sub(r"[^A-Za-z0-9]+", "_", re.sub(r"^https?://", "", url)).strip("_")[:90] or "dataset"
    return DATA / f"{slug}.csv"


def proposal_cache(query_id: str):
    return DATA / f"proposal_{query_id}.json"


def propose_source(goal: str, feedback: str | None, avoid: list[str]) -> dict:
    prompt = llm.load_prompt(
        "agent1_find_dataset", goal=goal,
        feedback=(f"A human reviewer rejected the last proposal and wrote: {feedback}\nFollow that comment." if feedback else ""),
        avoid=("Do NOT propose these sources again: " + ", ".join(avoid)) if avoid else "")
    p = llm.ask_json(prompt, web_search=True)
    url = _clean(p.get("source_url"))
    if not re.match(r"^https?://", url):
        raise ValueError(f"the model did not give a usable source_url (got '{url}')")
    for key in ("name", "why"):
        if not _clean(p.get(key)):
            raise ValueError(f"the proposal has no '{key}'")
    return {"name": _clean(p["name"]), "source_url": url,
            "landing_page_url": _clean(p.get("landing_page_url")) or url,
            "why": _clean(p["why"]), "license": _clean(p.get("license")) or "not stated",
            "provenance": _clean(p.get("provenance")) or "unknown",
            "expected_columns": [_clean(c) for c in (p.get("expected_columns") or [])][:30],
            "needs_login": bool(p.get("needs_login"))}


def download(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (PurduePioneers research workflow)"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("the file is bigger than 25 MB, pick a smaller dataset")
    return data


def parse_csv(raw: bytes) -> tuple[list[str], list[dict]]:
    head = raw[:600].lower()
    if b"<html" in head or b"<!doctype html" in head or raw[:2] == b"PK":
        raise ValueError("not a CSV")
    text = raw.decode("utf-8-sig", errors="replace")
    first_line = text.splitlines()[0] if text.strip() else ""
    delimiter = max(",;\t|", key=first_line.count)
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    columns = [_clean(c) for c in (reader.fieldnames or [])]
    rows = [{_clean(k): _clean(v) for k, v in r.items() if k is not None} for r in reader]
    if len(columns) < 2 or len(rows) < MIN_ROWS:
        raise ValueError(f"the file has {len(rows)} rows and {len(columns)} columns, too small to use")
    return columns, rows


def load_table(proposal: dict) -> tuple[list[str], list[dict]]:
    path = data_path(proposal["source_url"])
    shown = path.relative_to(ROOT) if path.is_relative_to(ROOT) else path
    manual = (f"Save the CSV as {shown} and rerun with --query-id. "
              f"Dataset page: {proposal['landing_page_url']}")
    if path.exists():
        return parse_csv(path.read_bytes())
    try:
        raw = download(proposal["source_url"])
    except (urllib.error.URLError, TimeoutError, OSError) as err:
        raise NeedsManualDownload(f"Could not download {proposal['source_url']} ({err}). {manual}") from None
    try:
        columns, rows = parse_csv(raw)
    except ValueError as err:
        if str(err) == "not a CSV":
            raise NeedsManualDownload(f"{proposal['source_url']} is a web page or an archive, not a CSV file. {manual}") from None
        raise
    DATA.mkdir(exist_ok=True)
    path.write_bytes(raw)
    return columns, rows


def propose_kpis(goal: str, name: str, columns: list[str], rows: list[dict]) -> list[dict]:
    sample = "\n".join(json.dumps(r, ensure_ascii=False)[:500] for r in rows[:5])
    prompt = llm.load_prompt("agent1_kpi_spec", goal=goal, name=name, n_rows=str(len(rows)),
                             columns="\n".join(f"- {c}" for c in columns), sample=sample)
    specs = llm.ask_json(prompt).get("kpis")
    if not isinstance(specs, list) or not specs:
        raise ValueError("the model returned no KPI list")
    return [s for s in specs if isinstance(s, dict)][:8]


def _number(text: str) -> float | None:
    cleaned = re.sub(r"[,$%\s]", "", text)
    try:
        return float(cleaned)
    except ValueError:
        return None


def _column(spec: dict, key: str, columns: list[str]) -> str | None:
    wanted = _clean(spec.get(key)).lower()
    return next((c for c in columns if c.lower() == wanted), None) if wanted else None


def compute_kpis(specs: list[dict], columns: list[str], rows: list[dict], source: str) -> tuple[list[dict], dict | None, list[str]]:
    """Run the chosen operations on the real rows. Returns (kpis, chart, skipped reasons).
    A spec that names a missing column or an unknown operation is skipped, never guessed."""
    kpis, chart, skipped = [], None, []

    def add(name, value, unit):
        kpis.append({"name": name, "value": round(float(value), 2), "unit": unit, "source": source})

    for spec in specs:
        label, op = _clean(spec.get("name")) or "KPI", _clean(spec.get("op"))
        try:
            if op not in OPS:
                raise ValueError(f"unknown operation '{op}'")
            if op == "row_count":
                add(label, len(rows), "rows")
                continue
            col = _column(spec, "column", columns)
            if not col:
                raise ValueError(f"column '{spec.get('column')}' does not exist")
            values = [r.get(col, "") for r in rows if r.get(col, "")]
            if not values:
                raise ValueError(f"column '{col}' is empty")
            if op == "top_categories":
                n = max(1, min(5, int(spec.get("n") or 3)))
                counts: dict[str, int] = {}
                for v in values:
                    counts[v] = counts.get(v, 0) + 1
                top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:n]
                for cat, count in top:
                    add(f"{label}: {cat}", 100 * count / len(values), "% of rows")
                if chart is None:
                    chart = {"title": label, "unit": "% of rows", "labels": [c for c, _ in top],
                             "values": [round(100 * k / len(values), 2) for _, k in top]}
            elif op == "share_of_value":
                target = _clean(spec.get("value")).lower()
                if not target:
                    raise ValueError("no value given")
                add(label, 100 * sum(v.lower() == target for v in values) / len(values), "% of rows")
            elif op == "numeric_stat":
                agg = _clean(spec.get("agg")).lower()
                nums = [n for n in map(_number, values) if n is not None]
                if agg not in AGGS or len(nums) < max(MIN_ROWS // 2, len(values) // 2):
                    raise ValueError(f"'{col}' is not numeric enough for '{agg}'")
                add(label, AGGS[agg](nums), "")
            elif op == "group_stat":
                group, agg = _column(spec, "group_by", columns), _clean(spec.get("agg")).lower()
                if not group or agg not in ("mean", "median", "sum"):
                    raise ValueError("needs a valid group_by column and agg of mean, median or sum")
                buckets: dict[str, list[float]] = {}
                for r in rows:
                    n = _number(r.get(col, ""))
                    if n is not None and r.get(group, ""):
                        buckets.setdefault(r[group], []).append(n)
                buckets = {g: v for g, v in buckets.items() if len(v) >= 3}
                if not buckets:
                    raise ValueError(f"no group of '{group}' has 3 numeric values in '{col}'")
                best = max(buckets, key=lambda g: AGGS[agg](buckets[g]))
                add(f"{label} ({best})", AGGS[agg](buckets[best]), "")
        except ValueError as err:
            skipped.append(f"{label}: {err}")
    return kpis, chart, skipped


def discover(store, query_id: str, goal: str, feedback: str | None) -> tuple[list[dict], list[dict]]:
    cache = proposal_cache(query_id)
    if feedback is None and cache.exists():  # rerun after a manual download: keep the same source
        proposal = json.loads(cache.read_text(encoding="utf-8"))
    else:
        avoid = [r["source_url"] for r in store.select("raw_data", query_id=query_id) if r.get("source_url")]
        if feedback is not None and cache.exists():
            avoid.append(json.loads(cache.read_text(encoding="utf-8"))["source_url"])
        proposal = propose_source(goal, feedback, sorted(set(avoid)))
        DATA.mkdir(exist_ok=True)
        cache.write_text(json.dumps(proposal, indent=2), encoding="utf-8")

    columns, rows = load_table(proposal)
    specs = propose_kpis(goal, proposal["name"], columns, rows)
    source = f"{proposal['name']} ({proposal['source_url']})"
    kpis, chart, skipped = compute_kpis(specs, columns, rows, source)
    payload = {"kind": "table", "source": source, "proposal": proposal, "rows": len(rows),
               "columns": columns, "chart": chart, "skipped_kpis": skipped}
    return [{"source_url": proposal["source_url"], "payload": payload}], kpis


# ---------------------------------------------------------------- shared

def validate(records: list[dict], kpis: list[dict]) -> None:
    """No bad data moves forward. Raise to fail the run."""
    if not records:
        raise ValueError("no source records returned")
    for r in records:
        if not r.get("source_url"):
            raise ValueError("a record has no source_url")
        p = r.get("payload", {})
        if not (p.get("indicators") or p.get("kind") == "table"):
            raise ValueError(f"record {r.get('source_url')} has no data")
    if len(kpis) < 3:
        raise ValueError(f"need at least 3 KPIs, got {len(kpis)}")
    for k in kpis:
        if not isinstance(k["value"], (int, float)) or not k.get("source"):
            raise ValueError(f"KPI '{k.get('name')}' has no numeric value or no source")


def run(store, query_id: str, feedback: str | None = None) -> bool:
    set_run(store, query_id, AGENT, "running")
    try:
        queries = store.select("queries", query_id=query_id)
        if not queries:
            raise ValueError(f"query {query_id} not found")
        if os.environ.get("AGENT1_MODE", "llm").lower() == "stub":
            records = fetch(queries[0]["prompt"], feedback)
            kpis = build_kpis(records)
        else:
            records, kpis = discover(store, query_id, queries[0]["prompt"], feedback)
        validate(records, kpis)
    except Exception as err:  # the run fails visibly instead of passing bad data on
        set_run(store, query_id, AGENT, "failed", error=str(err))
        return False

    # A rerun replaces the previous attempt's rows (no attempt column yet, see README).
    store.delete("raw_data", query_id=query_id)
    store.delete("kpis", query_id=query_id)
    store.insert("raw_data", [{"query_id": query_id, "source_url": r["source_url"],
                               "payload": r["payload"], "fetched_at": now()} for r in records])
    store.insert("kpis", [{"query_id": query_id, **k} for k in kpis])
    set_run(store, query_id, AGENT, "done")
    set_gate(store, query_id, 1, status="awaiting_approval", reject_reason=None, comment=None,
             decided_at=None)
    return True
