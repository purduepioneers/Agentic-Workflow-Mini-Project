#!/usr/bin/env python3
"""Probe the OECD API (and World Bank as a backup) so Agent 1's fetch() can be written
against the real responses instead of guesses. Standard library only.

Run from the repo root and send the output file:

    python scripts/probe_sources.py > probe.txt

It makes about 10 small requests. OECD rate limits aggressive use, so run it once.
"""

from __future__ import annotations

import csv
import io
import json
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

OECD = "https://sdmx.oecd.org/public/rest"
G7 = ["CAN", "FRA", "DEU", "ITA", "JPN", "GBR", "USA"]
START = "2021"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"

# Topic -> (best guess dataflow, keywords to search the catalogue if the guess is wrong)
TOPICS = {
    "inflation": (("OECD.SDD.TPS", "DSD_PRICES@DF_PRICES_ALL"), ["consumer price"]),
    "unemployment": (("OECD.SDD.TPS", "DSD_LFS@DF_IALFS_UNE_M"), ["unemployment rate"]),
    "gdp_growth": (("OECD.SDD.NAD", "DSD_NAMAIN1@DF_QNA_EXPENDITURE_GROWTH_OECD"),
                   ["gdp growth", "real gdp", "quarterly gdp"]),
}


def get(url: str, accept: str | None = None) -> bytes:
    headers = {"User-Agent": "PurduePioneers-AgenticWorkflow/0.1 (student project)"}
    if accept:
        headers["Accept"] = accept
    req = urllib.request.Request(url, headers=headers)
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                return resp.read()
        except urllib.error.HTTPError as err:
            if err.code == 429 and attempt == 0:
                print("  rate limited, waiting 30s")
                time.sleep(30)
                continue
            raise
    raise RuntimeError("unreachable")


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def english_name(el) -> str:
    names = [c for c in el if local(c.tag) == "Name"]
    for c in names:
        if c.get(XML_LANG) == "en":
            return (c.text or "").strip()
    return (names[0].text or "").strip() if names else ""


def catalogue() -> list[dict]:
    root = ET.fromstring(get(f"{OECD}/dataflow/all"))
    return [{"agency": el.get("agencyID"), "id": el.get("id"), "version": el.get("version"),
             "name": english_name(el)}
            for el in root.iter() if local(el.tag) == "Dataflow"]


def dimensions(agency: str, flow: str, version: str) -> list[str]:
    """Dimension ids in key order (TimeDimension excluded)."""
    for refs in ("children", "all"):
        try:
            root = ET.fromstring(get(f"{OECD}/dataflow/{agency}/{flow}/{version}?references={refs}"))
        except urllib.error.HTTPError:
            continue
        dims = [(int(el.get("position") or 0), el.get("id"))
                for el in root.iter() if local(el.tag) == "Dimension" and el.get("id")]
        if dims:
            return [d for _, d in sorted(dims)]
    return []


def build_key(dims: list[str], countries: list[str]) -> str:
    return ".".join("+".join(countries) if d == "REF_AREA" else "" for d in dims)


def summarise_csv(text: str, dims: list[str]) -> None:
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        print("  no rows")
        return
    header, body = rows[0], rows[1:]
    print(f"  rows: {len(body)}")
    print(f"  columns: {header}")
    for dim in dims + ["TIME_PERIOD", "UNIT_MULT", "OBS_STATUS"]:
        if dim not in header:
            continue
        i = header.index(dim)
        label_i = i + 1 if i + 1 < len(header) and header[i + 1] not in dims else None
        values = {}
        for r in body:
            if i < len(r):
                values.setdefault(r[i], r[label_i] if label_i is not None and label_i < len(r) else "")
        shown = list(values.items())[:15]
        print(f"  {dim} ({len(values)} distinct): " + "; ".join(f"{k}={v}" for k, v in shown))
    print("  sample rows:")
    for r in body[:4]:
        print("   ", r)


def probe_oecd(flows: list[dict]) -> None:
    by_id = {(f["agency"], f["id"]): f for f in flows}
    for topic, ((agency, flow), keywords) in TOPICS.items():
        print(f"\n===== OECD {topic} =====")
        matches = [f for f in flows if any(k in f["name"].lower() for k in keywords)]
        print(f"  catalogue matches for {keywords}:")
        for f in matches[:12]:
            print(f"    {f['agency']},{f['id']},{f['version']}  |  {f['name']}")
        chosen = by_id.get((agency, flow)) or (matches[0] if matches else None)
        if not chosen:
            print("  nothing found, skipping")
            continue
        print(f"  using {chosen['agency']},{chosen['id']},{chosen['version']}  ({chosen['name']})")
        try:
            dims = dimensions(chosen["agency"], chosen["id"], chosen["version"])
            print(f"  dimension order: {dims}")
            if "REF_AREA" not in dims:
                print("  no REF_AREA dimension, skipping data call")
                continue
            key = build_key(dims, G7)
            url = (f"{OECD}/data/{chosen['agency']},{chosen['id']},{chosen['version']}/{key}"
                   f"?startPeriod={START}&dimensionAtObservation=AllDimensions&format=csvfilewithlabels")
            print(f"  data url: {url}")
            summarise_csv(get(url).decode("utf-8-sig", errors="replace"), dims)
        except Exception as err:  # keep going so one bad topic doesn't hide the others
            print(f"  ERROR: {err}")
        time.sleep(2)


def probe_world_bank() -> None:
    print("\n===== World Bank (backup source) =====")
    for code in ["NY.GDP.MKTP.KD.ZG", "SL.UEM.TOTL.ZS", "FP.CPI.TOTL.ZG"]:
        url = (f"https://api.worldbank.org/v2/country/{';'.join(G7)}/indicator/{code}"
               f"?format=json&date={START}:2025&per_page=500")
        try:
            meta, data = json.loads(get(url))
            filled = [d for d in data or [] if d.get("value") is not None]
            years = sorted({d["date"] for d in filled})
            print(f"  {code}: {len(filled)} values, years {years}, e.g. {filled[:1]}")
        except Exception as err:
            print(f"  {code}: ERROR {err}")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # Windows writes cp1252 to files otherwise
    print(f"Python {sys.version.split()[0]}")
    try:
        flows = catalogue()
        print(f"OECD catalogue: {len(flows)} dataflows")
        probe_oecd(flows)
    except Exception as err:
        print(f"OECD catalogue ERROR: {err}")
    probe_world_bank()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
