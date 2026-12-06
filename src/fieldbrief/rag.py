"""Local retrieval over SOP markdown: structure-aware chunking, TF-IDF, citations, and a
threshold-conflict check across documents. No embeddings service, no network."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

STOPWORDS = set(
    "a an and are as at be by for from has have if in into is it its of on or that the this to "
    "was were will with when what how does do should which who than then there their them".split()
)
TOKEN_RE = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")


@dataclass
class Chunk:
    chunk_id: str  # e.g. "SOP-101#3" (section number) or "SOP-101@0" (fixed window)
    doc_id: str
    title: str
    section: str
    text: str


def stem(tok: str) -> str:
    for suf in ("ing", "es", "ed", "s"):
        if len(tok) > 4 and tok.endswith(suf):
            return tok[: -len(suf)]
    return tok


def tokenize(text: str) -> list[str]:
    return [stem(t) for t in TOKEN_RE.findall(text.lower()) if t not in STOPWORDS]


def load_docs(sop_dir: Path) -> dict[str, str]:
    return {p.name.split("-")[0] + "-" + p.name.split("-")[1]: p.read_text()
            for p in sorted(sop_dir.glob("SOP-*.md"))}


def chunk_structure(doc_id: str, text: str) -> list[Chunk]:
    """One chunk per '## ' section. Each chunk carries the document title and section heading,
    so a chunk is understandable (and retrievable) on its own."""
    title = text.splitlines()[0].lstrip("# ").strip()
    chunks = []
    for part in re.split(r"(?m)^## ", text)[1:]:
        heading, _, body = part.partition("\n")
        num = heading.split(".")[0].strip()
        chunks.append(Chunk(f"{doc_id}#{num}", doc_id, title, heading.strip(),
                            f"{title} > {heading.strip()}\n{body.strip()}"))
    return chunks


def chunk_fixed(doc_id: str, text: str, size: int = 280) -> list[Chunk]:
    """Naive baseline: fixed character windows, no headings, no overlap."""
    title = text.splitlines()[0].lstrip("# ").strip()
    flat = re.sub(r"\s+", " ", text)
    return [Chunk(f"{doc_id}@{i // size}", doc_id, title, f"chars {i}-{i + size}",
                  flat[i : i + size]) for i in range(0, len(flat), size)]


class SopIndex:
    def __init__(self, chunks: list[Chunk]):
        self.chunks = chunks
        self.tfs = [Counter(tokenize(c.text)) for c in chunks]
        df = Counter(t for tf in self.tfs for t in tf)
        n = len(chunks)
        self.idf = {t: math.log((1 + n) / (1 + d)) + 1 for t, d in df.items()}
        self.vecs = [self._vec(tf) for tf in self.tfs]

    def _vec(self, tf: Counter) -> dict[str, float]:
        v = {t: (1 + math.log(c)) * self.idf.get(t, 0.0) for t, c in tf.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {t: x / norm for t, x in v.items()}

    def search(self, query: str, k: int = 3) -> list[dict]:
        q = self._vec(Counter(tokenize(query)))
        scored = []
        for c, v in zip(self.chunks, self.vecs, strict=True):
            s = sum(w * v.get(t, 0.0) for t, w in q.items())
            if s > 0:
                scored.append((s, c))
        scored.sort(key=lambda x: (-x[0], x[1].chunk_id))
        return [{"chunk_id": c.chunk_id, "doc_id": c.doc_id, "section": c.section,
                 "score": round(s, 3), "text": c.text} for s, c in scored[:k]]

    def get(self, chunk_id: str) -> Chunk | None:
        return next((c for c in self.chunks if c.chunk_id == chunk_id), None)


def build_index(sop_dir: Path, strategy: str = "structure") -> SopIndex:
    docs = load_docs(sop_dir)
    fn = chunk_structure if strategy == "structure" else chunk_fixed
    return SopIndex([c for doc_id, text in docs.items() for c in fn(doc_id, text)])


# --- Conflict detection -------------------------------------------------------------------

LOW_PRESSURE_RULE = re.compile(
    r"(?:pressure (?:stays|falls) below)\s+(\d+)\s*psi\s+for\s+(\d+)\s*minutes", re.I)


def find_threshold_conflicts(sop_dir: Path) -> list[dict]:
    """Find low-pressure dispatch rules across SOPs and report disagreements.

    This is deliberately narrow (one rule family) and transparent. A real engagement would turn
    every conflict into a question for the SOP owners, not pick a winner in code."""
    rules = []
    for doc_id, text in load_docs(sop_dir).items():
        for chunk in chunk_structure(doc_id, text):
            for m in LOW_PRESSURE_RULE.finditer(chunk.text):
                rules.append({"chunk_id": chunk.chunk_id, "doc_id": doc_id,
                              "psi": int(m.group(1)), "minutes": int(m.group(2)),
                              "quote": m.group(0), "revision": _revision(text)})
    if len({(r["psi"], r["minutes"]) for r in rules}) <= 1:
        return []
    return [{
        "topic": "low-pressure dispatch threshold",
        "rules": rules,
        "stricter_psi": max(r["psi"] for r in rules),
        "looser_psi": min(r["psi"] for r in rules),
        "recommendation": "Escalate readings between the two thresholds to a human and ask the "
                          "SOP owners to reconcile the documents.",
    }]


def _revision(text: str) -> str:
    m = re.search(r"Revision (\d+) \| Effective ([0-9-]+)", text)
    return f"rev {m.group(1)}, {m.group(2)}" if m else "unknown"


# --- Retrieval evaluation -----------------------------------------------------------------

def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def is_relevant(hit: dict, label: dict) -> bool:
    """A hit is relevant if it comes from a labeled doc and contains the answer phrase."""
    return any(hit["doc_id"] == r["doc_id"] and _norm(r["answer"]) in _norm(hit["text"])
               for r in label["relevant"])


def retrieval_metrics(index: SopIndex, queries: list[dict], ks=(1, 3)) -> dict:
    kmax = max(ks)
    hits_at = {k: 0 for k in ks}
    rr_total = 0.0
    per_query = []
    for q in queries:
        results = index.search(q["query"], k=kmax)
        rank = next((i + 1 for i, h in enumerate(results) if is_relevant(h, q)), None)
        for k in ks:
            hits_at[k] += int(rank is not None and rank <= k)
        rr_total += 1 / rank if rank else 0.0
        per_query.append({"qid": q["qid"], "rank": rank,
                          "top": [h["chunk_id"] for h in results]})
    n = len(queries)
    out = {f"recall@{k}": round(hits_at[k] / n, 3) for k in ks}
    out["mrr"] = round(rr_total / n, 3)
    out["n_queries"] = n
    out["per_query"] = per_query
    return out
