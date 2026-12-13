"""Build the static demo page for FieldBrief into site/.

Reads committed docs/site_results.json, evals/baseline_*.json and docs/dashboard.png.
Standard library only. Every number on the page is synthetic-data output.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from site_lib import chart_card, code, fig_img, flow, hbar, page, section, stats, table, write_site  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
R = json.loads((ROOT / "docs/site_results.json").read_text())
MOCK = json.loads((ROOT / "evals/baseline_mock.json").read_text())["metrics"]
OLL = json.loads((ROOT / "evals/baseline_ollama.json").read_text())["metrics"]
assert R["synthetic"] is True
det, ing, ret, gr = R["detection"], R["ingest"], R["retrieval"], R["llm_guardrails"]

hero = stats(
    [
        (f"{det['detected']} / {det['planted_incidents']}", "planted incidents detected"),
        (f"{ret['section_aware']['recall@1']:.3f}", "recall@1, section-aware SOP chunks"),
        (f"{OLL['diagnosis_accuracy']:.0%}", "diagnosis accuracy, local 3B model"),
        (f"{gr['wrong_v2_escalated']} of {gr['wrong_v2_diagnoses']}", "wrong model answers escalated to a human"),
    ]
)

arch = flow(
    nodes={
        "gen": ("Seeded generator", "messy exports, 20 planted incidents", 0, 0),
        "ing": ("Ingest + clean", "provenance on every row, quarantine", 1, 0),
        "det": ("Anomaly detection", "rolling robust z + flatline rule", 2, 0),
        "sop": ("SOP retrieval", "section chunks + TF-IDF", 0, 1),
        "agent": ("Triage agent", "5 allowlisted read tools", 1, 1),
        "q": ("Approval queue", "a human approves every write", 2, 1),
        "ev": ("Evals", "20 golden cases, CI regression gate", 1, 2),
    },
    edges=[
        ("gen", "ing", None),
        ("ing", "det", None),
        ("det", "agent", None),
        ("sop", "agent", None),
        ("agent", "q", None),
        ("agent", "ev", None),
    ],
    mobile_order=["gen", "ing", "det", "sop", "agent", "q", "ev"],
)

recall_svg = hbar(
    [
        ("fixed windows", ret["fixed"]["recall@1"], "#e0707a"),
        ("section-aware", ret["section_aware"]["recall@1"], "#6d9bff"),
    ],
    vmax=1.0,
    title="Retrieval recall at 1",
    fmt="{:.3f}",
)
diag_svg = hbar(
    [
        ("prompt v1", 0.45, "#e0707a"),
        ("prompt v2", OLL["diagnosis_accuracy"], "#6d9bff"),
    ],
    vmax=1.0,
    title="Diagnosis accuracy, llama3.2:3b",
    fmt="{:.2f}",
)

ret_tbl = table(
    ["Chunking", "recall@1", "recall@3", "MRR"],
    [
        ["fixed 280-char windows", f"{ret['fixed']['recall@1']:.3f}", f"{ret['fixed']['recall@3']:.3f}", f"{ret['fixed']['mrr']:.3f}"],
        ["<strong>section-aware</strong>", f"{ret['section_aware']['recall@1']:.3f}", f"{ret['section_aware']['recall@3']:.3f}", f"{ret['section_aware']['mrr']:.3f}"],
    ],
    numeric=(1, 2, 3),
)
llm_tbl = table(
    ["Metric (local llama3.2:3b, 20 golden cases)", "prompt v1", "prompt v2"],
    [
        ["diagnosis accuracy", "45.0%", "<strong>60.0%</strong>"],
        ["diagnosis macro F1", "34.4%", "<strong>57.1%</strong>"],
        ["citation support", "65.0%", "<strong>80.0%</strong>"],
        ["cases citing a chunk that was never retrieved", "10%", "<strong>0%</strong>"],
        ["tool-call accuracy", "100%", "100%"],
    ],
    numeric=(1, 2),
)
ing_tbl = table(
    ["Ingest and cleaning", "Result"],
    [
        ["Sensor rows loaded", f"{ing['sensor_rows_loaded']:,}, {ing['rows_missing_provenance']} missing provenance"],
        ["Rows quarantined with a reason", f"{ing['quarantined']} ({ing['quarantine_bad_value']} bad values, {ing['quarantine_missing_timestamp']} missing timestamps)"],
        ["Cross-source duplicates resolved", f"{ing['cross_source_duplicates_resolved']}"],
        ["kPa readings converted to psi", f"{ing['kpa_to_psi_conversions']:,}"],
        ["Work orders with asset ID inferred from coordinates", f"{ing['work_orders_asset_inferred']}"],
    ],
)

sample = """--- DRAFT work-order UPDATE (WO-24004) ---
asset: PRV-13  priority: P1  diagnosis: main_break (confidence 0.85)
title: Main Break suspected at Cedar Ln PRV Vault
  - Dispatch distribution crew to the zone; notify on-call supervisor
  - Isolate the segment using the nearest valves
citations: SOP-101#2, SOP-101#3, SOP-103#3
SOP CONFLICT: min pressure 37.74 psi is between SOP thresholds:
  SOP-101 35 psi/15 min vs SOP-103 40 psi/10 min
ESCALATE: SOP conflict applies"""

body = section("plain", "In plain language", "<p>A water utility receives a constant stream of sensor readings and thick maintenance manuals, and staff need to know quickly which problems are real and what to do first. This demo reads the sensor data, finds problems, looks up the matching procedure in the manuals, and drafts a short brief that cites its sources, while a person must approve every action. On a fictional utility with 20 planted problems it found all 20; a small AI model running locally diagnosed 60% of them correctly, and the system sent all 8 of its wrong answers to a human. It shows how an AI tool can be useful and still safe to hand to operations staff.</p>")
body += section(
    "results",
    "What a run produced",
    hero
    + '<p class="sub" style="margin-top:14px">Riverbend Water is fictional. A seeded generator creates every input and plants 20 known incidents, '
    f"so detection can be scored. Seed {R['seed']}. The numbers below are copied from a run of this repo; none come from a real customer.</p>"
    + fig_img(
        "img/dashboard.png",
        "FieldBrief status dashboard: alerts, incident groups, drafts pending approval and a map of alert counts by asset (synthetic data)",
        "Status dashboard after <code>make demo</code>.",
    ),
    synthetic=True,
)
body += section(
    "how",
    "How it works",
    arch
    + "<p>Raw exports stay read only. Every cleaned row keeps its source file, row number and content hash. The agent reads through five allowlisted tools "
    "and drafts work-order updates. The one write tool refuses to run without a named human approval, and non-interactive runs auto-deny and leave the draft pending.</p>",
    sub="One engagement from discovery to handoff, with software that never dispatches crews or writes on its own.",
)
body += section(
    "data",
    "Data and detection",
    f"<p>All {det['planted_incidents']} planted incidents were detected. The detector raised {det['alerts']} alerts in {det['incident_groups']} incident groups; "
    "recovery alerts are not triaged.</p>" + ing_tbl,
    synthetic=True,
)
body += section(
    "retrieval",
    "SOP retrieval: section-aware vs fixed chunking",
    chart_card("recall@1, 14 labeled queries", recall_svg, "A hit counts only if it comes from the labeled SOP and contains the answer phrase.")
    + ret_tbl,
    synthetic=True,
)
body += section(
    "agent",
    "Agent with a local model, and the guardrails",
    chart_card("Diagnosis accuracy, one variable changed (the prompt)", diag_svg)
    + llm_tbl
    + f"<p><strong>The guardrails caught every wrong answer.</strong> All {gr['wrong_v2_diagnoses']} wrong v2 diagnoses were escalated to a human, "
    f"and none of the {gr['correct_v2_diagnoses']} correct ones were. A 20-case golden set is small, so one case is 5 points.</p>"
    f"<p>Mock mode (the deterministic rules engine) scores {MOCK['diagnosis_accuracy']:.0%} <strong>by construction</strong>: it was written against the same generator that made the data. "
    "It proves the harness works. It says nothing about model quality, so the model numbers above are the ones to judge the agent by.</p>",
    synthetic=True,
)
body += section(
    "sample",
    "A draft brief from the approval queue",
    "<p>Mock-mode output from <code>make demo</code>. The draft cites the SOP sections it used and flags that two SOPs disagree for this pressure range.</p>" + code(sample),
    synthetic=True,
)
body += section(
    "run",
    "Run it",
    code("git clone https://github.com/cdtalley/FieldBrief.git && cd FieldBrief\nmake install\nmake demo   # end to end in mock mode, no model and no API keys\nmake test\nmake eval   # golden-set eval + regression gate"),
)

html_text = page(
    repo="FieldBrief",
    title="FieldBrief: cited, guarded field briefs from messy telemetry",
    tagline="From messy utility telemetry to cited, guarded field briefs.",
    lede="A forward-deployed AI engineering demo on a fictional water utility: provenance-first ingestion, a triage agent with allowlisted read tools, "
    "a human approval step on every write, and a golden-set regression gate. All data is synthetic.",
    sections=body,
    desc=(
        "Forward-deployed AI engineering demo: messy SCADA and work-order exports to cited, guarded field briefs, with an approval queue "
        "and golden-set evals, on synthetic data. By Drake Talley."
    ),
    kicker="FieldBrief / live demo",
)
html_text = html_text.replace(
    '<meta name="theme-color" content="#05070c">',
    '<meta name="theme-color" content="#05070c">\n<link rel="icon" href="favicon.svg" type="image/svg+xml">',
)

out = ROOT / "site"
write_site(out, html_text)
shutil.copy(ROOT / "docs/dashboard.png", out / "img" / "dashboard.png")
shutil.copy(ROOT / "scripts/favicon.svg", out / "favicon.svg")
print("wrote site/index.html", len(html_text), "bytes")
