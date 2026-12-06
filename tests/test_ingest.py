import json
import sqlite3
from datetime import UTC, datetime

import pytest

from fieldbrief.config import PROJECT_ROOT, Paths
from fieldbrief.generate import generate
from fieldbrief.ingest import (
    normalize_asset_id,
    normalize_sensor_id,
    parse_sensor_ts,
    parse_wo_date,
    to_canonical,
)


def test_generator_is_deterministic_and_matches_committed_golden(tmp_path):
    a = generate(Paths(tmp_path / "a").ensure())
    b = generate(Paths(tmp_path / "b").ensure())
    assert [i.golden() for i in a] == [i.golden() for i in b]
    committed = [json.loads(x) for x in (PROJECT_ROOT / "evals/golden_alerts.jsonl").open()]
    assert [i.golden() for i in a] == committed
    for name in ("scada_north_export.csv", "work_orders_export.csv"):
        assert (tmp_path / "a/data/raw" / name).read_bytes() == (
            tmp_path / "b/data/raw" / name).read_bytes()


@pytest.mark.parametrize("raw", ["PS01-PRESS", " ps01-press ", "PS01_PRESS", "ps01_press"])
def test_sensor_id_normalization(raw):
    assert normalize_sensor_id(raw) == "PS01-PRESS"


@pytest.mark.parametrize("raw,expected", [("ps01", "PS-01"), ("PS 01", "PS-01"),
                                          ("prv-12", "PRV-12"), ("HYD 302", "HYD-302"),
                                          ("pump 1", None)])
def test_asset_id_normalization(raw, expected):
    assert normalize_asset_id(raw) == expected


def test_kpa_converted_to_psi():
    v, unit, converted = to_canonical(427.5, "kPa", "PRESS")
    assert unit == "psi" and converted and abs(v - 62.0) < 0.05
    with pytest.raises(ValueError):
        to_canonical(10, "psi", "FLOW")


def test_timezones_normalized_to_utc():
    utc = parse_sensor_ts("2026-11-10T05:00:00Z", "scada_north_export.csv")
    local = parse_sensor_ts("11/10/2026 00:00", "scada_south_export.csv")  # EST = UTC-5
    offset = parse_sensor_ts("2026-11-10T00:00:00-05:00", "historian_backfill.csv")
    assert utc == local == offset == datetime(2026, 11, 10, 5, tzinfo=UTC)
    with pytest.raises(ValueError, match="missing_timestamp"):
        parse_sensor_ts("", "scada_north_export.csv")


@pytest.mark.parametrize("raw", ["11/10/2026 08:15", "2026-11-10T08:15", "Nov 10 2026 08:15AM",
                                 "10-Nov-26 08:15"])
def test_work_order_date_formats(raw):
    dt, date_only, _ = parse_wo_date(raw)
    assert dt == datetime(2026, 11, 10, 13, 15, tzinfo=UTC) and not date_only


def test_provenance_on_every_record_and_quality_report(built):
    con = sqlite3.connect(built.db)
    for table in ("sensor_readings", "work_orders", "assets"):
        missing = con.execute(
            f"SELECT COUNT(*) FROM {table} WHERE source_file IS NULL OR source_row IS NULL OR "
            "loaded_at IS NULL OR content_hash IS NULL OR transform_version IS NULL").fetchone()[0]
        assert missing == 0, table
    # duplicates are gone: one row per sensor per instant (enforced by the primary key)
    dup = con.execute("SELECT COUNT(*) FROM (SELECT sensor_id, ts_utc FROM sensor_readings "
                      "GROUP BY 1, 2 HAVING COUNT(*) > 1)").fetchone()[0]
    assert dup == 0
    # all pressures are psi after conversion (south export was kPa)
    assert con.execute("SELECT MAX(value) FROM sensor_readings WHERE metric='PRESS'").fetchone()[
        0] < 150
    reasons = {r[0] for r in con.execute("SELECT DISTINCT reason FROM quarantine")}
    assert {"missing_timestamp", "bad_value"} <= reasons
    dq = json.loads((built.reports / "data_quality.json").read_text())
    assert dq["sources"]["work_orders_export.csv"]["asset_ids_geo_inferred"] > 0
    assert dq["sensor_dedupe"]["cross_source_duplicates_resolved"] > 0
