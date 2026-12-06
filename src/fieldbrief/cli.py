"""Command line: python -m fieldbrief <command>. Run `python -m fieldbrief -h` for help."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

from fieldbrief.config import PROJECT_ROOT, SEED, Paths


def _paths(args) -> Paths:
    return Paths(Path(args.root).resolve()).ensure()


def _llm(args, paths: Paths):
    from fieldbrief.llm import LLMClient

    client = LLMClient(provider=args.provider, model=args.model or "",
                       base_url=args.base_url or "", timeout_s=args.timeout,
                       cache_dir=None if args.no_cache else paths.runs / "llm_cache")
    if not client.is_mock and not client.reachable():
        msg = (f"{client.describe()} is not reachable at {client.base_url}.")
        if args.strict:
            sys.exit(msg + " (--strict set; exiting)")
        print(f"WARNING: {msg} Falling back to the rules engine; drafts will be marked degraded"
              " and escalated.", file=sys.stderr)
    return client


def cmd_generate(args) -> int:
    from fieldbrief.generate import generate

    incidents = generate(_paths(args), seed=args.seed, write_golden=args.write_golden)
    print(f"generated synthetic inputs (seed {args.seed}); {len(incidents)} planted incidents")
    return 0


def cmd_ingest(args) -> int:
    from fieldbrief.ingest import run_ingest

    dq = run_ingest(_paths(args))
    t = dq["totals"]
    print(f"ingested {t['sensor_rows_loaded']:,} sensor rows, {t['work_orders_loaded']} work "
          f"orders; quarantined {t['quarantined']} {t['quarantine_by_reason']}; "
          f"rows missing provenance: {t['rows_missing_provenance']}")
    print("  report: reports/data_quality.md")
    return 0


def cmd_detect(args) -> int:
    from fieldbrief.anomaly import run_detect

    alerts = run_detect(_paths(args))
    groups = {a.group_id for a in alerts}
    rec = sum(a.kind == "recovery" for a in alerts)
    print(f"detected {len(alerts)} alerts ({rec} labeled recovery) in {len(groups)} incident "
          "groups; report: reports/alerts.md")
    return 0


def cmd_rag_eval(args) -> int:
    from fieldbrief.rag import build_index, find_threshold_conflicts, retrieval_metrics

    paths = _paths(args)
    queries = [json.loads(x) for x in (paths.evals / "retrieval_queries.jsonl").read_text()
               .splitlines() if x.strip()]
    rows = {}
    for strategy in ("fixed", "structure"):
        idx = build_index(paths.sops, strategy)
        rows[strategy] = {**retrieval_metrics(idx, queries), "chunks": len(idx.chunks)}
    conflicts = find_threshold_conflicts(paths.sops)
    lines = ["# Retrieval eval (synthetic SOPs)", "",
             f"{len(queries)} labeled queries. A hit counts only if it comes from the labeled SOP"
             " and contains the answer phrase.", "",
             "| chunking | chunks | recall@1 | recall@3 | MRR |", "|---|---|---|---|---|"]
    for s, m in rows.items():
        lines.append(f"| {s} | {m['chunks']} | {m['recall@1']:.3f} | {m['recall@3']:.3f} | "
                     f"{m['mrr']:.3f} |")
    lines += ["", "## SOP conflicts found", ""]
    for c in conflicts:
        lines.append(f"- **{c['topic']}**: " + "; ".join(
            f"{r['chunk_id']} ({r['revision']}): \"{r['quote']}\"" for r in c["rules"]))
        lines.append(f"  - {c['recommendation']}")
    (paths.reports / "retrieval_eval.md").write_text("\n".join(lines) + "\n")
    (paths.reports / "retrieval_eval.json").write_text(json.dumps(
        {"results": rows, "conflicts": conflicts}, indent=2))
    for s, m in rows.items():
        print(f"retrieval [{s:9}] recall@1={m['recall@1']:.3f} recall@3={m['recall@3']:.3f} "
              f"MRR={m['mrr']:.3f} ({m['chunks']} chunks)")
    for c in conflicts:
        print(f"SOP conflict: {c['topic']}: "
              + " vs ".join(f"{r['doc_id']} {r['psi']} psi/{r['minutes']} min" for r in c["rules"]))
    return 0


def _load_alerts(paths: Paths):
    from fieldbrief.anomaly import load_alerts

    con = sqlite3.connect(paths.db)
    alerts = load_alerts(con)
    con.close()
    return alerts


def cmd_triage(args) -> int:
    from fieldbrief.agent import Agent, AgentConfig
    from fieldbrief.guardrails import Tracer, render_draft

    paths = _paths(args)
    alerts = _load_alerts(paths)
    if args.alert_id:
        chosen = [a for a in alerts if a.alert_id == args.alert_id]
        if not chosen:
            sys.exit(f"no alert {args.alert_id}")
    else:  # one alert per incident group: the strongest non-recovery signal
        best: dict = {}
        for a in alerts:
            if a.kind == "recovery":
                continue
            score = 99.0 if a.kind == "flatline" else abs(a.peak_z)
            if a.group_id not in best or score > best[a.group_id][0]:
                best[a.group_id] = (score, a)
        chosen = [v[1] for v in best.values()]
        if args.limit:
            chosen = chosen[: args.limit]
    run_id = time.strftime("triage-%Y%m%d-%H%M%S")
    tracer = Tracer(paths.traces / f"{run_id}.jsonl", run_id)
    llm = _llm(args, paths)
    interactive = args.interactive and sys.stdin.isatty()
    if args.interactive and not interactive:
        print("stdin is not a terminal: approvals are auto-denied and queued", file=sys.stderr)
    agent = Agent(paths, llm, AgentConfig(planner=args.planner, interactive=interactive),
                  tracer=tracer)
    results = []
    for a in chosen:
        r = agent.triage(a)
        results.append(r)
        if args.verbose and r.draft:
            print(render_draft(r.draft) + "\n")
    print(f"\n{'alert':8} {'asset':7} {'diagnosis':18} {'P':2} {'action':9} {'esc':4} "
          f"{'approval':9} ms")
    for r in results:
        d = r.draft or {}
        print(f"{r.alert_id:8} {d.get('asset_id', '-'):7} {d.get('diagnosis', 'ERROR'):18} "
              f"{d.get('priority', '-')!s:2} {d.get('action', '-'):9} "
              f"{'yes' if d.get('needs_human_review') else '':4} "
              f"{r.approval.get('status', '-'):9} {r.latency_ms:.0f}")
    print(f"\ntrace: {tracer.path.relative_to(paths.root)}  ({len(tracer.events)} events)")
    pending = sum(r.approval.get("status") == "pending" for r in results)
    if pending:
        print(f"{pending} drafts waiting for a human: python -m fieldbrief approvals list")
    return 0


def cmd_approvals(args) -> int:
    from fieldbrief.agent import AgentConfig
    from fieldbrief.guardrails import Approval, ToolRegistry, Tracer, decide, render_draft
    from fieldbrief.rag import build_index
    from fieldbrief.tools import make_tools

    paths = _paths(args)
    con = sqlite3.connect(paths.db)
    con.row_factory = sqlite3.Row
    if args.action == "list":
        rows = con.execute("SELECT * FROM approval_queue WHERE status='pending'"
                           " ORDER BY approval_id").fetchall()
        for r in rows:
            d = json.loads(r["draft_json"])
            flag = " ESCALATE" if d["needs_human_review"] else ""
            print(f"#{r['approval_id']:<4} {r['alert_id']} {d['asset_id']:7} {d['diagnosis']:18}"
                  f" P{d['priority']} {d['action']}{flag}")
        print(f"{len(rows)} pending")
        return 0
    row = con.execute("SELECT * FROM approval_queue WHERE approval_id=?", (args.id,)).fetchone()
    if row is None or row["status"] != "pending":
        sys.exit(f"approval #{args.id} not found or not pending")
    draft = json.loads(row["draft_json"])
    if args.action == "show":
        print(render_draft(draft))
        return 0
    who = args.reviewer
    if args.action == "deny":
        decide(con, args.id, False, who, args.note or "denied via CLI")
        print(f"approval #{args.id} denied")
        return 0
    decide(con, args.id, True, who, args.note or "approved via CLI")
    tracer = Tracer(paths.traces / "approvals.jsonl", "approvals")
    registry = ToolRegistry(make_tools(paths.db, build_index(paths.sops)),
                            AgentConfig().allowlist, tracer)
    res = registry.call("submit_work_order_update",
                        {"approval_id": args.id, "draft": draft, "approved_by": who},
                        trace_id=row["trace_id"], correlation_id=row["alert_id"], step=99,
                        approval=Approval(True, args.id, who))
    print(f"approval #{args.id} approved by {who}; work-order update {res['update_id']} written")
    return 0


def cmd_eval(args) -> int:
    from fieldbrief.agent import AgentConfig
    from fieldbrief.evals import gate, load_golden, render_compare, render_report, run_eval

    paths = _paths(args)
    llm = _llm(args, paths)
    golden = load_golden(paths.evals / "golden_alerts.jsonl")
    tag = llm.provider if args.planner == "rules" else f"{llm.provider}-llmplanner"
    after = run_eval(paths, llm, AgentConfig(planner=args.planner), golden, f"{tag}_after")
    (paths.reports / f"eval_{tag}.json").write_text(json.dumps(after, indent=2))
    (paths.reports / f"eval_{tag}.md").write_text(render_report(after))
    m = after["metrics"]
    print(f"eval [{after['provider']}] n={m['n_cases']} diagnosis={m['diagnosis_accuracy']:.1%} "
          f"macroF1={m['diagnosis_macro_f1']:.1%} tools={m['tool_call_accuracy']:.1%} "
          f"citations={m['citation_support_rate']:.1%} escalation={m['escalation_rate']:.1%} "
          f"completion={m['task_completion_rate']:.1%} p50={m['latency_p50_ms']}ms")
    if args.compare:
        var = args.compare_variable
        before_cfg = (AgentConfig(planner=args.planner, related_context=False)
                      if var == "related_context"
                      else AgentConfig(planner=args.planner, prompt_version="v1"))
        before = run_eval(paths, llm, before_cfg, golden, f"{tag}_before")
        change = "False -> True" if var == "related_context" else "v1 -> v2"
        text = render_compare(before, after, f"{var}: {change}")
        (paths.reports / f"compare_{tag}_{var}.md").write_text(text)
        print(text)
    baseline_path = paths.evals / f"baseline_{tag}.json"
    if args.update_baseline:
        baseline_path.write_text(json.dumps({"provider": after["provider"], "metrics": m},
                                            indent=2) + "\n")
        print(f"baseline updated: {baseline_path.relative_to(paths.root)}")
    if args.gate:
        if not baseline_path.exists():
            print(f"GATE: no baseline at {baseline_path.name}; run with --update-baseline first")
            return 1
        base = json.loads(baseline_path.read_text())["metrics"]
        tol = 0.0 if llm.is_mock else args.tolerance
        problems = gate(m, base, tol)
        if problems:
            print("GATE FAILED (regression vs baseline):\n  " + "\n  ".join(problems))
            return 1
        print(f"GATE PASSED vs {baseline_path.name} (tolerance {tol})")
    return 0


def cmd_demo(args) -> int:
    t0 = time.perf_counter()
    args.write_golden = False
    args.seed = SEED
    steps = [("1/6 generate messy synthetic inputs", cmd_generate),
             ("2/6 ingest + clean with provenance", cmd_ingest),
             ("3/6 detect anomalies, join assets + work orders", cmd_detect),
             ("4/6 retrieval eval over SOPs", cmd_rag_eval),
             ("5/6 agent triage (non-interactive: writes queued for approval)", cmd_triage),
             ("6/6 golden-set eval + before/after + regression gate", cmd_eval)]
    args.alert_id, args.limit, args.interactive, args.verbose = None, None, False, False
    args.compare, args.gate, args.update_baseline = True, True, False
    args.compare_variable, args.tolerance = "related_context", 0.05
    for title, fn in steps:
        print(f"\n=== {title} ===")
        rc = fn(args)
        if rc:
            return rc
    paths = _paths(args)
    con = sqlite3.connect(paths.db)
    row = con.execute("SELECT draft_json FROM approval_queue WHERE status='pending' AND"
                      " draft_json LIKE '%SOP conflict%' LIMIT 1").fetchone() or con.execute(
        "SELECT draft_json FROM approval_queue WHERE status='pending' LIMIT 1").fetchone()
    if row:
        from fieldbrief.guardrails import render_draft

        print("\n=== sample draft (waiting in the approval queue) ===")
        print(render_draft(json.loads(row[0])))
    print(f"\ndemo finished in {time.perf_counter() - t0:.1f}s (provider: {args.provider})")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="fieldbrief", description=__doc__)
    p.add_argument("--root", default=str(PROJECT_ROOT), help="project root (data/, reports/)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def llm_flags(sp):
        sp.add_argument("--provider", choices=["mock", "ollama", "openai"], default="mock",
                        help="mock = deterministic rules (default); ollama/openai = local server")
        sp.add_argument("--model", default=None)
        sp.add_argument("--base-url", default=None)
        sp.add_argument("--timeout", type=float, default=120.0)
        sp.add_argument("--planner", choices=["rules", "llm"], default="rules")
        sp.add_argument("--strict", action="store_true", help="fail if the LLM is unreachable")
        sp.add_argument("--no-cache", action="store_true")

    g = sub.add_parser("generate", help="write seeded synthetic raw inputs")
    g.add_argument("--seed", type=int, default=SEED)
    g.add_argument("--write-golden", action="store_true", help="rewrite evals/golden_alerts.jsonl")
    g.set_defaults(fn=cmd_generate)
    sub.add_parser("ingest", help="clean + load into SQLite with provenance").set_defaults(
        fn=cmd_ingest)
    sub.add_parser("detect", help="anomaly detection -> alerts").set_defaults(fn=cmd_detect)
    sub.add_parser("rag-eval", help="retrieval metrics + SOP conflicts").set_defaults(
        fn=cmd_rag_eval)
    t = sub.add_parser("triage", help="run the agent on alerts")
    llm_flags(t)
    t.add_argument("--alert-id")
    t.add_argument("--limit", type=int)
    t.add_argument("--interactive", action="store_true", help="prompt to approve each write")
    t.add_argument("-v", "--verbose", action="store_true")
    t.set_defaults(fn=cmd_triage)
    a = sub.add_parser("approvals", help="review the approval queue")
    a.add_argument("action", choices=["list", "show", "approve", "deny"])
    a.add_argument("id", type=int, nargs="?")
    a.add_argument("--reviewer", default="ops-supervisor")
    a.add_argument("--note")
    a.set_defaults(fn=cmd_approvals)
    e = sub.add_parser("eval", help="golden-set eval, comparison, regression gate")
    llm_flags(e)
    e.add_argument("--compare", action="store_true", help="also run the one-variable 'before'")
    e.add_argument("--compare-variable", choices=["related_context", "prompt_version"],
                   default="related_context", help="the one variable the comparison changes")
    e.add_argument("--gate", action="store_true", help="exit 1 on regression vs baseline")
    e.add_argument("--update-baseline", action="store_true")
    e.add_argument("--tolerance", type=float, default=0.05, help="gate slack for real LLMs")
    e.set_defaults(fn=cmd_eval)
    d = sub.add_parser("demo", help="end-to-end run")
    llm_flags(d)
    d.set_defaults(fn=cmd_demo)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd in ("approve", "deny", "show") and args.id is None:
        sys.exit("approval id required")
    return args.fn(args)
