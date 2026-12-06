# FieldBrief

**A forward-deployed engineering project, end to end: a week-one discovery note, messy utility
data, provenance on every record, a guarded triage agent, evals with a regression gate, and a
handoff runbook. It runs locally with no API keys.**

> Riverbend Water is a **fictional** utility, and every input here is **synthetic**: a seeded
> generator creates the data and plants 20 known incidents in it. All the numbers below come
> from running this repo on that synthetic data. They are not results from a real customer.

## The problem

A mid-size water utility's control room gets SCADA alarms all day. To work out what's real,
operators open trend screens one by one, dig through the work-order system, and look things up
in SOP binders. Then they phone a crew. The utility wants faster triage, but **software must not
dispatch crews or write to anything on its own.**

## What this shows

| FDE step | Where | What to look at |
|---|---|---|
| Discovery | [`docs/DISCOVERY.md`](docs/DISCOVERY.md) | Stakeholders, current workflow, data issues, KPIs, risks, scope |
| Messy data | `fieldbrief generate` | psi and kPa mixed, UTC vs naive local time, duplicates, blank timestamps, `#ERR` values, five date formats, missing asset IDs, typos, two SOPs that disagree |
| Provenance | `ingest.py` | Every row carries `source_file`, `source_row`, `loaded_at`, `content_hash`, `transform_version`. Bad rows are quarantined with a reason, and a data-quality report is written |
| Detection | `anomaly.py` | Daily-cycle-adjusted rolling robust z-score plus a flatline rule. Alerts are joined to assets and to work orders within 1 km and 48 h |
| RAG | `rag.py` | Section-aware chunks, local TF-IDF, citations, recall@k and MRR, and automatic detection of the 35 vs 40 psi SOP conflict |
| Guarded agent | `agent.py`, `guardrails.py` | Tool allowlist, separate read and write tools, human approval for the one write, timeouts and retries, a JSON trace with trace and correlation IDs, and fallback when the model is down |
| Evals | `evals.py`, `evals/` | 20 golden alert cases scored on diagnosis, tool-call accuracy and citation support. A gate exits nonzero on regression, and a before/after table changes one variable |
| Handoff | [`docs/HANDOFF.md`](docs/HANDOFF.md) | Run steps, architecture diagram, day-one KPIs, failure modes, what to do when Ollama is down |

## Quickstart

```bash
make install      # python3 -m venv .venv && pip install -e ".[dev]"
make demo         # end to end in mock mode, about 1 s of compute
make test         # 37 pytest tests
make eval         # golden-set eval + before/after + regression gate
```

Optional: run it with a local model. `ollama pull llama3.2:3b && ollama serve`, then
`make demo PROVIDER=ollama`. Any OpenAI-compatible local server works too, such as LM Studio:
`python -m fieldbrief triage --provider openai --base-url http://127.0.0.1:1234/v1`.
You can also try the optional status and map page: `pip install -e ".[dashboard]" && make dashboard`.

## Sample output (mock mode)

```text
=== 2/6 ingest + clean with provenance ===
ingested 9,907 sensor rows, 40 work orders; quarantined 65 {'bad_value': 20, 'missing_timestamp': 45}; rows missing provenance: 0
=== 3/6 detect anomalies, join assets + work orders ===
detected 33 alerts (1 labeled recovery) in 21 incident groups
=== 4/6 retrieval eval over SOPs ===
retrieval [fixed    ] recall@1=0.714 recall@3=0.857 MRR=0.774 (25 chunks)
retrieval [structure] recall@1=0.857 recall@3=0.929 MRR=0.893 (28 chunks)
SOP conflict: low-pressure dispatch threshold: SOP-101 35 psi/15 min vs SOP-103 40 psi/10 min
=== 5/6 agent triage (non-interactive: writes queued for approval) ===
20 drafts waiting for a human: python -m fieldbrief approvals list
=== 6/6 golden-set eval + before/after + regression gate ===
GATE PASSED vs baseline_mock.json (tolerance 0.0)

--- DRAFT work-order UPDATE (WO-24004) ---
asset: PRV-13  priority: P1  diagnosis: main_break (confidence 0.85)
title: Main Break suspected at Cedar Ln PRV Vault
  - Dispatch distribution crew to the zone; notify on-call supervisor
  - Isolate the segment using the nearest valves
  - Check customer pressure against the 20 psi boil-water threshold
citations: SOP-101#2, SOP-101#3, SOP-103#3
SOP CONFLICT: min pressure 37.74 psi is between SOP thresholds: SOP-101 35 psi/15 min vs SOP-103 40 psi/10 min
ESCALATE: SOP conflict applies: ...
```

## Results (synthetic data, seed 7)

**Data and detection.** 9,907 sensor rows were loaded, and all of them carry full provenance.
65 rows were quarantined, 471 cross-source duplicates were resolved, 1,986 kPa readings were
converted, and 13 work orders got an asset ID inferred from their coordinates. All 20 planted
incidents were detected, with no alerts outside an incident window. One alert was correctly
labeled as a recovery.

**Retrieval (14 labeled queries).** A hit counts only if it comes from the labeled SOP *and*
contains the answer phrase.

| chunking | recall@1 | recall@3 | MRR |
|---|---|---|---|
| fixed 280-char windows | 0.714 | 0.857 | 0.774 |
| section-aware | 0.857 | 0.929 | 0.893 |

**Agent, mock mode (deterministic rules engine).** The one variable changed is whether the agent
checks the other sensors at the same asset.

| metric | single-sensor view | + related sensors |
|---|---|---|
| diagnosis accuracy | 85.0% | 100.0% |
| diagnosis macro F1 | 78.8% | 100.0% |
| tool-call accuracy | 83.0% | 100.0% |
| citation support | 85.0% | 100.0% |
| escalation rate | 35.0% | 10.0% |

The 100% is **by construction**: I wrote the rules engine against the same generator that made
the data. It proves the plumbing, the scoring, and the gate. It is not evidence of intelligence.
What carries over is the finding: without related-sensor context, the three pump trips look
like main breaks.

**Agent, local `llama3.2:3b` via Ollama (CPU only).** The one variable changed is the prompt:
v2 adds a short label glossary and states each sensor change in words.

| metric | prompt v1 | prompt v2 |
|---|---|---|
| diagnosis accuracy | 45.0% | 60.0% |
| diagnosis macro F1 | 34.4% | 57.1% |
| citation support | 65.0% | 80.0% |
| tool-call accuracy | 100% | 100% |
| cases citing a chunk that was never retrieved | 10% | 0% |
| median latency per alert (uncached) | 12.3 s | 10.7 s |

The 3B model fixed all three bearing-wear cases with v2. It still labels main breaks and planned
flushing at PRV vaults as `prv_failure`, which looks like confusion between the asset type and
the failure mode. That is why the agent compares every model diagnosis with the rules engine
and escalates when they disagree. On this set, **all 8 wrong v2 diagnoses were escalated to a
human, and none of the 12 correct ones were.** With prompt v2, turning off related-sensor
context drops the model from 60% to 50%: it calls two pump trips sensor faults. Mock mode stays
the default. API cost is $0 because everything runs locally.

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

## What this is / isn't

**It is** a realistic, small, fully runnable slice of a forward-deployed engagement. It shows
how I scope, clean, trace, guard, evaluate, and hand off an AI workflow for operations people.

**It isn't** a real utility's data, a production SCADA integration, or a validated detector.
Nothing writes to OT systems. The detector and rules are tuned on synthetic data, the golden set
is 20 cases, and the 3B-model numbers come from one CPU box. The next step on a real engagement
is to replay a month of real alarm history and score the agent against supervisors' actual
decisions.

## Layout

```text
src/fieldbrief/   generate, ingest, anomaly, rag, llm, tools, guardrails, agent, evals, cli
src/fieldbrief/seed_sops/   six synthetic SOPs (two conflict on purpose)
evals/            golden_alerts.jsonl, retrieval_queries.jsonl, baseline_mock.json, baseline_ollama.json
docs/             DISCOVERY.md, HANDOFF.md
tests/            pytest suite (guardrails, provenance, detection, retrieval, gate)
app/dashboard.py  optional Streamlit status + map page
```

Generated output (`data/`, `reports/`, `runs/`) is git-ignored. Rebuild it with `make demo`.

MIT License © 2026 Drake Talley.
