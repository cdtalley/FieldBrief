import shutil
from pathlib import Path

import pytest

from fieldbrief.anomaly import run_detect
from fieldbrief.config import PROJECT_ROOT, Paths
from fieldbrief.generate import generate
from fieldbrief.ingest import run_ingest


@pytest.fixture(scope="session")
def built(tmp_path_factory) -> Paths:
    """A full pipeline run (generate -> ingest -> detect) in a temp directory."""
    root = tmp_path_factory.mktemp("fieldbrief")
    paths = Paths(Path(root)).ensure()
    for name in ("golden_alerts.jsonl", "retrieval_queries.jsonl", "baseline_mock.json"):
        shutil.copy(PROJECT_ROOT / "evals" / name, paths.evals / name)
    generate(paths)
    run_ingest(paths)
    run_detect(paths)
    return paths
