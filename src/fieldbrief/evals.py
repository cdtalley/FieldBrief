"""Golden-set evals for the triage agent, a regression gate, and a one-variable comparison."""

from __future__ import annotations

import json
import sqlite3
import statistics
from dataclasses import replace
from pathlib import Path

from fieldbrief.agent import Agent, AgentConfig
from fieldbrief.anomaly import Alert, load_alerts
from fieldbrief.config import DIAGNOSES, Paths
from fieldbrief.guardrails import Tracer
from fieldbrief.llm import LLMClient
from fieldbrief.rag import build_index
from fieldbrief.tools import READ_TOOLS

GATED = ["task_completion_rate", "detection_recall", "diagnosis_accuracy", "tool_call_accuracy",
         "citation_support_rate"]
LOWER_IS_BETTER = ["hallucinated_citation_rate"]


def load_golden(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def match_alert(alerts: list[Alert], g: dict) -> Alert | None:
    for a in alerts:
        if (a.sensor_id == g["sensor_id"] and a.kind != "recovery"
                and a.start_utc <= g["window_end_utc"] and a.end_utc >= g["window_start_utc"]):
            return a
    return None


def macro_f1(pairs: list[tuple[str, str | None]]) -> float:
    f1s = []
    for label in DIAGNOSES:
        tp = sum(1 for y, p in pairs if y == label and p == label)
        fp = sum(1 for y, p in pairs if y != label and p == label)
        fn = sum(1 for y, p in pairs if y == label and p != label)
        if tp + fp + fn == 0:
            continue
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        f1s.append(2 * prec * rec / (prec + rec) if prec + rec else 0.0)
    return sum(f1s) / len(f1s) if f1s else 0.0


def run_eval(paths: Paths, llm: LLMClient, config: AgentConfig, golden: list[dict],
             label: str) -> dict:
    con = sqlite3.connect(paths.db)
    alerts = load_alerts(con)
    con.close()
    tracer = Tracer(paths.traces / f"eval_{label}.jsonl", f"eval-{label}")
    if tracer.path and tracer.path.exists():
        tracer.path.unlink()
    agent = Agent(paths, llm, replace(config, dry_run=True, interactive=False),
                  index=build_index(paths.sops), tracer=tracer)
    stats0 = dict(llm.stats)  # the client may be shared across runs; report this run only
    cases = []
    for g in golden:
        a = match_alert(alerts, g)
        row = {"case_id": g["case_id"], "expected": g["expected_diagnosis"],
               "sensor_id": g["sensor_id"], "detected": a is not None}
        if a is None:
            row.update(predicted=None, completed=False, tool_jaccard=0.0, tool_exact=False,
                       citation_supported=False, hallucinated=False, escalated=False,
                       latency_ms=None, degraded=False)
            cases.append(row)
            continue
        res = agent.triage(a)
        d = res.draft or {}
        called = {t for t in res.tools_called if t in READ_TOOLS}
        expected = set(g["expected_tools"])
        cite_docs = {c.split("#")[0] for c in d.get("citations", [])}
        row.update(
            alert_id=a.alert_id,
            predicted=d.get("diagnosis"),
            confidence=d.get("confidence"),
            completed=res.draft is not None,
            tools=sorted(called),
            tool_jaccard=len(called & expected) / len(called | expected),
            tool_exact=called == expected,
            citations=d.get("citations", []),
            citation_supported=g["expected_sop"] in cite_docs and not d.get(
                "hallucinated_citations"),
            hallucinated=bool(d.get("hallucinated_citations")),
            escalated=bool(d.get("needs_human_review")),
            escalation_reasons=d.get("escalation_reasons", []),
            latency_ms=res.latency_ms,
            degraded=res.degraded,
            trace_id=res.trace_id,
        )
        cases.append(row)
    n = len(cases)
    lat = sorted(c["latency_ms"] for c in cases if c["latency_ms"] is not None)
    metrics = {
        "n_cases": n,
        "task_completion_rate": sum(c["completed"] for c in cases) / n,
        "detection_recall": sum(c["detected"] for c in cases) / n,
        "diagnosis_accuracy": sum(c["predicted"] == c["expected"] for c in cases) / n,
        "diagnosis_macro_f1": macro_f1([(c["expected"], c["predicted"]) for c in cases]),
        "tool_call_accuracy": sum(c["tool_jaccard"] for c in cases) / n,
        "tool_exact_match_rate": sum(c["tool_exact"] for c in cases) / n,
        "citation_support_rate": sum(c["citation_supported"] for c in cases) / n,
        "hallucinated_citation_rate": sum(c["hallucinated"] for c in cases) / n,
        "escalation_rate": sum(c["escalated"] for c in cases) / n,
        "degraded_rate": sum(c["degraded"] for c in cases) / n,
        "latency_p50_ms": round(statistics.median(lat), 1) if lat else None,
        "latency_p95_ms": round(lat[min(len(lat) - 1, int(0.95 * len(lat)))], 1) if lat else None,
        "llm_calls": llm.stats["calls"] - stats0["calls"],
        "llm_cache_hits": llm.stats["cache_hits"] - stats0["cache_hits"],
        "est_tokens": (llm.stats["prompt_chars"] + llm.stats["completion_chars"]
                       - stats0["prompt_chars"] - stats0["completion_chars"]) // 4,
        "api_cost_usd": 0.0,  # local model or rules; compute cost is the user's own hardware
    }
    metrics = {k: round(v, 4) if isinstance(v, float) else v for k, v in metrics.items()}
    return {"label": label, "provider": llm.describe(),
            "config": {"related_context": config.related_context, "planner": config.planner,
                       "prompt_version": config.prompt_version},
            "metrics": metrics, "cases": cases}


def gate(current: dict, baseline: dict, tolerance: float) -> list[str]:
    """Return a list of regressions (empty list = pass)."""
    problems = []
    for k in GATED:
        if current[k] < baseline[k] - tolerance - 1e-9:
            problems.append(f"{k}: {baseline[k]:.3f} -> {current[k]:.3f}")
    for k in LOWER_IS_BETTER:
        if current[k] > baseline[k] + tolerance + 1e-9:
            problems.append(f"{k}: {baseline[k]:.3f} -> {current[k]:.3f} (lower is better)")
    return problems


def pct(x) -> str:
    return "-" if x is None else f"{x:.1%}"


def render_report(r: dict) -> str:
    m = r["metrics"]
    lines = [f"# Eval: {r['label']} ({r['provider']}) - synthetic data", "",
             f"Config: `{r['config']}`", "", "| metric | value |", "|---|---|"]
    for k, v in m.items():
        is_rate = k.endswith(("rate", "accuracy", "recall", "f1"))
        lines.append(f"| {k} | {pct(v) if is_rate else v} |")
    lines += ["", "| case | sensor | expected | predicted | tools ok | cited | escalated |",
              "|---|---|---|---|---|---|---|"]
    for c in r["cases"]:
        mark = "✅" if c["predicted"] == c["expected"] else "❌"
        lines.append(f"| {c['case_id']} | {c['sensor_id']} | {c['expected']} | {mark} "
                     f"{c['predicted']} | {'yes' if c['tool_exact'] else 'partial'} | "
                     f"{'yes' if c['citation_supported'] else 'no'} | "
                     f"{'yes' if c['escalated'] else ''} |")
    return "\n".join(lines) + "\n"


COMPARE_ROWS = ["diagnosis_accuracy", "diagnosis_macro_f1", "tool_call_accuracy",
                "citation_support_rate", "escalation_rate", "task_completion_rate",
                "latency_p50_ms"]


def render_compare(before: dict, after: dict, variable: str) -> str:
    lines = [f"# Before/after: one variable changed (`{variable}`) - synthetic data", "",
             f"Provider: {after['provider']}. Before = `{before['config']}`, "
             f"after = `{after['config']}`.", "",
             "| metric | before | after | delta |", "|---|---|---|---|"]
    for k in COMPARE_ROWS:
        b, a = before["metrics"][k], after["metrics"][k]
        if k.endswith("_ms"):
            lines.append(f"| {k} | {b} | {a} | {a - b:+.1f} |")
        else:
            lines.append(f"| {k} | {pct(b)} | {pct(a)} | {(a - b) * 100:+.1f} pts |")
    flips = [(x, y) for x, y in zip(before["cases"], after["cases"], strict=True)
             if (x["predicted"] == x["expected"]) != (y["predicted"] == y["expected"])]
    if before["metrics"]["llm_cache_hits"] or after["metrics"]["llm_cache_hits"]:
        lines += ["", "Note: some model replies came from the local response cache "
                  f"(before: {before['metrics']['llm_cache_hits']}, after: "
                  f"{after['metrics']['llm_cache_hits']} hits), so latency is not comparable."]
    lines += ["", f"Cases that changed correctness: {len(flips)}", ""]
    for x, y in flips:
        arrow = "fixed" if y["predicted"] == y["expected"] else "REGRESSED"
        lines.append(f"- {x['case_id']} ({x['expected']}): {x['predicted']} -> {y['predicted']}"
                     f" ({arrow})")
    return "\n".join(lines) + "\n"
