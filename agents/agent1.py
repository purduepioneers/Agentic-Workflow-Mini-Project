"""Agent 1: data extraction. Owner: Neil.

Contract (do not change without telling the team):
  reads   queries (prompt), and the reviewer comment when this is a rerun
  writes  raw_data, kpis, agent_runs (agent_1), approvals gate 1 = awaiting_approval
  stops   after writing. A human approves at Gate 1 before anything else runs.

Raw record shape (Agent 2's chart and the KPIs depend on it, same as scripts/seed.py):
  {"source_url": str,
   "payload": {"country": "Canada", "country_code": "CAN", "source": "OECD ...",
               "indicators": {"2021": {"gdp_growth_pct": 5.3, "unemployment_pct": 7.5,
                                       "inflation_pct": 3.4}, "2022": {...}}}}
A metric missing for a year is simply left out of that year's dict.
"""

from __future__ import annotations

from .db import now, set_gate, set_run

AGENT = "agent_1"
SYNTHETIC = "synthetic placeholder (not real OECD figures)"
METRICS = {"gdp_growth_pct": "GDP growth", "unemployment_pct": "unemployment",
           "inflation_pct": "inflation"}


def fetch(prompt: str, feedback: str | None) -> list[dict]:
    """Placeholder until the OECD fetch is plugged in. Returns synthetic records."""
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
    """KPIs are computed in code from the records, never typed by hand.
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


def validate(records: list[dict], kpis: list[dict]) -> None:
    """No bad data moves forward. Raise to fail the run."""
    if not records:
        raise ValueError("no source records returned")
    for r in records:
        if not r.get("source_url"):
            raise ValueError("a record has no source_url")
        if not r.get("payload", {}).get("indicators"):
            raise ValueError(f"record {r.get('source_url')} has no indicators")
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
        records = fetch(queries[0]["prompt"], feedback)
        kpis = build_kpis(records)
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
