import json
import sqlite3
import time

import pytest

from fieldbrief.agent import Agent, AgentConfig
from fieldbrief.anomaly import load_alerts
from fieldbrief.guardrails import (
    READ,
    Approval,
    GuardrailViolation,
    ToolRegistry,
    ToolSpec,
    ToolTimeout,
    Tracer,
)
from fieldbrief.ingest import connect
from fieldbrief.llm import LLMClient


def _alert(paths, sensor="PRV12-PRESS", direction="drop"):
    con = connect(paths.db)
    return next(a for a in load_alerts(con) if a.sensor_id == sensor and a.direction == direction
                and a.kind == "zscore")


def test_non_interactive_triage_drafts_and_queues_but_never_writes(built):
    agent = Agent(built, LLMClient("mock"), AgentConfig(interactive=False),
                  tracer=Tracer(built.traces / "t.jsonl", "test"))
    res = agent.triage(_alert(built))
    assert res.draft and res.draft["diagnosis"] == "main_break"
    assert res.approval["status"] == "pending"
    con = sqlite3.connect(built.db)
    assert con.execute("SELECT COUNT(*) FROM work_order_updates WHERE approval_id=?",
                       (res.approval["approval_id"],)).fetchone()[0] == 0
    assert con.execute("SELECT status FROM approval_queue WHERE approval_id=?",
                       (res.approval["approval_id"],)).fetchone()[0] == "pending"
    events = [e for e in agent.tracer.events if e.get("trace_id") == res.trace_id]
    assert events and all(e["correlation_id"] == res.alert_id for e in events)
    assert [e["step"] for e in events] == sorted(e["step"] for e in events)
    assert all(e["tool"] != "submit_work_order_update" for e in events if "tool" in e)


def test_interactive_approval_writes_once(built):
    agent = Agent(built, LLMClient("mock"), AgentConfig(interactive=True),
                  tracer=Tracer(None, "test"), input_fn=lambda _: "y")
    res = agent.triage(_alert(built, "PS01-VIB", "spike"))
    assert res.approval["status"] == "written"
    con = sqlite3.connect(built.db)
    row = con.execute("SELECT alert_id, body_json FROM work_order_updates WHERE approval_id=?",
                      (res.approval["approval_id"],)).fetchone()
    assert row[0] == res.alert_id and json.loads(row[1])["diagnosis"] == "pump_bearing_wear"


def test_write_tool_blocked_without_approval_and_allowlist_enforced(built):
    agent = Agent(built, LLMClient("mock"), tracer=Tracer(None, "test"))
    reg = ToolRegistry(agent.tools, {"lookup_asset", "submit_work_order_update"}, agent.tracer)
    with pytest.raises(GuardrailViolation, match="approval"):
        reg.call("submit_work_order_update", {"approval_id": 1, "draft": {}, "approved_by": "x"},
                 trace_id="t", correlation_id="c", step=1)
    with pytest.raises(GuardrailViolation, match="allowlist"):
        reg.call("search_sops", {"query": "x"}, trace_id="t", correlation_id="c", step=2)
    with pytest.raises(GuardrailViolation, match="allowlist"):
        reg.call("delete_work_order", {}, trace_id="t", correlation_id="c", step=3,
                 approval=Approval(True, 1, "x"))
    assert [e["status"] for e in agent.tracer.events] == ["blocked"] * 3


def test_timeouts_are_retried_then_fail_cleanly():
    calls = []

    def slow():
        calls.append(1)
        time.sleep(0.5)

    tracer = Tracer(None, "test")
    reg = ToolRegistry({"slow": ToolSpec("slow", slow, READ, "", timeout_s=0.05, retries=1)},
                       {"slow"}, tracer)
    with pytest.raises(ToolTimeout):
        reg.call("slow", {}, trace_id="t", correlation_id="c", step=1)
    assert len(calls) == 2 and [e["attempt"] for e in tracer.events] == [1, 2]


def test_ollama_down_degrades_to_rules_and_escalates(built):
    llm = LLMClient("ollama", base_url="http://127.0.0.1:9", retries=0, timeout_s=0.5)
    agent = Agent(built, llm, AgentConfig(dry_run=True), tracer=Tracer(None, "test"))
    res = agent.triage(_alert(built))
    assert res.degraded and res.draft["diagnosis_source"] == "rules"
    assert res.draft["needs_human_review"]
    assert any("LLM unavailable" in r for r in res.draft["escalation_reasons"])


def test_sop_conflict_escalates_ambiguous_low_pressure(built):
    agent = Agent(built, LLMClient("mock"), AgentConfig(dry_run=True), tracer=Tracer(None, "t"))
    drafts = [agent.triage(a).draft for a in load_alerts(connect(built.db))
              if a.sensor_id.startswith("PRV") and a.metric == "PRESS" and a.direction == "drop"
              and a.kind == "zscore"]
    flagged = [d for d in drafts if d["sop_conflicts"]]
    assert flagged and all(d["needs_human_review"] for d in flagged)
    assert all({"SOP-101#3", "SOP-103#3"} <= set(d["citations"]) for d in flagged)


class FakeLLM(LLMClient):
    """Stands in for a local model so the LLM code path is tested without a server."""

    def __init__(self, replies):
        super().__init__("ollama")
        self.replies = list(replies)

    def complete_json(self, system, user):
        self.stats["calls"] += 1
        return self.replies.pop(0)


def test_llm_output_is_validated_and_unknown_citations_escalate(built):
    reply = {"diagnosis": "main_break", "confidence": 0.8, "priority": 1, "summary": "s",
             "recommended_actions": ["a"], "citations": ["SOP-101#2", "SOP-999#1"]}
    agent = Agent(built, FakeLLM([reply]), AgentConfig(dry_run=True), tracer=Tracer(None, "t"))
    d = agent.triage(_alert(built)).draft
    assert d["diagnosis_source"] == "llm" and "SOP-999#1" not in d["citations"]
    assert d["hallucinated_citations"] == ["SOP-999#1"] and d["needs_human_review"]


def test_invalid_llm_label_retried_then_falls_back_to_rules(built):
    bad = {"diagnosis": "gremlins", "citations": []}
    llm = FakeLLM([bad, bad])
    agent = Agent(built, llm, AgentConfig(dry_run=True), tracer=Tracer(None, "t"))
    res = agent.triage(_alert(built))
    assert llm.stats["calls"] == 2 and res.degraded
    assert res.draft["diagnosis_source"] == "rules"
