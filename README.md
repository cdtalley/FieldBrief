# FieldBrief

**From messy utility telemetry to cited, guarded field briefs: a forward-deployed AI engineering demo, from discovery to handoff.**

**[Live demo: https://drake-talley-fieldbrief.vercel.app](https://drake-talley-fieldbrief.vercel.app)** (synthetic data, numbers from this repo's seeded run)

[![Live demo page: top of the page, desktop](docs/demo-screenshot.png)](https://drake-talley-fieldbrief.vercel.app)

[![CI](https://github.com/cdtalley/FieldBrief/actions/workflows/ci.yml/badge.svg)](https://github.com/cdtalley/FieldBrief/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

### Client story (illustrative scenario — not a real client)

1. **The situation:** A mid-size water utility with a control room and field crews wants faster SCADA alarm triage — without software dispatching crews or writing to systems on its own.
2. **What breaks:** Operators chase each alarm across trend screens, the CMMS, and SOP binders. Slow or wrong triage either burns crew time on false alarms or misses a real main break.
3. **What I built:** FieldBrief: a provenance-first SCADA triage agent with section-aware SOP RAG, allowlisted tools, human-gated CMMS writes, and a golden-set CI gate.
4. **How you know it works:** On synthetic Riverbend Water (seed 7): detection recall 20/20 planted incidents; llama3.2:3b diagnosis accuracy 60% with 8/8 wrong answers escalated; golden-set gate passes vs committed baselines.

**Roles this maps to:** Forward Deployed Engineer, AI Engineer, Data Scientist, ML Engineer.

> **Synthetic data.** Riverbend Water is a fictional utility. A seeded generator creates every
> input and plants 20 known incidents. Every number below comes from running this repo on that
> synthetic data; none of it is a result from a real customer.

![FieldBrief status dashboard after `make demo`: 33 alerts, 21 incident groups, 20 drafts pending approval, 100% golden-set diagnosis accuracy in mock mode, and a map of alert counts by asset (synthetic data)](docs/dashboard.png)

## In plain language

A water utility receives a constant stream of sensor readings and thick maintenance manuals, and staff need to know quickly which problems are real and what to do first. This demo reads the sensor data, finds problems, looks up the matching procedure in the manuals, and drafts a short brief that cites its sources, while a person must approve every action. On a fictional utility with 20 planted problems it found all 20; a small AI model running locally diagnosed 60% of them correctly, and the system sent all 8 of its wrong answers to a human. It shows how an AI tool can be useful and still safe to hand to operations staff.

## What this shows

FieldBrief follows one engagement from discovery to handoff. It starts with a
[discovery note](docs/DISCOVERY.md) that scopes the problem with the people who would use it.
Next, a provenance-first ingestion layer loads messy SCADA, historian, and work-order exports,
and quarantines bad rows instead of silently dropping them. A triage agent reads from
allowlisted tools and drafts work-order updates. The one write tool needs a human to approve
it. A 20-case golden set and a regression gate show whether a change helped or hurt, and a
[handoff runbook](docs/HANDOFF.md) covers how the customer's on-call team would run, monitor,
and fix it. Everything runs locally, and mock mode needs no model and no API keys.

## The problem

A mid-size water utility's control room gets SCADA alarms all day. To work out what's real,
operators open trend screens one by one, dig through the work-order system, and look things up
in SOP binders. Then they phone a crew. The utility wants faster triage, but **software must not
dispatch crews or write to anything on its own.**

## Architecture

```mermaid
flowchart LR
  GEN[Seeded generator<br/>messy exports<br/>20 planted incidents] --> RAW[Raw exports - read only<br/>SCADA North + South<br/>historian backfill<br/>CMMS work orders<br/>asset registry]
  RAW --> ING[Ingest + clean<br/>provenance on every row<br/>quarantine + DQ report]
  ING --> DB[(SQLite)]
  DB --> DET[Anomaly detection<br/>diurnal-adjusted rolling robust z<br/>+ flatline rule]
  DET --> JOIN[Work-order join<br/>within 1 km / 48 h]
  SOP[SOP markdown<br/>6 synthetic SOPs] --> RAG[RAG<br/>section chunks + TF-IDF<br/>SOP conflict check]
  JOIN --> AG[Triage agent]
  RAG --> AG
  AG -->|5 read tools<br/>allowlist, timeout, retry| DB
  AG --> LLM{Diagnosis}
  LLM -->|default| RULES[Rules engine - mock]
  LLM -->|optional| OLL[Ollama llama3.2:3b<br/>or LM Studio]
  OLL -.->|model down| RULES
  AG --> Q[Approval queue]
  Q -->|human approves| WR[submit_work_order_update<br/>the only write tool]
  Q -.->|non-interactive: auto-deny| PEND[draft stays pending]
  AG --> TR[JSONL traces<br/>trace_id + correlation_id]
  AG --> EV[Evals<br/>20 golden cases<br/>regression gate in CI]
```

## Quickstart (about 60 seconds)

```bash
git clone https://github.com/cdtalley/FieldBrief.git && cd FieldBrief
make install      # python3 -m venv .venv && pip install -e ".[dev]"
make demo         # end to end in mock mode, under 1 s of compute
make test         # 37 pytest tests
make eval         # golden-set eval + before/after + regression gate (exits 1 on regression)

# optional: a local model
ollama pull llama3.2:3b && ollama serve
make demo PROVIDER=ollama
```

Any OpenAI-compatible local server also works, such as LM Studio:
`python -m fieldbrief triage --provider openai --base-url http://127.0.0.1:1234/v1`.
There's also an optional status and map page: `pip install -e ".[dashboard]" && make dashboard`.

### Sample output (mock mode, actual run)

A draft brief the agent put in the approval queue. It cites the SOP sections it used and flags
that the two SOPs disagree for this pressure range:

```text
--- DRAFT work-order UPDATE (WO-24004) ---
asset: PRV-13  priority: P1  diagnosis: main_break (confidence 0.85)
title: Main Break suspected at Cedar Ln PRV Vault
summary: PRV13-PRESS at Cedar Ln PRV Vault went from 63.45 to 38.86 starting 2026-11-11T06:15 UTC; pattern matches main break.
  - Dispatch distribution crew to the zone; notify on-call supervisor
  - Isolate the segment using the nearest valves
  - Check customer pressure against the 20 psi boil-water threshold
citations: SOP-101#2, SOP-101#3, SOP-103#3
SOP CONFLICT: min pressure 37.74 psi is between SOP thresholds: SOP-101 35 psi/15 min vs SOP-103 40 psi/10 min
ESCALATE: SOP conflict applies: min pressure 37.74 psi is between SOP thresholds: SOP-101 35 psi/15 min vs SOP-103 40 psi/10 min
```

Pipeline output from the same run:

```text
=== 2/6 ingest + clean with provenance ===
ingested 9,907 sensor rows, 40 work orders; quarantined 65 {'bad_value': 20, 'missing_timestamp': 45}; rows missing provenance: 0
=== 3/6 detect anomalies, join assets + work orders ===
detected 33 alerts (1 labeled recovery) in 21 incident groups
=== 5/6 agent triage (non-interactive: writes queued for approval) ===
20 drafts waiting for a human: python -m fieldbrief approvals list
=== 6/6 golden-set eval + before/after + regression gate ===
GATE PASSED vs baseline_mock.json (tolerance 0.0)
```

## Results (synthetic data, seed 7)

### Data and detection

| | |
|---|---|
| Planted incidents detected | **20 / 20** |
| Sensor rows loaded | 9,907, all with full provenance (0 rows missing provenance) |
| Rows quarantined with a reason | 65 (20 bad values, 45 missing timestamps) |
| Cross-source duplicates resolved | 471 |
| kPa readings converted to psi | 1,986 |
| Work orders with asset ID inferred from coordinates | 13 |

The detector produced 33 alerts in 21 incident groups. One of those groups is an alert labeled
`recovery`, where the signal returned to normal after an event, and recovery alerts are not triaged.

### Retrieval: section-aware vs fixed chunking (14 labeled queries)

A hit counts only if it comes from the labeled SOP *and* contains the answer phrase.

| chunking | recall@1 | recall@3 | MRR |
|---|---|---|---|
| fixed 280-char windows | 0.714 | 0.857 | 0.774 |
| **section-aware** | **0.857** | **0.929** | **0.893** |

### Agent with a local `llama3.2:3b` via Ollama

The one variable changed is the prompt: v2 adds a short label glossary and states each sensor
change in words.

| metric | prompt v1 | prompt v2 |
|---|---|---|
| diagnosis accuracy | 45.0% | **60.0%** |
| diagnosis macro F1 | 34.4% | **57.1%** |
| citation support | 65.0% | **80.0%** |
| cases citing a chunk that was never retrieved | 10% | **0%** |
| tool-call accuracy | 100% | 100% |

**The guardrails caught every wrong answer.** On this set, all 8 wrong v2 diagnoses were
escalated to a human, and none of the 12 correct ones were. The agent escalates when the model's
diagnosis disagrees with the rules engine. The 3B model fixed all three bearing-wear cases with
v2. It still labels main breaks and planned flushing at PRV vaults as `prv_failure`, which looks
like confusion between the asset type and the failure mode. With prompt v2, turning off
related-sensor context drops the model from 60% to 50%: it calls two pump trips sensor faults.

### Mock mode (deterministic rules engine)

| metric | single-sensor view | + related sensors |
|---|---|---|
| diagnosis accuracy | 85.0% | 100.0% |
| diagnosis macro F1 | 78.8% | 100.0% |
| tool-call accuracy | 83.0% | 100.0% |
| citation support | 85.0% | 100.0% |
| escalation rate | 35.0% | 10.0% |

Mock mode's 100% is **by construction**: I wrote the rules engine against the same generator
that made the data. It proves that the harness works (the plumbing, the scoring, and the
regression gate). It says nothing about model quality. The model numbers above are the ones to
judge the agent by. What carries over from mock mode is the finding: without related-sensor
context, the three pump trips look like main breaks.

## How a triage works

1. **Plan.** By default the rules choose which read tools to call. With `--planner llm`, the model
   picks tools from the allowlist and code fills in the arguments.
2. **Read.** The agent calls `lookup_asset`, `get_sensor_history`, `get_related_sensors`,
   `search_work_orders` and `search_sops`. Each call is allowlisted, has a timeout, is retried on
   transient errors, and is traced.
3. **Diagnose.** The rules engine handles mock mode. With a local LLM, the output is validated
   against six labels, citations must be chunks that were actually retrieved, there is one
   re-ask, and it falls back to the rules if needed.
4. **Draft.** The agent pulls the SOP procedure and drafts a create, update, or annotate action
   for a work order, with priority, evidence, actions, and citations.
5. **Escalate** when confidence is low, the reading falls in the SOP-conflict zone, the model and
   rules disagree, a citation is unknown, or the model is down.
6. **Approve.** Interactive runs prompt y/N. Non-interactive runs auto-deny and queue the draft.
   Only `approvals approve` (a named human) runs the write tool.

## Design decisions and tradeoffs

| Decision | Why | Tradeoff |
|---|---|---|
| Provenance on every row (`source_file`, `source_row`, `loaded_at`, `content_hash`, `transform_version`) and a quarantine table | Operators trust a brief only if they can trace it to the source export. Bad rows stay inspectable | More columns and a transform version to manage on every cleaning change |
| SQLite, local TF-IDF, no hosted services | Runs anywhere with no keys, and CI stays fast and free | TF-IDF matches words, not meaning. Semantic retrieval would need an embedding model |
| Section-aware SOP chunks | SOP sections are the unit people cite. It improved recall@1 from 0.714 to 0.857 | Chunk sizes vary, and it depends on consistent headings |
| Rules engine as the default, LLM optional | Deterministic demos and CI, and a second opinion to check the model against | The rules are tuned on this synthetic generator |
| Separate read and write tools, and a human approves every write | The utility's constraint: software must not act on its own | Slower end to end. The pilot is measured on triage quality, not automation |
| One-variable before/after evals and a regression gate in CI | Shows what a change did and blocks silent regressions | A 20-case golden set is small, so one case is 5 points |

## Failure modes and how it degrades

| Failure | Behavior |
|---|---|
| **LLM down or unreachable** | The agent falls back to the rules engine, marks drafts `degraded`, and escalates them for review. `--strict` makes it fail loudly instead |
| **Write without approval** | Non-interactive runs (cron, CI, piped input) auto-deny, and the draft waits as `pending` in the approval queue. The write tool refuses to run without an `Approval` |
| **Conflicting SOPs** | SOP-101 says 35 psi for 15 min, SOP-103 says 40 psi for 10 min. The conflict check reports it, and readings between the two thresholds are escalated to a human until the SOP owners reconcile them |
| **Model cites a source it never retrieved** | The citation is flagged and the draft is escalated (v1: 10% of cases, v2: 0%) |
| **Model output invalid** | One re-ask, then the rules engine takes over |
| **Export format changes** | Unparseable rows go to quarantine with a reason, and the data-quality report shows the jump |

More detail, including what to do when Ollama is down, is in [`docs/HANDOFF.md`](docs/HANDOFF.md).

## What I'd do in production

- Replay a month of real alarm history and score the agent against supervisors' actual decisions.
- Grow the golden set beyond 20 cases and add slices by asset type, since the 3B model's errors cluster at PRV vaults.
- Swap TF-IDF for embeddings if paraphrase-heavy SOP queries miss, and keep the same retrieval eval to compare.
- Add auth and an audit log to the approval queue, and schedule triage with a lock so two runs don't write at once.
- Track escalation rate and quarantine counts as day-one KPIs, and alert on jumps.

## What this is / isn't

**It is** a small, fully runnable slice of a forward-deployed engagement. It shows how I scope,
clean, trace, guard, evaluate, and hand off an AI workflow for operations people.

**It isn't** a real utility's data, a production SCADA integration, or a validated detector.
Nothing writes to OT systems. The detector and rules are tuned on synthetic data, the golden set
is 20 cases, and the 3B-model numbers come from one CPU box.

## Repo map

```text
docs/DISCOVERY.md           discovery note: stakeholders, workflow, data issues, KPIs, risks, scope
docs/HANDOFF.md             runbook: run steps, architecture, guardrails, KPIs, failure modes
src/fieldbrief/
  generate.py               seeded synthetic inputs with 20 planted incidents
  ingest.py                 cleaning, provenance, quarantine, data-quality report
  anomaly.py, geo.py        rolling robust z-score + flatline detection, work-order join
  rag.py                    section chunks, TF-IDF, retrieval eval, SOP conflict check
  agent.py, tools.py        triage agent and its read/write tools
  guardrails.py             tool allowlist, approval gate, tracer
  llm.py                    mock / Ollama / OpenAI-compatible providers, response cache
  evals.py                  golden-set scoring, before/after, regression gate
  seed_sops/                six synthetic SOPs (two conflict on purpose)
evals/                      golden_alerts.jsonl (20 cases), retrieval_queries.jsonl (14), baselines
tests/                      37 pytest tests (guardrails, provenance, detection, retrieval, gate)
app/dashboard.py            optional Streamlit status + map page
.github/workflows/ci.yml    lint, tests, demo, eval gate on Python 3.11 and 3.12
```

Generated output (`data/`, `reports/`, `runs/`) is git-ignored. Rebuild it with `make demo`.

MIT License © 2026 Drake Talley.
