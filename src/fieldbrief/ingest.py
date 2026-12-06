"""Ingestion and cleaning with record-level provenance, plus a data-quality report.

Every cleaned row carries: source_file, source_row, loaded_at, content_hash (sha256 of the raw
line) and transform_version. Rows that cannot be cleaned go to `quarantine` with a reason,
never silently dropped.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path

from fieldbrief.config import KPA_PER_PSI, LOCAL_TZ, TRANSFORM_VERSION, Paths
from fieldbrief.geo import haversine_km

SENSOR_RE = re.compile(r"^(PS|PRV)(\d{2})-(PRESS|FLOW|VIB)$")
ASSET_RE = re.compile(r"^(PS|PRV|TNK|HYD)\s*-?\s*(\d+)$")
EXPECTED_UNIT = {"PRESS": "psi", "FLOW": "gpm", "VIB": "mm/s"}
WO_DATE_FORMATS = ["%m/%d/%Y %H:%M", "%Y-%m-%dT%H:%M", "%b %d %Y %I:%M%p", "%d-%b-%y %H:%M",
                   "%m/%d/%y"]
GEO_MATCH_KM = 0.3

SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_files (
  source_file TEXT PRIMARY KEY, sha256 TEXT, bytes INTEGER, rows INTEGER, loaded_at TEXT);
CREATE TABLE IF NOT EXISTS assets (
  asset_id TEXT PRIMARY KEY, name TEXT, type TEXT, lat REAL, lon REAL, zone TEXT,
  install_year INTEGER, criticality TEXT,
  source_file TEXT, source_row INTEGER, loaded_at TEXT, content_hash TEXT, transform_version TEXT);
CREATE TABLE IF NOT EXISTS sensor_readings (
  sensor_id TEXT, asset_id TEXT, metric TEXT, ts_utc TEXT, value REAL, unit TEXT,
  raw_sensor_id TEXT, raw_ts TEXT, raw_value TEXT, raw_unit TEXT,
  source_file TEXT, source_row INTEGER, loaded_at TEXT, content_hash TEXT, transform_version TEXT,
  PRIMARY KEY (sensor_id, ts_utc));
CREATE TABLE IF NOT EXISTS work_orders (
  wo_id TEXT PRIMARY KEY, asset_id TEXT, asset_source TEXT, opened_utc TEXT, date_only INTEGER,
  status TEXT, type TEXT, priority INTEGER, notes TEXT, location TEXT, lat REAL, lon REAL,
  source_file TEXT, source_row INTEGER, loaded_at TEXT, content_hash TEXT, transform_version TEXT);
CREATE TABLE IF NOT EXISTS quarantine (
  source_file TEXT, source_row INTEGER, reason TEXT, raw TEXT, loaded_at TEXT,
  transform_version TEXT);
CREATE TABLE IF NOT EXISTS approval_queue (
  approval_id INTEGER PRIMARY KEY AUTOINCREMENT, alert_id TEXT, trace_id TEXT, created_at TEXT,
  status TEXT, draft_json TEXT, decided_by TEXT, decided_at TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS work_order_updates (
  update_id INTEGER PRIMARY KEY AUTOINCREMENT, approval_id INTEGER, alert_id TEXT,
  action TEXT, target_wo TEXT, asset_id TEXT, priority INTEGER, body_json TEXT,
  approved_by TEXT, written_at TEXT);
"""

SOURCE_PRIORITY = {"scada_north_export.csv": 0, "scada_south_export.csv": 0,
                   "historian_backfill.csv": 1}


def connect(db: Path) -> sqlite3.Connection:
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    return con


def row_hash(cells: list[str]) -> str:
    return hashlib.sha256("\x1f".join(cells).encode()).hexdigest()[:16]


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalize_sensor_id(raw: str) -> str:
    return raw.strip().upper().replace("_", "-").replace(" ", "")


def normalize_asset_id(raw: str) -> str | None:
    m = ASSET_RE.match(raw.strip().upper())
    if not m:
        return None
    prefix, num = m.groups()
    width = 3 if prefix == "HYD" else 2
    return f"{prefix}-{int(num):0{width}d}"


def parse_sensor_ts(raw: str, source: str) -> datetime:
    raw = raw.strip()
    if not raw:
        raise ValueError("missing_timestamp")
    if source == "scada_south_export.csv":  # naive local time
        return datetime.strptime(raw, "%m/%d/%Y %H:%M").replace(tzinfo=LOCAL_TZ).astimezone(UTC)
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("ambiguous_timezone")
    return dt.astimezone(UTC)


def parse_wo_date(raw: str) -> tuple[datetime, bool, str]:
    raw = raw.strip()
    for fmt in WO_DATE_FORMATS:
        try:
            dt = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        return dt.replace(tzinfo=LOCAL_TZ).astimezone(UTC), fmt == "%m/%d/%y", fmt
    raise ValueError("unparseable_date")


def to_canonical(value: float, unit: str, metric: str) -> tuple[float, str, bool]:
    """Return (value, canonical unit, converted?)."""
    u = unit.strip().lower()
    if metric == "PRESS" and u == "kpa":
        return round(value / KPA_PER_PSI, 2), "psi", True
    if u != EXPECTED_UNIT[metric]:
        raise ValueError("unit_mismatch")
    return value, u, False


class Loader:
    def __init__(self, paths: Paths):
        self.paths = paths
        self.loaded_at = datetime.now(UTC).isoformat(timespec="seconds")
        self.dq: dict = {"transform_version": TRANSFORM_VERSION, "loaded_at": self.loaded_at,
                         "sources": {}}
        self.quarantine: list[tuple] = []

    def _register_file(self, con, path: Path, rows: int) -> None:
        con.execute("INSERT OR REPLACE INTO raw_files VALUES (?,?,?,?,?)",
                    (path.name, file_sha256(path), path.stat().st_size, rows, self.loaded_at))

    def _quarantine(self, src: str, row: int, reason: str, cells: list[str]) -> None:
        self.quarantine.append((src, row, reason, json.dumps(cells), self.loaded_at,
                                TRANSFORM_VERSION))

    def _prov(self, src: str, row: int, cells: list[str]) -> tuple:
        return (src, row, self.loaded_at, row_hash(cells), TRANSFORM_VERSION)

    def load_assets(self, con) -> None:
        path = self.paths.raw / "asset_registry.csv"
        with path.open() as f:
            rows = list(csv.reader(f))[1:]
        for i, r in enumerate(rows, start=2):
            con.execute("INSERT INTO assets VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (r[0], r[1], r[2], float(r[3]), float(r[4]), r[5], int(r[6]), r[7],
                         *self._prov(path.name, i, r)))
        self._register_file(con, path, len(rows))
        self.dq["sources"][path.name] = {"rows_read": len(rows), "rows_loaded": len(rows)}

    def load_sensors(self, con) -> None:
        known_assets = {r[0] for r in con.execute("SELECT asset_id FROM assets")}
        best: dict[tuple[str, str], tuple] = {}
        cross_dupes, max_diff = 0, 0.0
        for name in ("scada_north_export.csv", "scada_south_export.csv", "historian_backfill.csv"):
            path = self.paths.raw / name
            stats = Counter()
            seen_lines: set[str] = set()
            with path.open() as f:
                rows = list(csv.reader(f))[1:]
            for i, cells in enumerate(rows, start=2):
                stats["rows_read"] += 1
                raw_ts, raw_id, raw_val, raw_unit = cells
                line_key = "\x1f".join(cells)
                if line_key in seen_lines:
                    stats["exact_duplicates_dropped"] += 1
                    continue
                seen_lines.add(line_key)
                sid = normalize_sensor_id(raw_id)
                if sid != raw_id:
                    stats["sensor_ids_normalized"] += 1
                m = SENSOR_RE.match(sid)
                if not m:
                    self._quarantine(name, i, "unknown_sensor", cells)
                    stats["quarantined"] += 1
                    continue
                prefix, num, metric = m.groups()
                asset = f"{prefix}-{num}"
                try:
                    ts = parse_sensor_ts(raw_ts, name)
                    value = float(raw_val)
                    if not math.isfinite(value):
                        raise ValueError("bad_value")
                    value, unit, converted = to_canonical(value, raw_unit, metric)
                except ValueError as e:
                    reason = str(e) if str(e) in {"missing_timestamp", "unit_mismatch",
                                                  "ambiguous_timezone"} else "bad_value"
                    self._quarantine(name, i, reason, cells)
                    stats["quarantined"] += 1
                    stats[f"quarantined_{reason}"] += 1
                    continue
                if asset not in known_assets:
                    self._quarantine(name, i, "asset_not_in_registry", cells)
                    stats["quarantined"] += 1
                    continue
                stats["units_converted_kpa_to_psi"] += int(converted)
                if name == "scada_south_export.csv":
                    stats["timestamps_local_to_utc"] += 1
                elif name == "historian_backfill.csv":
                    stats["timestamps_offset_to_utc"] += 1
                key = (sid, ts.isoformat())
                rec = (sid, asset, metric, ts.isoformat(), value, unit, raw_id, raw_ts, raw_val,
                       raw_unit, *self._prov(name, i, cells))
                if key in best:
                    cross_dupes += 1
                    max_diff = max(max_diff, abs(best[key][4] - value))
                    if SOURCE_PRIORITY[name] >= SOURCE_PRIORITY[best[key][10]]:
                        continue
                best[key] = rec
            self._register_file(con, path, len(rows))
            self.dq["sources"][name] = dict(stats)
        con.executemany(f"INSERT INTO sensor_readings VALUES ({','.join('?' * 15)})",
                        list(best.values()))
        self.dq["sensor_dedupe"] = {
            "cross_source_duplicates_resolved": cross_dupes,
            "max_abs_value_diff_between_sources": round(max_diff, 3),
            "rule": "same sensor + same UTC instant; SCADA wins over historian",
        }

    def load_work_orders(self, con) -> None:
        path = self.paths.raw / "work_orders_export.csv"
        assets = [dict(r) for r in con.execute("SELECT asset_id, lat, lon FROM assets")]
        known = {a["asset_id"] for a in assets}
        stats, formats = Counter(), Counter()
        seen: set[str] = set()
        with path.open() as f:
            rows = list(csv.reader(f))[1:]
        for i, cells in enumerate(rows, start=2):
            stats["rows_read"] += 1
            wo, raw_asset, opened, status, wtype, prio, notes, loc, lat, lon = cells
            if wo in seen:
                stats["duplicate_wo_dropped"] += 1
                continue
            seen.add(wo)
            try:
                opened_utc, date_only, fmt = parse_wo_date(opened)
            except ValueError:
                self._quarantine(path.name, i, "unparseable_date", cells)
                stats["quarantined"] += 1
                continue
            formats[fmt] += 1
            stats["date_only_rows"] += int(date_only)
            lat_f = float(lat) if lat else None
            lon_f = float(lon) if lon else None
            asset = normalize_asset_id(raw_asset) if raw_asset.strip() else None
            source = "export"
            if asset and asset != raw_asset:
                stats["asset_ids_normalized"] += 1
            if asset and asset not in known:
                asset, source = None, "unknown_in_export"
            if asset is None and lat_f is not None:
                nearest = min(assets, key=lambda a: haversine_km(lat_f, lon_f, a["lat"], a["lon"]))
                if haversine_km(lat_f, lon_f, nearest["lat"], nearest["lon"]) <= GEO_MATCH_KM:
                    asset, source = nearest["asset_id"], "geo_inferred"
                    stats["asset_ids_geo_inferred"] += 1
            if asset is None:
                source = "unresolved"
                stats["asset_ids_unresolved"] += 1
            st = status.strip().lower()
            st = "in_progress" if st.startswith("in prog") else st
            con.execute(f"INSERT INTO work_orders VALUES ({','.join('?' * 17)})",
                        (wo, asset, source, opened_utc.isoformat(), int(date_only), st,
                         wtype.strip(), int(prio), notes.strip(), loc, lat_f, lon_f,
                         *self._prov(path.name, i, cells)))
            stats["rows_loaded"] += 1
        self._register_file(con, path, len(rows))
        stats_d = dict(stats)
        stats_d["date_formats_seen"] = dict(formats)
        self.dq["sources"][path.name] = stats_d


def gap_report(con) -> dict:
    out = {}
    for sid, n in con.execute("SELECT sensor_id, COUNT(*) FROM sensor_readings GROUP BY 1"):
        ts = [datetime.fromisoformat(r[0]) for r in con.execute(
            "SELECT ts_utc FROM sensor_readings WHERE sensor_id=? ORDER BY ts_utc", (sid,))]
        longest = max(((b - a).total_seconds() / 60 for a, b in pairwise(ts)),
                      default=0)
        expected = int((ts[-1] - ts[0]).total_seconds() // 900) + 1
        out[sid] = {"rows": n, "expected": expected, "completeness": round(n / expected, 4),
                    "longest_gap_min": int(longest)}
    return out


def run_ingest(paths: Paths) -> dict:
    paths.ensure()
    if paths.db.exists():
        paths.db.unlink()
    con = connect(paths.db)
    con.executescript(SCHEMA)
    loader = Loader(paths)
    loader.load_assets(con)
    loader.load_sensors(con)
    loader.load_work_orders(con)
    con.executemany("INSERT INTO quarantine VALUES (?,?,?,?,?,?)", loader.quarantine)
    dq = loader.dq
    dq["sensor_gaps"] = gap_report(con)
    dq["totals"] = {
        "sensor_rows_loaded": con.execute("SELECT COUNT(*) FROM sensor_readings").fetchone()[0],
        "work_orders_loaded": con.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0],
        "quarantined": len(loader.quarantine),
        "quarantine_by_reason": dict(Counter(q[2] for q in loader.quarantine)),
        "rows_missing_provenance": con.execute(
            "SELECT COUNT(*) FROM sensor_readings WHERE source_file IS NULL OR content_hash IS NULL"
            " OR transform_version IS NULL").fetchone()[0],
    }
    con.commit()
    con.close()
    (paths.reports / "data_quality.json").write_text(json.dumps(dq, indent=2))
    (paths.reports / "data_quality.md").write_text(render_dq_markdown(dq))
    return dq


def render_dq_markdown(dq: dict) -> str:
    t = dq["totals"]
    lines = [
        "# Data quality report (synthetic data)",
        "",
        f"Transform version `{dq['transform_version']}`, loaded {dq['loaded_at']} UTC.",
        "",
        f"- Sensor rows loaded: **{t['sensor_rows_loaded']:,}**",
        f"- Work orders loaded: **{t['work_orders_loaded']}**",
        f"- Quarantined rows: **{t['quarantined']}** {t['quarantine_by_reason']}",
        f"- Rows missing provenance: **{t['rows_missing_provenance']}**",
        f"- Cross-source duplicates resolved: "
        f"{dq['sensor_dedupe']['cross_source_duplicates_resolved']} (max value diff "
        f"{dq['sensor_dedupe']['max_abs_value_diff_between_sources']})",
        "",
        "## By source",
        "",
        "| source | stats |",
        "|---|---|",
    ]
    for src, st in dq["sources"].items():
        lines.append(f"| `{src}` | " + ", ".join(f"{k}={v}" for k, v in st.items()) + " |")
    lines += ["", "## Sensor completeness", "", "| sensor | rows | expected | completeness |"
              " longest gap (min) |", "|---|---|---|---|---|"]
    for sid, g in sorted(dq["sensor_gaps"].items()):
        flag = " ⚠" if g["longest_gap_min"] >= 120 else ""
        lines.append(f"| {sid} | {g['rows']} | {g['expected']} | {g['completeness']:.1%} | "
                     f"{g['longest_gap_min']}{flag} |")
    return "\n".join(lines) + "\n"


def by_sensor(con) -> dict[str, list[tuple[str, float]]]:
    out: dict[str, list] = defaultdict(list)
    for r in con.execute("SELECT sensor_id, ts_utc, value FROM sensor_readings ORDER BY 1, 2"):
        out[r[0]].append((r[1], r[2]))
    return out
