"""Guardrails: tool allowlist, read/write separation, approval gate, timeouts, retries, and a
structured JSON trace for every step."""

from __future__ import annotations

import getpass
import json
import sqlite3
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

READ, WRITE = "read", "write"


class GuardrailViolation(RuntimeError):
    pass


class ToolTimeout(RuntimeError):
    pass


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def new_trace_id(alert_id: str) -> str:
    return f"tr-{alert_id}-{uuid.uuid4().hex[:8]}"


class Tracer:
    """Append-only JSONL trace. One line per step; every line carries trace_id and
    correlation_id (the alert id) so a whole triage can be reassembled from logs."""

    def __init__(self, path: Path | None, run_id: str):
        self.path, self.run_id = path, run_id
        self.events: list[dict] = []
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)

    def event(self, **fields) -> dict:
        ev = {"ts": now(), "run_id": self.run_id, **fields}
        self.events.append(ev)
        if self.path:
            with self.path.open("a") as f:
                f.write(json.dumps(ev, default=str) + "\n")
        return ev


@dataclass
class ToolSpec:
    name: str
    fn: Callable[..., object]
    mode: str  # READ or WRITE
    description: str
    timeout_s: float = 5.0
    retries: int = 1


@dataclass
class Approval:
    approved: bool
    approval_id: int | None
    decided_by: str
    reason: str = ""


@dataclass
class ToolRegistry:
    specs: dict[str, ToolSpec]
    allowlist: set[str]
    tracer: Tracer
    calls: list[dict] = field(default_factory=list)
    _pool: ThreadPoolExecutor = field(default_factory=lambda: ThreadPoolExecutor(max_workers=4))

    def describe(self) -> list[dict]:
        return [{"name": s.name, "mode": s.mode, "description": s.description}
                for s in self.specs.values() if s.name in self.allowlist]

    def call(self, name: str, args: dict, *, trace_id: str, correlation_id: str, step: int,
             approval: Approval | None = None):
        base = {"trace_id": trace_id, "correlation_id": correlation_id, "step": step,
                "kind": "tool_call", "tool": name}
        spec = self.specs.get(name)
        if spec is None or name not in self.allowlist:
            self.tracer.event(**base, status="blocked", reason="tool not on allowlist")
            raise GuardrailViolation(f"tool {name!r} is not on the allowlist")
        if spec.mode == WRITE and not (approval and approval.approved):
            self.tracer.event(**base, status="blocked", reason="write requires human approval")
            raise GuardrailViolation(f"write tool {name!r} called without human approval")
        for attempt in range(1, spec.retries + 2):
            t0 = time.perf_counter()
            try:
                result = self._pool.submit(spec.fn, **args).result(timeout=spec.timeout_s)
            except FutureTimeout:
                err = f"timed out after {spec.timeout_s}s"
            except (ConnectionError, TimeoutError, sqlite3.OperationalError) as e:
                err = f"{type(e).__name__}: {e}"  # transient: retry
            except Exception as e:  # permanent: log and stop
                self.tracer.event(**base, status="error", attempt=attempt, error=repr(e))
                self.calls.append({"tool": name, "args": args, "ok": False})
                raise
            else:
                ms = round((time.perf_counter() - t0) * 1000, 1)
                self.tracer.event(**base, status="ok", attempt=attempt, latency_ms=ms,
                                  mode=spec.mode, args=_short(args), result=_summary(result))
                self.calls.append({"tool": name, "args": args, "ok": True})
                return result
            ms = round((time.perf_counter() - t0) * 1000, 1)
            self.tracer.event(**base, status="error", attempt=attempt, latency_ms=ms, error=err)
            time.sleep(0.05 * attempt)
        self.calls.append({"tool": name, "args": args, "ok": False})
        raise ToolTimeout(f"{name} failed after {spec.retries + 1} attempts: {err}")


def _short(args: dict) -> dict:
    return {k: (v if len(str(v)) < 120 else str(v)[:117] + "...") for k, v in args.items()}


def _summary(result) -> object:
    if isinstance(result, list):
        return {"items": len(result)}
    if isinstance(result, dict):
        return {k: v for k, v in result.items() if not isinstance(v, list | dict)} or "dict"
    return str(result)[:120]


class ApprovalGate:
    """Every write goes through here. Interactive: ask on the terminal. Non-interactive: the
    write is denied now and the draft waits in the approval queue for a human."""

    def __init__(self, db: Path, interactive: bool, input_fn: Callable[[str], str] = input):
        self.db, self.interactive, self.input_fn = db, interactive, input_fn

    def request(self, draft: dict, alert_id: str, trace_id: str) -> Approval:
        con = sqlite3.connect(self.db)
        cur = con.execute(
            "INSERT INTO approval_queue (alert_id, trace_id, created_at, status, draft_json)"
            " VALUES (?,?,?,?,?)", (alert_id, trace_id, now(), "pending", json.dumps(draft)))
        approval_id = cur.lastrowid
        con.commit()
        if not self.interactive:
            con.close()
            return Approval(False, approval_id, "auto-deny", "non-interactive mode; queued")
        print(render_draft(draft))
        answer = self.input_fn(f"Approve write for approval #{approval_id}? [y/N] ").strip()
        ok = answer.lower() in {"y", "yes"}
        decide(con, approval_id, ok, getpass.getuser(), "terminal prompt")
        con.close()
        return Approval(ok, approval_id, getpass.getuser(), "terminal prompt")


def decide(con: sqlite3.Connection, approval_id: int, approved: bool, who: str, note: str) -> None:
    con.execute("UPDATE approval_queue SET status=?, decided_by=?, decided_at=?, note=?"
                " WHERE approval_id=?",
                ("approved" if approved else "denied", who, now(), note, approval_id))
    con.commit()


def render_draft(d: dict) -> str:
    lines = [
        f"--- DRAFT work-order {d['action'].upper()} ({d.get('target_wo') or 'new'}) ---",
        f"asset: {d['asset_id']}  priority: P{d['priority']}  diagnosis: {d['diagnosis']} "
        f"(confidence {d['confidence']:.2f})",
        f"title: {d['title']}",
        f"summary: {d['summary']}",
    ]
    lines += [f"  - {a}" for a in d["recommended_actions"]]
    lines.append(f"citations: {', '.join(d['citations'])}")
    if d.get("sop_conflicts"):
        lines.append(f"SOP CONFLICT: {d['sop_conflicts']}")
    if d["needs_human_review"]:
        lines.append(f"ESCALATE: {'; '.join(d['escalation_reasons'])}")
    return "\n".join(lines)
