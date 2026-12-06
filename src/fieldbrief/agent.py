"""The triage agent: alert in, drafted work-order update out (never written without a human).

Flow per alert:
  plan tools -> run read tools (allowlisted, timed, retried, traced) -> summarize evidence ->
  diagnose (rules engine in mock mode, local LLM otherwise) -> pull the SOP procedure ->
  draft the work-order update -> escalation checks -> approval gate for the write.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from fieldbrief.anomaly import Alert
from fieldbrief.config import DIAGNOSES, SOP_FOR_DIAGNOSIS, Paths
from fieldbrief.guardrails import (
    Approval,
    ApprovalGate,
    GuardrailViolation,
    ToolRegistry,
    ToolTimeout,
    Tracer,
    new_trace_id,
)
from fieldbrief.llm import LLMClient, LLMUnavailable
from fieldbrief.rag import SopIndex, build_index, find_threshold_conflicts
from fieldbrief.tools import DEFAULT_ALLOWLIST, make_tools

PRIORITY = {"main_break": 1, "prv_failure": 1, "pump_trip": 2, "pump_bearing_wear": 3,
            "sensor_fault": 4, "planned_flushing": 5}
PROCEDURE_QUERY = {
    "main_break": "main break dispatch criteria field crew work order priority",
    "pump_trip": "pump trip restart work order priority",
    "prv_failure": "PRV failure high pressure work order priority",
    "pump_bearing_wear": "vibration alert level bearing response inspection work order",
    "planned_flushing": "flushing triage rule flow alarm annotate planned activity",
    "sensor_fault": "sensor fault instrumentation work order calibrate",
}
ACTIONS = {
    "main_break": ["Dispatch distribution crew to the zone; notify on-call supervisor",
                   "Isolate the segment using the nearest valves",
                   "Check customer pressure against the 20 psi boil-water threshold"],
    "pump_trip": ["Check VFD fault code and suction pressure before restart",
                  "Restart lead pump once from SCADA; start standby if it fails",
                  "Escalate to electrical if this is the second trip in 24h"],
    "prv_failure": ["Dispatch to the PRV vault; throttle or isolate the failed valve",
                    "Inspect the pilot assembly (most common cause of failed-open PRVs)"],
    "pump_bearing_wear": ["Open PM inspection within 72h; attach 7-day vibration trend",
                          "Run standby pump if vibration is at or above 7.1 mm/s"],
    "planned_flushing": ["Annotate the alarm as planned flushing; no crew dispatch",
                         "Log any discolored-water calls against the flushing work order"],
    "sensor_fault": ["Open instrumentation work order to calibrate or replace transmitter",
                     "Do not dispatch an operations crew"],
}
WO_TYPE_HINTS = {"main_break": ("CM", "Customer Complaint"), "pump_trip": ("CM",),
                 "prv_failure": ("CM",), "pump_bearing_wear": ("PM", "Inspection"),
                 "sensor_fault": ("Inspection",), "planned_flushing": ("Flushing",)}

SYSTEM_PROMPT = """You are a triage assistant in a water utility control room.
Use ONLY the evidence and SOP excerpts provided. Pick exactly one diagnosis from:
main_break, pump_trip, prv_failure, sensor_fault, pump_bearing_wear, planned_flushing.
Reply with a JSON object with keys:
"diagnosis" (string), "confidence" (number 0-1), "priority" (integer 1-5, 1 = most urgent),
"summary" (one or two sentences), "recommended_actions" (list of short strings),
"citations" (list of SOP chunk ids from the excerpts, like "SOP-101#3")."""

# v2 adds a label glossary (paraphrasing the SOP signatures) and states each change in words.
LABEL_GLOSSARY = """
What each diagnosis looks like:
- main_break: zone pressure FELL sharply while zone flow ROSE.
- pump_trip: at a pump station, flow FELL to near zero, discharge pressure FELL and vibration FELL.
- prv_failure: downstream pressure at a PRV ROSE well above normal (above 80 psi).
- sensor_fault: one sensor repeats exactly the same value (flatline) while related sensors look
  normal.
- pump_bearing_wear: vibration ROSE while flow and pressure stayed normal.
- planned_flushing: zone flow ROSE a lot with only a small pressure dip, and an open flushing
  work order is nearby."""


@dataclass
class AgentConfig:
    related_context: bool = True  # the one variable in the before/after comparison
    planner: str = "rules"  # "rules" or "llm" (LLM picks tools; code fills arguments)
    sop_k: int = 4
    prompt_version: str = "v2"  # "v1" = raw numbers only; "v2" = glossary + changes in words
    interactive: bool = False
    dry_run: bool = False  # evals: build the draft, skip the approval queue entirely
    allowlist: set[str] = field(default_factory=lambda: set(DEFAULT_ALLOWLIST))


@dataclass
class TriageResult:
    alert_id: str
    trace_id: str
    draft: dict | None
    tools_called: list[str]
    approval: dict
    latency_ms: float
    degraded: bool
    error: str | None = None


class Agent:
    def __init__(self, paths: Paths, llm: LLMClient, config: AgentConfig | None = None,
                 index: SopIndex | None = None, tracer: Tracer | None = None,
                 input_fn=input):
        self.paths, self.llm = paths, llm
        self.config = config or AgentConfig()
        self.index = index or build_index(paths.sops, "structure")
        self.conflicts = find_threshold_conflicts(paths.sops)
        self.tracer = tracer or Tracer(paths.traces / "triage.jsonl", "adhoc")
        self.tools = make_tools(paths.db, self.index)
        self.gate = ApprovalGate(paths.db, self.config.interactive, input_fn)
        self.llm_down = False

    # -- planning --------------------------------------------------------------------------
    def plan(self, alert: Alert, ctx: dict) -> list[str]:
        if self.config.planner == "llm" and not self.llm.is_mock and not self.llm_down:
            try:
                return self._llm_plan(alert, ctx)
            except (LLMUnavailable, ValueError) as e:
                self._degrade(ctx, f"llm planner failed: {e}")
        steps = ["lookup_asset", "get_sensor_history"]
        if self.config.related_context and alert.metric != "VIB":
            steps.append("get_related_sensors")
        return steps + ["search_work_orders", "search_sops"]

    def _llm_plan(self, alert: Alert, ctx: dict) -> list[str]:
        registry = ctx["registry"]
        tool_list = "\n".join(f"- {t['name']} ({t['mode']}): {t['description']}"
                              for t in registry.describe() if t["mode"] == "read")
        user = (f"Alert: {alert.sensor_id} {alert.kind} {alert.direction} at {alert.asset_id}.\n"
                f"Available read tools:\n{tool_list}\n"
                'Reply as JSON: {"tools": [tool names in the order to call them]}')
        out = self.llm.complete_json("You plan tool calls for an alert-triage agent.", user)
        ctx["step"] += 1
        self.tracer.event(trace_id=ctx["trace_id"], correlation_id=alert.alert_id,
                          step=ctx["step"], kind="llm_call", name="plan", status="ok",
                          output=out)
        names = [str(n) for n in out.get("tools", [])]
        order = ["lookup_asset", "get_sensor_history", "get_related_sensors",
                 "search_work_orders", "search_sops"]
        return [n for n in order if n in names] + [n for n in names if n not in order]

    # -- main entry ------------------------------------------------------------------------
    def triage(self, alert: Alert) -> TriageResult:
        t0 = time.perf_counter()
        trace_id = new_trace_id(alert.alert_id)
        registry = ToolRegistry(self.tools, self.config.allowlist, self.tracer)
        ctx = {"trace_id": trace_id, "registry": registry, "step": 0, "degraded": False,
               "reasons": [], "outputs": {}}
        self._log(ctx, alert, kind="start", sensor_id=alert.sensor_id, provider=self.llm.describe(),
                  config={"related_context": self.config.related_context,
                          "planner": self.config.planner})
        try:
            for name in self.plan(alert, ctx):
                ctx["outputs"][name] = self._call(ctx, alert, name, self._args(name, alert))
            ev = self._evidence(alert, ctx["outputs"])
            diag = self._diagnose(alert, ev, ctx)
            proc = self._call(ctx, alert, "search_sops",
                              {"query": PROCEDURE_QUERY[diag["diagnosis"]], "k": 2})
            draft = self._draft(alert, ev, diag, proc, ctx)
            approval = self._approve(alert, draft, ctx)
            err = None
        except (GuardrailViolation, ToolTimeout, LookupError) as e:
            draft, approval, err = None, {"status": "not_requested"}, str(e)
            self._log(ctx, alert, kind="failed", status="error", error=err)
        ms = round((time.perf_counter() - t0) * 1000, 1)
        self._log(ctx, alert, kind="end", status="ok" if draft else "error", latency_ms=ms)
        return TriageResult(alert.alert_id, trace_id, draft,
                            [c["tool"] for c in registry.calls], approval, ms, ctx["degraded"],
                            err)

    # -- helpers ---------------------------------------------------------------------------
    def _log(self, ctx: dict, alert: Alert, **fields) -> None:
        ctx["step"] += 1
        self.tracer.event(trace_id=ctx["trace_id"], correlation_id=alert.alert_id,
                          step=ctx["step"], **fields)

    def _call(self, ctx: dict, alert: Alert, name: str, args: dict):
        ctx["step"] += 1
        return ctx["registry"].call(name, args, trace_id=ctx["trace_id"],
                                    correlation_id=alert.alert_id, step=ctx["step"])

    def _args(self, name: str, a: Alert) -> dict:
        window = {"start": a.start_utc, "end": a.end_utc}
        return {
            "lookup_asset": {"asset_id": a.asset_id},
            "get_sensor_history": {"sensor_id": a.sensor_id, **window},
            "get_related_sensors": {"asset_id": a.asset_id, "exclude_sensor": a.sensor_id,
                                    **window},
            "search_work_orders": {"lat": a.lat, "lon": a.lon, "around_utc": a.start_utc},
            "search_sops": {"query": signature_query(a), "k": self.config.sop_k},
        }.get(name, {})

    def _degrade(self, ctx: dict, reason: str) -> None:
        ctx["degraded"] = True
        ctx["reasons"].append(reason)

    def _evidence(self, a: Alert, out: dict) -> dict:
        hist = out.get("get_sensor_history", {})
        related = {r["metric"]: r for r in out.get("get_related_sensors", []) if r["available"]}
        wos = out.get("search_work_orders", [])
        flushing = [w for w in wos if (w["type"] == "Flushing" or "flush" in w["notes"].lower())
                    and w["status"] in ("open", "in_progress") and w["opened_utc"] <= a.start_utc]
        return {"history": hist, "related": related, "work_orders": wos,
                "flushing_orders": flushing, "sops": out.get("search_sops", []),
                "asset": out.get("lookup_asset", {})}

    def _diagnose(self, a: Alert, ev: dict, ctx: dict) -> dict:
        if not self.llm.is_mock and not self.llm_down:
            try:
                d = self._llm_diagnose(a, ev, ctx)
                if d:
                    # Second opinion: if the transparent rules disagree, a human decides.
                    rules = rules_diagnose(a, ev)["diagnosis"]
                    if rules != d["diagnosis"]:
                        ctx["reasons"].append(f"model and rules disagree (rules: {rules})")
                    return d
            except LLMUnavailable as e:
                self.llm_down = True  # don't hammer a dead server for every alert
                self._degrade(ctx, f"LLM unavailable, used rules engine: {e}")
        d = rules_diagnose(a, ev)
        # Cite the retrieved excerpt that supports the conclusion (else the top hit).
        doc = SOP_FOR_DIAGNOSIS[d["diagnosis"]]
        support = [s for s in ev["sops"] if s["doc_id"] == doc] or ev["sops"][:1]
        d["citations"] = [support[0]["chunk_id"]] if support else []
        d["source"] = "rules"
        self._log(ctx, a, kind="decision", name="diagnose", source="rules",
                  diagnosis=d["diagnosis"], confidence=d["confidence"])
        return d

    def _llm_diagnose(self, a: Alert, ev: dict, ctx: dict) -> dict | None:
        v2 = self.config.prompt_version == "v2"
        system = SYSTEM_PROMPT + (LABEL_GLOSSARY if v2 else "")
        user = render_evidence(a, ev, in_words=v2)
        for attempt in (1, 2):
            t0 = time.perf_counter()
            try:
                out = self.llm.complete_json(system, user)
            except ValueError as e:
                out, problem = None, f"unparseable output: {e}"
            else:
                problem = None if out.get("diagnosis") in DIAGNOSES else (
                    f"invalid diagnosis {out.get('diagnosis')!r}")
            self._log(ctx, a, kind="llm_call", name="diagnose", attempt=attempt,
                      status="ok" if not problem else "invalid", error=problem,
                      latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                      model=self.llm.describe(), output=out)
            if not problem:
                allowed = {s["chunk_id"] for s in ev["sops"]}
                cites = [str(c) for c in out.get("citations", []) if isinstance(c, str | int)]
                try:
                    conf = float(out.get("confidence", 0.5))
                except (TypeError, ValueError):
                    conf = 0.5
                prio = out.get("priority")
                return {
                    "diagnosis": out["diagnosis"],
                    "confidence": max(0.0, min(1.0, conf)),
                    "priority": prio if isinstance(prio, int) and 1 <= prio <= 5 else None,
                    "summary": str(out.get("summary", ""))[:400],
                    "actions": [str(x)[:160] for x in out.get("recommended_actions", [])][:5],
                    "citations": [c for c in cites if c in allowed],
                    "hallucinated_citations": [c for c in cites if c not in allowed],
                    "source": "llm",
                }
            user += f"\n\nYour previous reply was rejected ({problem}). Reply with valid JSON."
        self._degrade(ctx, "LLM output invalid twice; used rules engine")
        return None

    def _draft(self, a: Alert, ev: dict, diag: dict, proc: list, ctx: dict) -> dict:
        dx = diag["diagnosis"]
        citations = list(dict.fromkeys(diag["citations"] + [p["chunk_id"] for p in proc[:1]]))
        hist = ev["history"]
        priority = PRIORITY[dx]
        if dx == "pump_bearing_wear" and hist.get("window_max", 0) >= 7.1:
            priority = 2
        target, action = None, "create"
        if dx == "planned_flushing" and ev["flushing_orders"]:
            target, action = ev["flushing_orders"][0]["wo_id"], "annotate"
        else:
            same = [w for w in ev["work_orders"] if w["asset_id"] == a.asset_id
                    and w["status"] != "closed" and w["type"] in WO_TYPE_HINTS[dx]]
            if same:
                target, action = same[0]["wo_id"], "update"
        reasons = list(ctx["reasons"])
        conflict_note = None
        if self.conflicts and dx in ("main_break", "pump_trip") and a.asset_id.startswith("PRV"):
            c = self.conflicts[0]
            press = hist if a.metric == "PRESS" else ev["related"].get("PRESS", {})
            low = press.get("window_min")
            if low is not None and c["looser_psi"] <= low < c["stricter_psi"]:
                conflict_note = (f"min pressure {low} psi is between SOP thresholds: "
                                 + " vs ".join(f"{r['doc_id']} {r['psi']} psi/{r['minutes']} min"
                                               for r in c["rules"]))
                reasons.append("SOP conflict applies: " + conflict_note)
                citations += [r["chunk_id"] for r in c["rules"] if r["chunk_id"] not in citations]
        if diag["confidence"] < 0.6:
            reasons.append(f"low confidence ({diag['confidence']:.2f})")
        if diag.get("hallucinated_citations"):
            reasons.append(f"model cited unknown sources {diag['hallucinated_citations']}")
        wo_refs = [w["wo_id"] for w in ev["work_orders"][:5]]
        return {
            "alert_id": a.alert_id,
            "asset_id": a.asset_id,
            "asset_name": a.asset_name,
            "action": action,
            "target_wo": target,
            "priority": priority,
            "diagnosis": dx,
            "confidence": round(diag["confidence"], 2),
            "title": f"{dx.replace('_', ' ').title()} suspected at {a.asset_name}",
            "summary": diag.get("summary") or default_summary(a, ev, dx),
            "evidence": evidence_bullets(a, ev),
            "recommended_actions": diag.get("actions") or ACTIONS[dx],
            "citations": citations,
            "related_work_orders": wo_refs,
            "sop_conflicts": conflict_note,
            "needs_human_review": bool(reasons),
            "escalation_reasons": reasons,
            "diagnosis_source": diag["source"],
            "hallucinated_citations": diag.get("hallucinated_citations", []),
        }

    def _approve(self, a: Alert, draft: dict, ctx: dict) -> dict:
        if self.config.dry_run:
            self._log(ctx, a, kind="approval", status="skipped", reason="eval dry run")
            return {"status": "skipped"}
        appr: Approval = self.gate.request(draft, a.alert_id, ctx["trace_id"])
        self._log(ctx, a, kind="approval", status="approved" if appr.approved else "denied",
                  approval_id=appr.approval_id, decided_by=appr.decided_by, reason=appr.reason)
        if appr.approved:
            res = ctx["registry"].call(
                "submit_work_order_update",
                {"approval_id": appr.approval_id, "draft": draft, "approved_by": appr.decided_by},
                trace_id=ctx["trace_id"], correlation_id=a.alert_id, step=ctx["step"] + 1,
                approval=appr)
            return {"status": "written", "approval_id": appr.approval_id, **res}
        return {"status": "pending" if appr.decided_by == "auto-deny" else "denied",
                "approval_id": appr.approval_id}


def signature_query(a: Alert) -> str:
    words = {"PRESS": "pressure", "FLOW": "flow", "VIB": "vibration"}[a.metric]
    if a.direction == "flat":
        return f"{words} sensor same reading flatline stuck"
    return f"{words} {'rise high spike' if a.direction == 'spike' else 'drop low falls'} signature"


def rules_diagnose(a: Alert, ev: dict) -> dict:
    """The deterministic 'mock LLM': transparent rules that mirror the SOP signatures."""
    hist, rel = ev["history"], ev["related"]
    flushing = bool(ev["flushing_orders"])
    drop = -(hist.get("delta") or 0.0)

    def out(dx: str, conf: float) -> dict:
        return {"diagnosis": dx, "confidence": conf}

    if a.direction == "flat" or hist.get("distinct_values_in_window", 99) <= 1:
        return out("sensor_fault", 0.9 if rel else 0.75)
    if a.metric == "VIB":
        return out("pump_bearing_wear", 0.85) if a.direction == "spike" else out("pump_trip", 0.6)
    if a.metric == "PRESS":
        if a.direction == "spike":
            return out("prv_failure", 0.85)
        if flushing and drop < 10:
            return out("planned_flushing", 0.8)
        flow = rel.get("FLOW")
        if flow is None:
            return out("main_break", 0.55)  # single-sensor view: a guess
        if flow["delta_pct"] <= -50:
            return out("pump_trip", 0.9)
        return out("main_break", 0.85 if flow["delta_pct"] >= 20 else 0.5)
    # FLOW
    press = rel.get("PRESS")
    if a.direction == "spike":
        if flushing and (press is None or press["delta"] > -10):
            return out("planned_flushing", 0.85 if press else 0.7)
        if press and press["delta"] <= -10:
            return out("main_break", 0.85)
        return out("main_break", 0.5)
    return out("pump_trip", 0.9 if press and press["delta"] <= -10 else 0.6)


def evidence_bullets(a: Alert, ev: dict) -> list[str]:
    h = ev["history"]
    b = [f"{a.sensor_id}: {a.kind} {a.direction}, peak |z|={abs(a.peak_z)}, window median "
         f"{h.get('window_median')} vs 4h baseline {h.get('baseline_median')} "
         f"(min {h.get('window_min')}, max {h.get('window_max')})"]
    for _, r in sorted(ev["related"].items()):
        b.append(f"related {r['sensor_id']}: {r['baseline_median']} -> {r['window_median']} "
                 f"({r['delta_pct']:+}%)")
    for w in ev["flushing_orders"][:2]:
        b.append(f"open flushing order {w['wo_id']} {w['distance_km']} km away: {w['notes'][:60]}")
    return b


def default_summary(a: Alert, ev: dict, dx: str) -> str:
    h = ev["history"]
    return (f"{a.sensor_id} at {a.asset_name} went from {h.get('baseline_median')} to "
            f"{h.get('window_median')} starting {a.start_utc[:16]} UTC; pattern matches "
            f"{dx.replace('_', ' ')}.")


def describe_change(name: str, stats: dict) -> str:
    if stats.get("distinct_values_in_window", 99) <= 1:
        return f"{name} stayed at exactly {stats.get('window_median')} (no change at all: flatline)"
    delta, pct = stats.get("delta") or 0.0, stats.get("delta_pct") or 0.0
    verb = "ROSE" if delta > 0 else "FELL"
    if abs(pct) < 5:
        verb = "was roughly unchanged"
        return f"{name} {verb} ({stats.get('baseline_median')} -> {stats.get('window_median')})"
    return (f"{name} {verb} from {stats.get('baseline_median')} to {stats.get('window_median')} "
            f"({pct:+}%)")


def render_evidence(a: Alert, ev: dict, in_words: bool = False) -> str:
    h = ev["history"]
    lines = [
        f"ALERT {a.alert_id}: sensor {a.sensor_id} ({a.metric}) at {a.asset_id} "
        f"({ev['asset'].get('type', '?')}, {a.asset_name}); {a.kind} {a.direction}; "
        f"start {a.start_utc} UTC; peak z {a.peak_z}.",
        f"Sensor stats: 4h baseline median {h.get('baseline_median')}, window median "
        f"{h.get('window_median')}, min {h.get('window_min')}, max {h.get('window_max')}, "
        f"distinct values in window {h.get('distinct_values_in_window')}.",
    ]
    names = {"PRESS": "pressure (psi)", "FLOW": "flow (gpm)", "VIB": "vibration (mm/s)"}
    if in_words:
        lines.append("Change on the alerting sensor: " + describe_change(names[a.metric], h))
        lines += ["Change on related sensor: " + describe_change(names[r["metric"]], r)
                  for r in ev["related"].values()]
        if ev["flushing_orders"]:
            lines.append(f"Open flushing work order nearby: {ev['flushing_orders'][0]['wo_id']}")
    if ev["related"]:
        lines.append("Related sensors at the same asset:")
        lines += [f"- {r['sensor_id']}: {r['baseline_median']} -> {r['window_median']} "
                  f"({r['delta_pct']:+}%)" for r in ev["related"].values()]
    else:
        lines.append("Related sensors: not checked.")
    lines.append("Work orders within 1 km and 48h:")
    lines += [f"- {w['wo_id']} [{w['type']}, {w['status']}, opened {w['opened_utc'][:16]}, "
              f"{w['distance_km']} km]: {w['notes'][:90]}" for w in ev["work_orders"][:6]] or [
        "- none"]
    lines.append("SOP excerpts:")
    lines += [f"[{s['chunk_id']}] {s['text'][:420]}" for s in ev["sops"]]
    return "\n".join(lines)
