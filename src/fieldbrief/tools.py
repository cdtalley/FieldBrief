"""Tools the agent may call. Read tools only query; the single write tool records an approved
work-order update. Each tool opens its own SQLite connection (tools run in worker threads)."""

from __future__ import annotations

import json
import sqlite3
import statistics
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from fieldbrief.anomaly import nearby_work_orders
from fieldbrief.guardrails import READ, WRITE, ToolSpec, now
from fieldbrief.rag import SopIndex


@contextmanager
def _con(db: Path) -> Iterator[sqlite3.Connection]:
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


def _window_stats(con, sensor_id: str, start: str, end: str) -> dict:
    t0, t1 = datetime.fromisoformat(start), datetime.fromisoformat(end)
    before = [r[0] for r in con.execute(
        "SELECT value FROM sensor_readings WHERE sensor_id=? AND ts_utc>=? AND ts_utc<?",
        (sensor_id, (t0 - timedelta(hours=4)).isoformat(), start))]
    during = [r[0] for r in con.execute(
        "SELECT value FROM sensor_readings WHERE sensor_id=? AND ts_utc BETWEEN ? AND ?",
        (sensor_id, start, (t1 + timedelta(minutes=1)).isoformat()))]
    if not before or not during:
        return {"sensor_id": sensor_id, "available": False}
    base, cur = statistics.median(before), statistics.median(during)
    return {
        "sensor_id": sensor_id,
        "metric": sensor_id.split("-")[1],
        "available": True,
        "baseline_median": round(base, 2),
        "window_median": round(cur, 2),
        "window_min": round(min(during), 2),
        "window_max": round(max(during), 2),
        "delta": round(cur - base, 2),
        "delta_pct": round(100 * (cur - base) / base, 1) if base else None,
        "distinct_values_in_window": len(set(during)),
        "n_window": len(during),
    }


def make_tools(db: Path, index: SopIndex) -> dict[str, ToolSpec]:
    def lookup_asset(asset_id: str) -> dict:
        with _con(db) as con:
            r = con.execute("SELECT asset_id, name, type, lat, lon, zone, install_year,"
                            " criticality, source_file, content_hash FROM assets"
                            " WHERE asset_id=?", (asset_id,)).fetchone()
        if r is None:
            raise LookupError(f"unknown asset {asset_id}")
        return dict(r)

    def get_sensor_history(sensor_id: str, start: str, end: str) -> dict:
        with _con(db) as con:
            stats = _window_stats(con, sensor_id, start, end)
            t0 = datetime.fromisoformat(start)
            rows = con.execute(
                "SELECT ts_utc, value, source_file FROM sensor_readings WHERE sensor_id=? AND"
                " ts_utc BETWEEN ? AND ? ORDER BY ts_utc",
                (sensor_id, (t0 - timedelta(hours=4)).isoformat(), end)).fetchall()
        stats["points"] = [[r[0][11:16], r[1]] for r in rows]
        stats["sources"] = sorted({r[2] for r in rows})
        return stats

    def get_related_sensors(asset_id: str, exclude_sensor: str, start: str, end: str) -> list:
        prefix = asset_id.replace("-", "") + "-"
        with _con(db) as con:
            sids = [r[0] for r in con.execute(
                "SELECT DISTINCT sensor_id FROM sensor_readings WHERE sensor_id LIKE ?",
                (prefix + "%",)) if r[0] != exclude_sensor]
            return [_window_stats(con, s, start, end) for s in sorted(sids)]

    def search_work_orders(lat: float, lon: float, around_utc: str, radius_km: float = 1.0) -> list:
        with _con(db) as con:
            return nearby_work_orders(con, lat, lon, datetime.fromisoformat(around_utc),
                                      radius_km=radius_km)

    def search_sops(query: str, k: int = 4) -> list:
        return index.search(query, k=k)

    def submit_work_order_update(approval_id: int, draft: dict, approved_by: str) -> dict:
        with _con(db) as con:
            cur = con.execute(
                "INSERT INTO work_order_updates (approval_id, alert_id, action, target_wo,"
                " asset_id, priority, body_json, approved_by, written_at)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (approval_id, draft["alert_id"], draft["action"], draft.get("target_wo"),
                 draft["asset_id"], draft["priority"], json.dumps(draft), approved_by, now()))
            return {"update_id": cur.lastrowid, "status": "written"}

    specs = [
        ToolSpec("lookup_asset", lookup_asset, READ, "Asset registry record (type, location)."),
        ToolSpec("get_sensor_history", get_sensor_history, READ,
                 "Readings for one sensor around the alert, with baseline vs window stats."),
        ToolSpec("get_related_sensors", get_related_sensors, READ,
                 "Baseline vs window stats for the other sensors at the same asset."),
        ToolSpec("search_work_orders", search_work_orders, READ,
                 "Work orders within a radius of a point and +/-48h of a time."),
        ToolSpec("search_sops", search_sops, READ, "Search SOP sections; returns cited chunks."),
        ToolSpec("submit_work_order_update", submit_work_order_update, WRITE,
                 "Write an approved work-order update to the CMMS staging table."),
    ]
    return {s.name: s for s in specs}


READ_TOOLS = {"lookup_asset", "get_sensor_history", "get_related_sensors", "search_work_orders",
              "search_sops"}
DEFAULT_ALLOWLIST = READ_TOOLS | {"submit_work_order_update"}
