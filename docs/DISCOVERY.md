# Week-one discovery note: Riverbend Water alert triage

> **Fictional engagement, synthetic data.** Riverbend Water is not a real utility. This note
> shows how I would write up the first week of a forward-deployed engagement. Anything that
> would need a real customer measurement is marked *to measure*, not made up.

## 1. The ask, in the customer's words

"Our control room gets SCADA alarms all day. Operators spend too long working out which ones
are real, who to send, and whether somebody already opened a work order. Help field ops triage
sensor alerts faster without letting software dispatch crews on its own."

## 2. Stakeholders

| Who | Role in the project | What they care about |
|---|---|---|
| Distribution operations manager | Sponsor, signs off on scope | Fewer wasted truck rolls, faster response to real breaks |
| Control room supervisor (day + night) | Primary user, approves every write | Clear evidence, no surprise actions, works at 3 a.m. |
| Production / pump maintenance lead | Owns pump stations, vibration program | Bearing problems caught before failure |
| Instrumentation and controls tech | Owns transmitters and RTUs | Stuck sensors routed to I&C, not to ops crews |
| Water quality lead | Owns flushing program, boil-water decisions | Flushing not mistaken for breaks; 20 psi rule respected |
| CMMS administrator | Owns work orders | No duplicate or malformed work orders; audit trail |
| IT/OT security | Network and access | Read-only access to SCADA history; nothing writes to OT |
| GIS analyst | Asset locations | Asset registry coordinates are the source of truth |

## 3. Current workflow (as observed)

1. A SCADA alarm fires on the HMI (threshold alarms only, no context).
2. The operator opens trend screens for that tag, then for nearby tags, by hand.
3. The operator searches the CMMS for open work orders on that asset, often missing ones that
   were filed against a nearby hydrant or with no asset ID.
4. The operator flips through SOP binders (PDF) to decide who to call and at what priority.
5. The operator phones the on-call crew and types a work order.

Pain points heard: the same event raises several alarms (pressure, flow and vibration at one
station); planned hydrant flushing looks like a main break; South SCADA reports pressure in kPa
and local time while North reports psi and UTC; two SOPs disagree on when to dispatch for low
pressure.

## 4. Data sources and quality issues

All counts below come from running the pipeline on the synthetic data (seed 7). See
`reports/data_quality.md` after `make demo`.

| Source | What it is | Issues found | How the pipeline handles it |
|---|---|---|---|
| `scada_north_export.csv` | PS-01, PS-02, PRV-11 at 15-min | Inconsistent tag casing/spacing (784 rows), 38 exact duplicate lines, 26 blank timestamps, 11 non-numeric readings (`#ERR`, `NaN`, `--`), mixed unit casing | Normalize IDs, drop exact dupes, quarantine bad rows with a reason |
| `scada_south_export.csv` | PS-03, PRV-12, PRV-13 | Pressure in **kPa** (1,986 rows), **local time with no offset**, lowercase/underscore tags, 19 blank timestamps, 9 bad readings | Convert kPa to psi, local time to UTC, normalize IDs, quarantine |
| `historian_backfill.csv` | Re-export of one day from the historian | Timestamps with `-05:00` offsets; 471 rows duplicate SCADA rows at the same instant (max value difference 0.05) | Convert to UTC; SCADA wins over historian on the same sensor and instant |
| `work_orders_export.csv` | CMMS export | Five date formats (8 rows date-only), free-text notes with typos, asset IDs like `ps01` / `PS 01`, 13 rows with no asset ID but coordinates, 2 unresolvable, one repeated row | Parse all formats as local time, normalize IDs, infer asset by nearest asset within 300 m, dedupe on WO number |
| `asset_registry.csv` | GIS asset list with lat/lon | Clean; treated as reference data | Loaded as is, with provenance |
| SOPs (6 markdown docs) | Control room procedures | **SOP-101 (2019) says dispatch below 35 psi for 15 min; SOP-103 (2023) says below 40 psi for 10 min** | Retrieval cites both; agent escalates readings between 35 and 40 psi |

Every cleaned row carries `source_file`, `source_row`, `loaded_at`, `content_hash` and
`transform_version`. Rows that cannot be cleaned land in a `quarantine` table with a reason.
A three-hour communications gap on PS02-FLOW is reported, not filled.

## 5. Success KPIs (agreed definitions; baselines to measure in week 2)

| KPI | Definition | Why |
|---|---|---|
| Time to triaged draft | Alarm time to a draft work order in the approval queue | The operator's actual pain |
| Task completion rate | Share of alerts where the agent produced a valid draft | Reliability |
| Diagnosis agreement | Share of drafts where the supervisor kept the agent's diagnosis | Quality, measured by the user |
| Escalation rate | Share of drafts flagged for a human (low confidence, SOP conflict, model down) | Too low means overconfidence; too high means no help |
| Avoided false dispatches | Flow alarms closed as planned flushing with no crew sent | Direct cost |
| Duplicate work orders | Drafts that matched an existing open order instead of creating a new one | CMMS hygiene |
| Cost per task | Local compute only; no paid API | Budget and on-prem constraint |

The golden-set eval in this repo is the offline stand-in for "diagnosis agreement" until real
supervisor decisions are available.

## 6. Risks

- **OT safety.** The tool must never write to SCADA. It reads a historian replica and writes
  only to a CMMS staging table, and only after a named human approves.
- **Automation bias.** Operators may rubber-stamp drafts. Mitigation: evidence and citations in
  every draft, forced escalation when SOPs conflict, approval logged with the approver's name.
- **SOP conflict.** The 35 vs 40 psi rule is a policy question, not an engineering one. It goes
  to the SOP owners; until they decide, the agent escalates the gray zone.
- **Model availability on-prem.** A local model can be down or slow. The agent degrades to the
  rules engine, marks every draft degraded, and escalates it.
- **Data latency and gaps.** Historian exports can lag or drop data; gaps are reported, never
  interpolated into alerts.
- **Synthetic-to-real gap.** The detector and rules are tuned on synthetic data. Week 2 replays
  a month of real history with the supervisor before anyone relies on it.

## 7. Scope

**In scope (pilot):** read-only ingestion of SCADA history and the CMMS export; cleaning with
provenance; anomaly alerts joined to assets and nearby work orders; SOP retrieval with
citations; drafted work-order updates behind an approval queue; offline evals with a
regression gate; handoff runbook.

**Not in scope:** any write to SCADA or control setpoints; automatic crew dispatch; customer
notifications; replacing the CMMS; hydraulic modeling; real-time streaming (batch every 15
minutes is enough for the pilot); deciding which SOP is correct.

## 8. Open questions for week 2

1. Which SOP threshold wins for low pressure, and who owns that decision?
2. Can we get a month of real alarm history plus the supervisor's final dispositions as labels?
3. Where will the local model run (control room workstation, on-prem server), and who patches it?
4. What CMMS fields must a draft fill for the admin to accept it through the import API?
