"""Agent 2: KPI presentation. Owner: Soham (with Monish), branding from Arthi's taste.md.

Contract:
  reads   kpis and raw_data for the query (only approved Gate 1 data gets here), taste.md,
          and `notes` from the human edit step when this is a rerun
  writes  out/Purdue_Pioneers_KPI_Report_<date>_<query id first 8>_r<revision>.pdf, presentations (pdf_url, revision, status) (a new revision each
          time), agent_runs (agent_2), approvals gate 2 = awaiting_approval
  stops   after writing. A human approves at Gate 2 before delivery.

taste.md: any line like `primary: #CEB888`, `accent: #000000`, `text: #1A1A1A` sets colours,
`cta: your closing line` sets the call to action at the bottom of the page.
Needs: pip install fpdf2
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from fpdf import FPDF
from fpdf.fonts import FontFace

from .agent1 import METRICS
from .db import ROOT, set_gate, set_run

AGENT = "agent_2"
OUT = ROOT / "out"
DEFAULT_THEME = {"primary": "#CEB888", "accent": "#000000", "text": "#1A1A1A"}  # Purdue gold and black


def theme_from(taste: str) -> dict:
    theme = dict(DEFAULT_THEME)
    for key, value in re.findall(r"(?im)^\s*[-*]?\s*(primary|accent|text)\w*\s*[:=]\s*(#[0-9a-f]{6})", taste):
        theme[key.lower()] = value
    return theme


def rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def safe(text) -> str:
    """Built in PDF fonts are Latin-1 only."""
    return str(text).encode("latin-1", "replace").decode("latin-1")


def chart_series(raw: list[dict]) -> tuple[str, str, dict[str, float]] | None:
    """Returns (title, unit, values by label). New style data carries its own chart spec from Agent 1.
    Older country data (seed.py, stub mode): latest common year of the first metric present."""
    for r in raw:
        chart = (r.get("payload") or {}).get("chart")
        if chart and chart.get("labels"):
            return chart["title"], chart.get("unit", ""), dict(zip(chart["labels"], chart["values"]))
    for metric, label in METRICS.items():
        series = {}
        for r in raw:
            p = r.get("payload") or {}
            years = [y for y, v in (p.get("indicators") or {}).items() if metric in v]
            if years:
                series[p.get("country", "?")] = (max(years), p["indicators"][max(years)][metric])
        if series:
            year = min(y for y, _ in series.values())
            values = {c: v for c, (y, v) in series.items() if y == year} or {c: v for c, (_, v) in series.items()}
            return f"{label[0].upper() + label[1:]} by country, {year}", "%", values
    return None


def cta_from(taste: str) -> str:
    """taste.md line like `cta: Book a call with us` sets the closing line. Arthi owns the wording."""
    found = re.search(r"(?im)^\s*[-*]?\s*cta\s*[:=]\s*(.+?)\s*$", taste)
    return found.group(1) if found else "Want to talk about this? Reply to this email."


def build_pdf(prompt: str, kpis: list[dict], raw: list[dict], notes: str | None,
              theme: dict, query_id: str, revision: int, cta: str = "") -> bytes:
    primary, accent, text = rgb(theme["primary"]), rgb(theme["accent"]), rgb(theme["text"])
    pdf = FPDF()
    pdf.set_auto_page_break(True, margin=18)
    pdf.add_page()

    pdf.set_fill_color(*accent)
    pdf.rect(0, 0, 210, 28, style="F")
    pdf.set_xy(12, 8)
    pdf.set_text_color(*primary)
    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 8, "Purdue Pioneers  |  KPI Report")
    pdf.set_xy(12, 16)
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(255, 255, 255)
    pdf.cell(0, 6, safe(f"{date.today():%B %d, %Y}   Revision {revision}   Query {query_id}"))

    pdf.set_xy(12, 36)
    pdf.set_text_color(*text)
    pdf.set_font("Helvetica", "B", 14)
    pdf.multi_cell(186, 7, safe(prompt), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)

    sources = sorted({k.get("source", "") for k in kpis})
    if any("synthetic" in s.lower() for s in sources):
        pdf.set_fill_color(200, 30, 30)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(186, 8, "SYNTHETIC TEST DATA. NOT REAL FIGURES. DO NOT SHARE AS RESULTS.",
                 fill=True, align="C", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)
        pdf.set_text_color(*text)

    if notes:
        pdf.set_font("Helvetica", "I", 9)
        pdf.multi_cell(186, 5, safe(f"Reviewer edit notes applied: {notes}"), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)

    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 8, "Key indicators", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    pdf.set_draw_color(*primary)
    heading = FontFace(emphasis="BOLD", color=accent, fill_color=primary)
    pdf.set_text_color(*text)
    pdf.set_fill_color(255, 255, 255)
    with pdf.table(col_widths=(140, 46), text_align=("LEFT", "RIGHT"), headings_style=heading,
                   line_height=6, cell_fill_color=(246, 244, 238), cell_fill_mode="ROWS") as table:
        head = table.row()
        head.cell("Indicator")
        head.cell("Value")
        for k in kpis:
            row = table.row()
            row.cell(safe(k["name"]))
            row.cell(safe(f"{k['value']} {k.get('unit', '')}".strip()))
    pdf.ln(4)

    series = chart_series(raw)
    if series:
        title, unit, values = series
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(0, 8, safe(f"{title} ({unit})" if unit else title), new_x="LMARGIN", new_y="NEXT")
        lo, hi = min(0, *values.values()), max(0, *values.values())
        span = (hi - lo) or 1
        left, width, bar_h = 52, 120, 5
        zero = left + (-lo) / span * width
        pdf.set_font("Helvetica", "", 8)
        for label, value in sorted(values.items(), key=lambda kv: kv[1], reverse=True):
            y = pdf.get_y()
            pdf.set_xy(12, y)
            pdf.cell(38, bar_h, safe(label if len(label) <= 30 else label[:29] + "..."), align="R")
            bar = value / span * width
            pdf.set_fill_color(*primary)
            pdf.rect(min(zero, zero + bar), y + 0.5, max(abs(bar), 0.3), bar_h - 1, style="F")
            pdf.set_xy(max(zero, zero + bar) + 1.5, y)
            pdf.cell(20, bar_h, f"{value:g}")
            pdf.set_y(y + bar_h + 1)
        pdf.set_draw_color(*text)
        pdf.line(zero, pdf.get_y() - len(values) * (bar_h + 1), zero, pdf.get_y())
        pdf.ln(4)

    if cta:
        pdf.set_fill_color(*primary)
        pdf.set_text_color(*accent)
        pdf.set_font("Helvetica", "B", 11)
        pdf.multi_cell(186, 9, safe(cta), fill=True, align="C", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)

    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(110, 110, 110)
    pdf.multi_cell(186, 4.5, safe("Sources: " + "; ".join(sources)), new_x="LMARGIN", new_y="NEXT")
    if any((r.get("payload") or {}).get("kind") == "table" for r in raw):
        pdf.multi_cell(186, 4.5, "Data comes from a public dataset found by the workflow. Its origin and "
                       "accuracy were not independently verified.", new_x="LMARGIN", new_y="NEXT")
    pdf.multi_cell(186, 4.5, "Generated by the Purdue Pioneers agentic workflow. Every figure is computed "
                   "in code from the fetched data and was checked by a human at Gate 1.",
                   new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def pdf_name(query_id: str, revision: int, day: date | None = None) -> str:
    return f"Purdue_Pioneers_KPI_Report_{day or date.today():%Y-%m-%d}_{query_id[:8]}_r{revision}.pdf"


def pdf_path(query_id: str, revision: int) -> Path:
    """The report's file. Finds an existing one (any date) so a later lookup still works."""
    found = sorted(OUT.glob(f"Purdue_Pioneers_KPI_Report_*_{query_id[:8]}_r{revision}.pdf"))
    return found[-1] if found else OUT / pdf_name(query_id, revision)


def run(store, query_id: str, notes: str | None = None) -> bool:
    set_run(store, query_id, AGENT, "running")
    try:
        kpis = store.select("kpis", query_id=query_id)
        if not kpis:
            raise ValueError("no KPIs found, Gate 1 data is missing")
        prompt = store.select("queries", query_id=query_id)[0]["prompt"]
        raw = store.select("raw_data", query_id=query_id)
        taste_file = ROOT / "taste.md"
        taste = taste_file.read_text(encoding="utf-8") if taste_file.exists() else ""
        theme = theme_from(taste)
        revision = len(store.select("presentations", query_id=query_id)) + 1
        pdf = build_pdf(prompt, kpis, raw, notes, theme, query_id, revision, cta_from(taste))
    except Exception as err:
        set_run(store, query_id, AGENT, "failed", error=str(err))
        return False

    OUT.mkdir(exist_ok=True)
    path = pdf_path(query_id, revision)
    path.write_bytes(pdf)
    # pdf_url is a local file for now. TODO (team): upload to Supabase Storage and store that URL.
    store.insert("presentations", {"query_id": query_id, "revision": revision,
                                   "status": "draft", "pdf_url": path.resolve().as_uri()})
    set_run(store, query_id, AGENT, "done")
    set_gate(store, query_id, 2, status="awaiting_approval", reject_reason=None, comment=None,
             decided_at=None)
    print(f"Agent 2: wrote {path}")
    return True
