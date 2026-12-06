import json

from fieldbrief.config import PROJECT_ROOT
from fieldbrief.rag import (
    build_index,
    chunk_structure,
    find_threshold_conflicts,
    retrieval_metrics,
)


def test_structure_chunks_keep_title_and_heading(built):
    text = (built.sops / "SOP-101-low-pressure-main-break.md").read_text()
    chunks = chunk_structure("SOP-101", text)
    assert [c.chunk_id for c in chunks][:3] == ["SOP-101#1", "SOP-101#2", "SOP-101#3"]
    assert chunks[2].text.startswith("SOP-101 Low Pressure and Main Break Response > 3. Dispatch")


def test_search_returns_citable_chunks(built):
    hits = build_index(built.sops).search("vibration danger level shutdown", k=3)
    assert hits[0]["chunk_id"] == "SOP-104#1"
    assert {"chunk_id", "doc_id", "score", "text"} <= set(hits[0])


def test_conflict_between_sops_is_surfaced(built):
    conflicts = find_threshold_conflicts(built.sops)
    assert len(conflicts) == 1
    psi = sorted(r["psi"] for r in conflicts[0]["rules"])
    assert psi == [35, 40]


def test_retrieval_metrics_and_structure_beats_fixed(built):
    queries = [json.loads(x) for x in (PROJECT_ROOT / "evals/retrieval_queries.jsonl").open()]
    s = retrieval_metrics(build_index(built.sops, "structure"), queries)
    f = retrieval_metrics(build_index(built.sops, "fixed"), queries)
    assert 0 <= s["mrr"] <= 1 and s["recall@1"] <= s["recall@3"]
    assert s["mrr"] >= f["mrr"]
