import json

import numpy as np
import pandas as pd

from fieldbrief.anomaly import detect_sensor, flatline_mask, load_alerts
from fieldbrief.geo import haversine_km
from fieldbrief.ingest import connect


def _series(values):
    ts = pd.date_range("2026-11-09", periods=len(values), freq="15min", tz="UTC")
    return pd.DataFrame({"ts": ts, "value": values})


def test_step_drop_is_detected():
    rng = np.random.default_rng(0)
    v = 62 + rng.normal(0, 0.6, 400)
    v[200:216] -= 20
    alerts = detect_sensor("PRV12-PRESS", _series(v))
    hits = [a for a in alerts if a.kind == "zscore"]
    assert hits and hits[0].direction == "drop" and hits[0].start_utc.startswith("2026-11-11T02:00")


def test_noise_alone_is_quiet():
    v = 62 + np.random.default_rng(1).normal(0, 0.6, 600)
    assert detect_sensor("PRV12-PRESS", _series(v)) == []


def test_flatline_rule():
    v = pd.Series([1.0, 2.0] + [5.0] * 10 + [3.0, 4.0])
    assert flatline_mask(v).sum() == 10


def test_haversine():
    assert abs(haversine_km(34.5, -84.9, 34.6, -84.9) - 11.12) < 0.05


def test_all_planted_incidents_detected_and_joined(built):
    con = connect(built.db)
    alerts = load_alerts(con)
    golden = [json.loads(x) for x in (built.evals / "golden_alerts.jsonl").open()]
    for g in golden:
        assert any(a.sensor_id == g["sensor_id"] and a.start_utc <= g["window_end_utc"]
                   and a.end_utc >= g["window_start_utc"] for a in alerts), g["case_id"]
    flushing = [a for a in alerts if any(w["type"] == "Flushing" for w in a.nearby_work_orders)]
    assert flushing, "geo/time join should attach flushing work orders to nearby alerts"
    assert all(w["distance_km"] <= 1.0 for a in alerts for w in a.nearby_work_orders)
