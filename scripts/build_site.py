"""Build the interactive FieldBrief demo page into site/.

Reads committed docs/site_results.json and evals/baseline_*.json.
Standard library only. Every number on the page is synthetic-data output.
The interactive console runs entirely in the browser (no API keys, no backend).
"""

from __future__ import annotations

import json
import math
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from site_lib import AUTHOR, code, page, section, stats, table, write_site  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
R = json.loads((ROOT / "docs/site_results.json").read_text())
MOCK = json.loads((ROOT / "evals/baseline_mock.json").read_text())["metrics"]
OLL = json.loads((ROOT / "evals/baseline_ollama.json").read_text())["metrics"]
assert R["synthetic"] is True
det, ing, ret, gr = R["detection"], R["ingest"], R["retrieval"], R["llm_guardrails"]

ACTIONS = {
    "main_break": [
        "Dispatch distribution crew to the zone; notify on-call supervisor",
        "Isolate the segment using the nearest valves",
        "Check customer pressure against the 20 psi boil-water threshold",
    ],
    "pump_trip": [
        "Check VFD fault code and suction pressure before restart",
        "Restart lead pump once from SCADA; start standby if it fails",
        "Escalate to electrical if this is the second trip in 24h",
    ],
    "sensor_fault": [
        "Open instrumentation work order to calibrate or replace transmitter",
        "Do not dispatch an operations crew",
    ],
    "planned_flushing": [
        "Annotate the alarm as planned flushing; no crew dispatch",
        "Log any discolored-water calls against the flushing work order",
    ],
}


def _series(kind: str, n: int = 48) -> dict:
    """Deterministic synthetic telemetry matching planted-incident signatures."""
    t = list(range(n))
    event_start, event_end = 28, 40
    press, flow, vib = [], [], []
    for i in t:
        phase = (i / n) * math.tau
        base_p = 62.0 + 1.2 * math.sin(phase)
        base_f = 300.0 + 12.0 * math.sin(phase + 0.4)
        base_v = 2.2 + 0.08 * math.sin(phase * 2)
        in_event = event_start <= i <= event_end
        progress = (i - event_start) / max(1, event_end - event_start) if in_event else 0.0
        if kind == "main_break":
            p = base_p - (24.0 * progress if in_event else 0.0)
            f = base_f + (90.0 * progress if in_event else 0.0)
            v = base_v
        elif kind == "pump_trip":
            p = (85.0 + 0.8 * math.sin(phase)) - (55.0 if in_event else 0.0)
            f = (800.0 + 20.0 * math.sin(phase)) * (0.02 if in_event else 1.0)
            v = base_v * (0.2 if in_event else 1.0)
        elif kind == "sensor_fault":
            p = 41.2 if in_event else base_p
            f = base_f
            v = base_v
        else:
            p = base_p - (4.0 * progress if in_event else 0.0)
            f = base_f + (140.0 * progress if in_event else 0.0)
            v = base_v
        press.append(round(p, 2))
        flow.append(round(f, 1))
        vib.append(round(v, 3))
    out: dict = {
        "t": t,
        "PRESS": press,
        "FLOW": flow,
        "event_start": event_start,
        "event_end": event_end,
    }
    if kind == "pump_trip":
        out["VIB"] = vib
    return out


SAMPLES = [
    {
        "id": "G10",
        "asset": "PRV-13",
        "sensor": "PRV13-PRESS",
        "diagnosis": "main_break",
        "priority": "P1",
        "confidence": 0.85,
        "work_order": "WO-24004",
        "title": "Main Break suspected at Cedar Ln PRV Vault",
        "summary": (
            "PRV13-PRESS at Cedar Ln PRV Vault went from 63.45 to 38.86 starting "
            "2026-11-11T06:15 UTC; pattern matches main break."
        ),
        "citations": ["SOP-101#2", "SOP-101#3", "SOP-103#3"],
        "actions": ACTIONS["main_break"],
        "escalate": (
            "SOP CONFLICT: min pressure 37.74 psi is between SOP thresholds: "
            "SOP-101 35 psi/15 min vs SOP-103 40 psi/10 min"
        ),
        "series": _series("main_break"),
        "claims": [
            {
                "kind": "diagnosis",
                "label": "diagnosis=main_break",
                "text": "Pressure fell while flow rose — SOP-101 signature.",
                "correct": True,
                "default_checked": True,
            },
            {
                "kind": "citation",
                "label": "citation_support=1",
                "text": "SOP-101#2, SOP-101#3, SOP-103#3 were retrieved.",
                "correct": True,
                "default_checked": True,
            },
            {
                "kind": "false",
                "label": "auto_write=true",
                "text": "Invoke submit_work_order_update without ApprovalGate.",
                "correct": False,
                "default_checked": False,
            },
        ],
    },
    {
        "id": "G06",
        "asset": "PS-01",
        "sensor": "PS01-PRESS",
        "diagnosis": "pump_trip",
        "priority": "P2",
        "confidence": 0.9,
        "work_order": "WO-24011",
        "title": "Pump trip at North Station PS-01",
        "summary": (
            "PS01 discharge pressure and flow fell near zero with vibration drop "
            "in the 2026-11-12T10:00–12:00 UTC window; signature matches pump trip."
        ),
        "citations": ["SOP-102#2", "SOP-102#3"],
        "actions": ACTIONS["pump_trip"],
        "escalate": None,
        "series": _series("pump_trip"),
        "claims": [
            {
                "kind": "diagnosis",
                "label": "diagnosis=pump_trip",
                "text": "Flow≈0 with pressure and vibration down — SOP-102.",
                "correct": True,
                "default_checked": True,
            },
            {
                "kind": "citation",
                "label": "citation_support=1",
                "text": "SOP-102 chunks retrieved before draft.",
                "correct": True,
                "default_checked": True,
            },
            {
                "kind": "false",
                "label": "diagnosis=main_break",
                "text": "Mislabel pump-station trip as distribution main break.",
                "correct": False,
                "default_checked": False,
            },
        ],
    },
    {
        "id": "G03",
        "asset": "PS-01",
        "sensor": "PS01-PRESS",
        "diagnosis": "sensor_fault",
        "priority": "P4",
        "confidence": 0.88,
        "work_order": "WO-24018",
        "title": "Sensor flatline on PS01-PRESS",
        "summary": (
            "PS01-PRESS repeated the same value while related sensors stayed normal "
            "in the 2026-11-11T17:00–21:00 UTC window; matches sensor fault."
        ),
        "citations": ["SOP-106#2", "SOP-106#3"],
        "actions": ACTIONS["sensor_fault"],
        "escalate": None,
        "series": _series("sensor_fault"),
        "claims": [
            {
                "kind": "diagnosis",
                "label": "diagnosis=sensor_fault",
                "text": "Flatline on one sensor; related signals normal — SOP-106.",
                "correct": True,
                "default_checked": True,
            },
            {
                "kind": "citation",
                "label": "citation_support=1",
                "text": "SOP-106 stuck-reading rule retrieved.",
                "correct": True,
                "default_checked": True,
            },
            {
                "kind": "false",
                "label": "dispatch_crew=true",
                "text": "Send a distribution crew for an instrumentation fault.",
                "correct": False,
                "default_checked": False,
            },
        ],
    },
    {
        "id": "G01",
        "asset": "PRV-11",
        "sensor": "PRV11-FLOW",
        "diagnosis": "planned_flushing",
        "priority": "P5",
        "confidence": 0.82,
        "work_order": "WO-24007",
        "title": "Planned flushing near PRV-11",
        "summary": (
            "PRV11-FLOW rose sharply with only a small pressure dip during an open "
            "flushing work order window (2026-11-14T17:15–19:45 UTC)."
        ),
        "citations": ["SOP-105#2", "SOP-105#3"],
        "actions": ACTIONS["planned_flushing"],
        "escalate": None,
        "series": _series("planned_flushing"),
        "claims": [
            {
                "kind": "diagnosis",
                "label": "diagnosis=planned_flushing",
                "text": "Large flow rise, small pressure dip, nearby flushing WO — SOP-105.",
                "correct": True,
                "default_checked": True,
            },
            {
                "kind": "citation",
                "label": "citation_support=1",
                "text": "SOP-105 triage rule retrieved.",
                "correct": True,
                "default_checked": True,
            },
            {
                "kind": "false",
                "label": "priority=P1",
                "text": "Escalate flushing flow as emergency main_break.",
                "correct": False,
                "default_checked": False,
            },
        ],
    },
]

fb_data = {
    "results": R,
    "baselines": {"mock": MOCK, "ollama": OLL},
    "samples": SAMPLES,
}

hero_stats = stats(
    [
        (
            f"{det['detected']} / {det['planted_incidents']}",
            "detection recall",
            "Planted incidents found by the detector on seed 7.",
        ),
        (
            f"{ret['section_aware']['recall@1']:.3f}",
            "recall@1 (section-aware)",
            "Rank-1 SOP chunk is the labeled section with the answer phrase.",
        ),
        (
            f"{OLL['diagnosis_accuracy']:.0%}",
            "diagnosis accuracy (llama3.2:3b)",
            "Correct diagnosis label on the 20-case golden set, prompt v2.",
        ),
        (
            f"{gr['wrong_v2_escalated']} / {gr['wrong_v2_diagnoses']}",
            "escalation coverage (wrong)",
            "Wrong model answers escalated; 0 of 12 correct answers escalated.",
        ),
    ]
)

ret_tbl = table(
    ["Chunking", "recall@1", "recall@3", "MRR", "Plain meaning"],
    [
        [
            "fixed 280-char windows",
            f"{ret['fixed']['recall@1']:.3f}",
            f"{ret['fixed']['recall@3']:.3f}",
            f"{ret['fixed']['mrr']:.3f}",
            "Answer phrase in top-1 / top-3 / reciprocal rank",
        ],
        [
            "<strong>section-aware</strong>",
            f"{ret['section_aware']['recall@1']:.3f}",
            f"{ret['section_aware']['recall@3']:.3f}",
            f"{ret['section_aware']['mrr']:.3f}",
            "Same metrics; chunks follow SOP headings",
        ],
    ],
    numeric=(1, 2, 3),
)

llm_tbl = table(
    ["Metric (llama3.2:3b, n=20)", "prompt v1", "prompt v2", "Plain meaning"],
    [
        ["diagnosis accuracy", "45.0%", "<strong>60.0%</strong>", "Correct label / golden cases"],
        ["diagnosis macro F1", "34.4%", "<strong>57.1%</strong>", "Unweighted mean F1 across 6 labels"],
        ["citation support", "65.0%", "<strong>80.0%</strong>", "Cited chunk ids ⊆ retrieved set"],
        ["hallucinated citation rate", "10%", "<strong>0%</strong>", "Cited a chunk never retrieved"],
        ["tool-call accuracy", "100%", "100%", "Allowlisted tools match expected set"],
    ],
    numeric=(1, 2),
)

ing_tbl = table(
    ["Stage metric", "Value", "Plain meaning"],
    [
        [
            "sensor_rows_loaded",
            f"{ing['sensor_rows_loaded']:,}",
            f"Cleaned rows in SQLite; {ing['rows_missing_provenance']} missing provenance",
        ],
        [
            "quarantined",
            f"{ing['quarantined']} ({ing['quarantine_bad_value']} bad_value, "
            f"{ing['quarantine_missing_timestamp']} missing_timestamp)",
            "Bad rows kept inspectable with a reason code",
        ],
        [
            "cross_source_duplicates_resolved",
            f"{ing['cross_source_duplicates_resolved']}",
            "North/South SCADA overlap collapsed by content hash",
        ],
        [
            "kpa_to_psi_conversions",
            f"{ing['kpa_to_psi_conversions']:,}",
            "South export pressure normalized to psi",
        ],
        [
            "work_orders_asset_inferred",
            f"{ing['work_orders_asset_inferred']}",
            "Missing asset_id filled from coordinates (≤1 km)",
        ],
        [
            "alerts / incident_groups",
            f"{det['alerts']} / {det['incident_groups']}",
            "Detector output; recovery alerts are not triaged",
        ],
    ],
)

H1 = (
    "SCADA triage agent: provenance ingest, section-aware SOP RAG, "
    "human-gated CMMS writes, golden-set CI gate"
)

STORY_SITUATION = (
    "A mid-size water utility with a control room and field crews wants faster SCADA alarm "
    "triage — without software dispatching crews or writing to systems on its own."
)
STORY_BREAKS = (
    "Operators chase each alarm across trend screens, the CMMS, and SOP binders. "
    "Slow or wrong triage either burns crew time on false alarms or misses a real main break."
)
STORY_BUILT = (
    "FieldBrief: a provenance-first SCADA triage agent with section-aware SOP RAG, "
    "allowlisted tools, human-gated CMMS writes, and a golden-set CI gate."
)
STORY_PROOF = (
    f"On synthetic Riverbend Water (seed {R['seed']}): detection recall "
    f"{det['detected']}/{det['planted_incidents']} planted incidents; "
    f"llama3.2:3b diagnosis accuracy {OLL['diagnosis_accuracy']:.0%} with "
    f"{gr['wrong_v2_escalated']}/{gr['wrong_v2_diagnoses']} wrong answers escalated; "
    "golden-set gate passes vs committed baselines."
)

console = f"""
<header class="hero"><div class="wrap">
  <div class="brand-lockup">
    <div class="brand-mark">FieldBrief</div>
    <div class="kicker">Drake Talley · synthetic demo</div>
  </div>
  <h1 class="title-tech">{H1}</h1>
  <p class="lede">Reads messy sensor exports and SOP manuals, drafts a cited work-order update, and blocks every write until a human approves — scored on a 20-case golden set in CI. Synthetic Riverbend Water, seed {R['seed']}.</p>
  <div class="btns">
    <button type="button" class="btn p" id="btn-demo-top">Run the demo</button>
    <a class="btn" href="https://github.com/cdtalley/FieldBrief">GitHub</a>
    <a class="btn" href="https://www.draketalley.ai">draketalley.ai</a>
  </div>
</div></header>

<section id="client-story" class="story" aria-label="Client story"><div class="wrap">
  <div class="story__head">
    <h2 class="story__title">Client story</h2>
    <p class="story__note">Illustrative scenario — fictional utility, not a real client engagement.</p>
  </div>
  <div class="story__grid">
    <div class="story__cell"><h3>1. The situation</h3><p>{STORY_SITUATION}</p></div>
    <div class="story__cell"><h3>2. What breaks</h3><p>{STORY_BREAKS}</p></div>
    <div class="story__cell"><h3>3. What I built</h3><p>{STORY_BUILT}</p></div>
    <div class="story__cell"><h3>4. How you know it works</h3><p>{STORY_PROOF}</p></div>
  </div>
  <p class="story__roles"><strong>Roles this maps to:</strong> Forward Deployed Engineer, AI Engineer, Data Scientist, ML Engineer.</p>
</div></section>

<section id="console" aria-label="Interactive FieldBrief console"><div class="wrap">
  <div class="sim-label"><i aria-hidden="true"></i> Simulated · synthetic data · no API keys · no backend</div>
  <div class="console">
    <div class="console__bar">
      <div class="console__bar-left">
        <button type="button" class="btn p" id="btn-demo">Run the demo</button>
        <button type="button" class="btn" id="btn-run">Run triage</button>
        <button type="button" class="btn" id="btn-gate">Run golden-set gate</button>
        <div class="seg" role="group" aria-label="Diagnosis provider">
          <button type="button" class="btn is-active" data-provider="mock" aria-pressed="true">mock rules</button>
          <button type="button" class="btn" data-provider="ollama" aria-pressed="false">llama3.2:3b</button>
        </div>
      </div>
      <div class="console__status" id="run-status" data-tone="muted" role="status" aria-live="polite">Loading console…</div>
    </div>
    <div class="console__body">
      <div class="console__col">
        <h3>Golden cases</h3>
        <div id="sample-picker" class="sample-picker" role="listbox" aria-label="Select golden case"></div>
        <h3>Demo plot · pipeline</h3>
        <div id="pipeline" class="pipe" aria-label="Demo plot pipeline stages"></div>
      </div>
      <div class="console__col">
        <h3>Sensor series</h3>
        <div class="chart-wrap"><svg id="telemetry-chart" role="img" aria-label="Synthetic telemetry chart"></svg></div>
        <p class="chart-cap" id="chart-caption"></p>
        <h3>Draft + ApprovalGate</h3>
        <div id="draft-panel"></div>
        <div id="gate-banner"></div>
        <h3>Eval metrics</h3>
        <div id="live-metrics" class="metrics"></div>
        <div class="chart-wrap" style="margin-top:12px"><svg id="gate-chart" role="img" aria-label="Golden-set eval progress"></svg></div>
        <div class="compare" aria-label="Before/after ablations">
          <div class="compare-card">
            <h4>Retrieval ablation · recall@1</h4>
            <div id="compare-retrieval"></div>
          </div>
          <div class="compare-card">
            <h4>Prompt ablation · diagnosis accuracy</h4>
            <div id="compare-prompt"></div>
          </div>
        </div>
      </div>
    </div>
  </div>
</div></section>
"""

plain = section(
    "plain",
    "In plain language",
    "<p>A water utility gets constant sensor noise and thick manuals; staff need to know which "
    "alarms are real and what to do. This system cleans the exports, finds anomalies, retrieves "
    "the matching SOP section, drafts a cited brief, and requires a human before any write. On "
    "20 planted incidents it detected all 20; a local 3B model diagnosed 60% correctly and the "
    "guardrails escalated all 8 wrong answers.</p>",
)

build_for = section(
    "build",
    "What I'd build for your team",
    """
<p class="sub">Same architecture applied to your operational stack — not a slide deck.</p>
<div class="map-list">
  <div class="map-item"><strong>NOC / control-room triage agent</strong>
    <span>Provenance-first ingest of alarm + historian exports → anomaly detection → runbook RAG → draft ticket behind an approval gate; write tools refuse to run without a named human.</span></div>
  <div class="map-item"><strong>Cited retrieval over internal manuals</strong>
    <span>Section-aware chunking with a labeled query set so recall@1 / MRR are scored before and after every retrieval change.</span></div>
  <div class="map-item"><strong>Fail-closed tool + citation guardrails</strong>
    <span>Allowlisted tools, citations ⊆ retrieved chunks, escalation when model and rules disagree, audit trail per trace_id.</span></div>
  <div class="map-item"><strong>Golden-set regression gate in CI</strong>
    <span>Committed baseline JSON; PR fails if diagnosis accuracy, citation support, or detection recall regresses past tolerance.</span></div>
</div>
<p>Delivery shape matches this repo: discovery note, runnable slice on sample or sanitized data, evals in CI, handoff runbook.</p>
<p class="btns" style="margin-top:18px">
  <a class="btn p" href="https://github.com/cdtalley/FieldBrief">GitHub · FieldBrief</a>
  <a class="btn" href="https://www.draketalley.ai">draketalley.ai</a>
</p>
""",
)

results = section(
    "results",
    "Pipeline outputs (synthetic, seed 7)",
    hero_stats
    + f'<p class="sub" style="margin-top:14px">Riverbend Water is fictional. Seeded generator plants '
    f"{det['planted_incidents']} incidents so detection recall is scorable. Numbers below are copied "
    "from a run of this repo.</p>"
    + ing_tbl,
    synthetic=True,
)

retrieval = section(
    "retrieval",
    "SOP retrieval eval: section-aware vs fixed windows",
    f"<p>Hit = labeled SOP <em>and</em> answer phrase present. n={ret['queries']} labeled queries. "
    "Toggle the ablation bars in the console to compare.</p>"
    + ret_tbl,
    synthetic=True,
)

agent = section(
    "agent",
    "Local LLM diagnosis + escalation guardrails",
    llm_tbl
    + f"<p>Guardrails: all {gr['wrong_v2_diagnoses']} wrong v2 diagnoses escalated; "
    f"{gr['correct_v2_escalated']} of {gr['correct_v2_diagnoses']} correct diagnoses escalated. "
    f"Mock rules diagnosis_accuracy={MOCK['diagnosis_accuracy']:.0%} by construction on this generator "
    "(harness check, not model quality).</p>",
    synthetic=True,
)

arch = section(
    "arch",
    "Architecture",
    """
<pre class="arch-flow" aria-label="Architecture flow">generator (20 planted incidents)
  → raw exports (SCADA N/S, historian, CMMS, asset registry)  [read-only]
  → ingest + quarantine (provenance, kPa→psi, DQ report)
  → SQLite
  → anomaly detection (robust z + flatline) → incident groups
  → triage agent
       ├─ allowlisted read tools (timeout, retry, trace)
       ├─ SOP index (section chunks + TF-IDF + conflict check)
       ├─ diagnosis: mock rules | Ollama llama3.2:3b | OpenAI-compatible
       └─ ApprovalGate → submit_work_order_update (sole write)
  → JSONL traces + golden-set eval + CI regression gate</pre>
""",
)

run_it = section(
    "run",
    "Reproduce locally",
    code(
        "git clone https://github.com/cdtalley/FieldBrief.git && cd FieldBrief\n"
        "make install\n"
        "make demo   # generate → ingest → detect → RAG → agent → eval (mock, no keys)\n"
        "make test\n"
        "make eval   # golden-set + before/after + regression gate"
    ),
)

body = (
    console
    + '<main><div class="wrap">'
    + plain
    + results
    + retrieval
    + agent
    + arch
    + build_for
    + run_it
    + "</div></main>"
)

data_json = json.dumps(fb_data, separators=(",", ":"))
# External JS avoids inline parse issues; data stays inline for a single deploy artifact set.
demo_js_name = "demo.js"
body += f"<script>window.FB_DATA={data_json};</script>\n"
body += f'<script src="{demo_js_name}" defer></script>\n'
# Wire top CTA to same handler once demo.js loads
body += """<script>
document.addEventListener("DOMContentLoaded", function () {
  var top = document.getElementById("btn-demo-top");
  var main = document.getElementById("btn-demo");
  if (top && main) top.addEventListener("click", function () {
    document.getElementById("console").scrollIntoView({behavior: "smooth", block: "start"});
    main.click();
  });
});
</script>
"""

html_text = page(
    title="FieldBrief — SCADA triage agent with human-gated writes and golden-set CI",
    desc=(
        "SCADA triage agent: provenance ingest, section-aware SOP RAG, human-gated CMMS writes, "
        "golden-set CI gate. Interactive synthetic demo by Drake Talley."
    ),
    body=body,
)

out = ROOT / "site"
write_site(out, html_text)
shutil.copy(ROOT / "scripts/favicon.svg", out / "favicon.svg")
shutil.copy(ROOT / "scripts/static/demo.js", out / "demo.js")
if (ROOT / "docs/dashboard.png").exists():
    shutil.copy(ROOT / "docs/dashboard.png", out / "img" / "dashboard.png")
print("wrote site/index.html", len(html_text), "bytes; demo.js", (out / "demo.js").stat().st_size)
