import json

from fieldbrief.agent import AgentConfig
from fieldbrief.evals import gate, load_golden, macro_f1, run_eval
from fieldbrief.llm import LLMClient


def test_gate_flags_regressions_only():
    base = {"task_completion_rate": 1.0, "detection_recall": 1.0, "diagnosis_accuracy": 0.9,
            "tool_call_accuracy": 1.0, "citation_support_rate": 0.9,
            "hallucinated_citation_rate": 0.0}
    assert gate(dict(base), base, 0.0) == []
    worse = {**base, "diagnosis_accuracy": 0.85, "hallucinated_citation_rate": 0.1}
    problems = gate(worse, base, 0.0)
    assert len(problems) == 2
    assert gate(worse, base, 0.11) == []


def test_macro_f1():
    assert macro_f1([("main_break", "main_break"), ("pump_trip", "pump_trip")]) == 1.0
    assert macro_f1([("main_break", "pump_trip"), ("pump_trip", "pump_trip")]) < 1.0


def test_mock_eval_matches_committed_baseline_and_variable_matters(built):
    golden = load_golden(built.evals / "golden_alerts.jsonl")
    llm = LLMClient("mock")
    after = run_eval(built, llm, AgentConfig(related_context=True), golden, "t_after")
    before = run_eval(built, llm, AgentConfig(related_context=False), golden, "t_before")
    base = json.loads((built.evals / "baseline_mock.json").read_text())["metrics"]
    assert gate(after["metrics"], base, 0.0) == []
    assert after["metrics"]["n_cases"] == 20
    assert before["metrics"]["diagnosis_accuracy"] < after["metrics"]["diagnosis_accuracy"]
