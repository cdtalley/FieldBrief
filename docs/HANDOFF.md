# Handoff runbook: FieldBrief alert triage (pilot)

> Fictional customer (Riverbend Water), synthetic data. Written the way I would leave it for
> the customer's on-call team at the end of an engagement.

## 1. Run it

```bash
make install          # python3 -m venv .venv && pip install -e ".[dev]"
make demo             # end to end in mock mode: no model, no keys, about a second of compute
make test             # pytest
make eval             # golden-set eval + before/after table + regression gate (exit 1 on regression)
```

Step by step (what `make demo` does):

```bash
python -m fieldbrief generate         # seeded synthetic raw inputs -> data/raw/
python -m fieldbrief ingest           # clean + provenance -> data/fieldbrief.db, reports/data_quality.md
python -m fieldbrief detect           # alerts -> alerts table, reports/alerts.md
python -m fieldbrief rag-eval         # recall@k / MRR + SOP conflicts -> reports/retrieval_eval.md
python -m fieldbrief triage           # one draft per incident group, queued for approval
python -m fieldbrief eval --compare --gate
```

Reviewing drafts (the only path to a write):

```bash
python -m fieldbrief approvals list
python -m fieldbrief approvals show 3
python -m fieldbrief approvals approve 3 --reviewer "night supervisor" --note "crew sent"
python -m fieldbrief approvals deny 4 --note "flushing confirmed by radio"
python -m fieldbrief triage --interactive    # prompt per draft (only when stdin is a terminal)
```

With a local model:

```bash
ollama pull llama3.2:3b && ollama serve
python -m fieldbrief triage --provider ollama
python -m fieldbrief eval --provider ollama --compare        # slower: one model call per case
python -m fieldbrief triage --provider openai --base-url http://127.0.0.1:1234/v1   # LM Studio
```

## 2. Architecture

```mermaid
flowchart LR
  subgraph Sources[Raw exports - read only]
    N[SCADA North CSV<br/>psi, UTC]
    S[SCADA South CSV<br/>kPa, local time]
    H[Historian backfill<br/>offset timestamps]
    W[CMMS work orders<br/>messy dates, missing assets]
    A[Asset registry<br/>lat/lon]
    P[SOP markdown]
  end
  N & S & H & W & A --> I[Ingest + clean<br/>provenance on every row<br/>quarantine + DQ report]
  I --> DB[(SQLite)]
  DB --> D[Anomaly detection<br/>diurnal-adjusted rolling robust z<br/>+ flatline rule]
  D --> J[Join: asset + work orders<br/>within 1 km / 48 h]
  P --> R[SOP index<br/>section chunks + TF-IDF<br/>conflict check]
  J --> AG[Triage agent]
  R --> AG
  AG -->|read tools only<br/>allowlist, timeout, retry| DB
  AG --> L{LLM}
  L -->|default| M[Rules engine - mock]
  L -->|optional| O[Ollama / LM Studio]
  AG --> Q[Approval queue]
  Q -->|human approves| WR[submit_work_order_update<br/>CMMS staging table]
  AG --> T[JSONL trace<br/>trace_id + correlation_id per step]
  AG --> E[Evals + regression gate]
```

## 3. Guardrails (what stops a bad action)

| Guardrail | Where | Behavior |
|---|---|---|
| Tool allowlist | `guardrails.ToolRegistry` | Unknown or non-allowlisted tools are blocked and logged (`status: blocked`) |
| Read/write separation | `ToolSpec.mode` | Five read tools; one write tool, which refuses to run without an `Approval` |
| Human approval | `guardrails.ApprovalGate` | Interactive: y/N prompt. Non-interactive (cron, CI, piped): auto-deny now, draft waits as `pending` |
| Timeouts + retries | `ToolRegistry.call`, `LLMClient` | Tools: 5 s timeout, 1 retry on transient errors. LLM: configurable timeout, 2 retries with backoff |
| Output validation | `Agent._llm_diagnose` | Diagnosis must be one of six labels; citations must be chunks that were actually retrieved; one re-ask, then rules fallback |
| Escalation | `Agent._draft` | Low confidence, SOP conflict in the 35-40 psi zone, unknown citations, or degraded mode -> `needs_human_review` |
| Traceability | `guardrails.Tracer` | One JSON line per step in `runs/traces/*.jsonl`; `trace_id` per triage, `correlation_id` = alert id |

## 4. Day-one KPIs and where to read them

| KPI | Source | Healthy range (pilot, to confirm with ops) |
|---|---|---|
| Task completion rate | `reports/eval_*.json` -> `task_completion_rate`; in production, `kind=end status=ok` share in traces | 100% on the golden set; investigate any `status=error` trace |
| Escalation rate | `escalation_rate` in eval; share of drafts with `needs_human_review` in the queue | Watch the trend; a jump usually means the model is down (degraded) or SOPs changed |
| Latency per task | `latency_ms` on `kind=end` trace events; eval `latency_p50_ms` / `p95` | Mock: milliseconds. Local 3B model on CPU: seconds per alert (see README) |
| Cost per task | `api_cost_usd` (always 0: no paid API) and `est_tokens` | Local compute only |
| Diagnosis agreement | Approved vs denied drafts in `approval_queue` (once supervisors use it) | Compare weekly against the golden-set number |

## 5. Failure modes and what to do

| Symptom | Likely cause | Action |
|---|---|---|
| `WARNING: ollama:llama3.2:3b is not reachable` | Ollama stopped or model not pulled | See section 6. Triage keeps running on the rules engine; drafts are marked degraded and escalated |
| Every draft escalated with "LLM unavailable" | Same as above, mid-run | Same; the agent stops calling the model after the first failure in a run |
| `GATE FAILED (regression vs baseline)` | A code, prompt, SOP or data change lowered a gated metric | Read `reports/compare_*.md` and the per-case table in `reports/eval_*.md`; fix, or if the change is intended, `make baseline` in a reviewed PR |
| Quarantine count jumps in `data_quality.md` | Export format changed (new date format, new unit, renamed tag) | Look at `quarantine.reason` and `raw`; extend the parser; bump `TRANSFORM_VERSION` |
| Alerts with `kind=recovery` | Signal returning to normal after an event | Expected; they are not triaged |
| Work order not linked to an alert | Asset ID missing and coordinates more than 300 m from any asset, or date-only timestamp outside the window | Check `work_orders.asset_source`; fix at the CMMS or widen `GEO_MATCH_KM` |
| `database is locked` | Two runs writing at once | Run one triage at a time (cron with a lock) |
| SOP conflict reported | Two SOPs disagree | Not a bug. Route to SOP owners; the agent escalates the gray zone until they decide |

## 6. When Ollama is down

1. Nothing stops: the agent falls back to the deterministic rules engine, sets
   `degraded=true`, and escalates every draft so a supervisor looks at it.
2. Check the server: `curl -s localhost:11434/api/tags`. If it fails, start it:
   `ollama serve` (or restart the service/app).
3. Check the model is present: `ollama list` should show `llama3.2:3b`; if not,
   `ollama pull llama3.2:3b`.
4. Re-run the alerts that were triaged while degraded:
   `python -m fieldbrief triage --provider ollama --alert-id AL-00NN`.
5. Use `--strict` in scheduled jobs if you would rather fail loudly than degrade.

## 7. Changing things safely

- **Cleaning logic:** bump `TRANSFORM_VERSION` in `config.py`; every new row is stamped with it.
- **Detector thresholds:** `anomaly.py` constants; `DETECTOR_VERSION` is stored on each alert.
- **SOPs:** drop updated markdown in `data/raw/sops/` (or `seed_sops/` for the demo), run
  `make eval`; the conflict check runs automatically.
- **Prompts or model:** run `make eval PROVIDER=ollama`; the gate uses a 0.05 tolerance for real
  models because small models are not perfectly repeatable.
- **Baselines:** only update in a reviewed change, with the compare table in the PR description.
