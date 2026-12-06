"""Interpretable anomaly detection: rolling (robust) z-score plus a flatline rule.

For each sensor we first remove the daily demand cycle (subtract the sensor's median value for
that 15-minute time-of-day slot across the week). On what is left, we compare each reading with
the median and MAD-based spread of the previous 4 hours (16 samples, not including the current
one). Median/MAD instead of mean/std keeps the baseline from being dragged by the first
anomalous samples, so step changes stay flagged. |z| >= Z_THRESHOLD for 3+ consecutive
samples opens an alert. A run of 8+ identical readings opens a flatline alert. Alerts are then
joined to the asset registry and to work orders near the asset (geo distance + time window).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from itertools import pairwise

import numpy as np
import pandas as pd

from fieldbrief.config import Paths
from fieldbrief.geo import haversine_km

WINDOW = 16
Z_THRESHOLD = 5.0
MERGE_GAP = 2  # same-direction segments this close are one alert
RECOVERY_HOURS = 6
MIN_CONSECUTIVE = 3
FLATLINE_RUN = 8
WO_RADIUS_KM = 1.0
WO_WINDOW_HOURS = 48

ALERT_SCHEMA = """
DROP TABLE IF EXISTS alerts;
CREATE TABLE alerts (
  alert_id TEXT PRIMARY KEY, sensor_id TEXT, asset_id TEXT, metric TEXT, kind TEXT,
  direction TEXT, start_utc TEXT, end_utc TEXT, n_points INTEGER, peak_z REAL,
  baseline_mean REAL, peak_value REAL, group_id TEXT, asset_name TEXT, lat REAL, lon REAL,
  nearby_work_orders TEXT, detector_version TEXT);
"""
DETECTOR_VERSION = f"rollz-w{WINDOW}-z{Z_THRESHOLD}-flat{FLATLINE_RUN}"


@dataclass
class Alert:
    alert_id: str
    sensor_id: str
    asset_id: str
    metric: str
    kind: str  # "zscore" | "flatline"
    direction: str  # "spike" | "drop" | "flat"
    start_utc: str
    end_utc: str
    n_points: int
    peak_z: float
    baseline_mean: float
    peak_value: float
    group_id: str = ""
    asset_name: str = ""
    lat: float = 0.0
    lon: float = 0.0
    nearby_work_orders: list[dict] = field(default_factory=list)

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Alert:
        d = dict(row)
        d.pop("detector_version", None)
        d["nearby_work_orders"] = json.loads(d["nearby_work_orders"] or "[]")
        return cls(**d)


def rolling_z(values: pd.Series, window: int = WINDOW) -> tuple[pd.Series, pd.Series]:
    """Robust z = (x - rolling median) / (1.4826 * rolling MAD), using only prior samples."""
    prev = values.shift(1)
    med = prev.rolling(window, min_periods=window // 2).median()
    mad = (prev - med).abs().rolling(window, min_periods=window // 2).median()
    # Never assume less spread than the sensor's typical noise over the whole period.
    floor = 1.4826 * (values - values.median()).abs().median()
    scale = (1.4826 * mad).clip(lower=floor)
    z = (values - med) / scale.where(scale > 1e-6)
    return z, med


def diurnal_profile(values: pd.Series) -> pd.Series:
    """Typical value for each 15-minute slot of the day (median across days)."""
    slot = values.index.hour * 4 + values.index.minute // 15
    return values.groupby(slot).transform("median")


def flatline_mask(values: pd.Series, run: int = FLATLINE_RUN) -> pd.Series:
    same = values.diff().abs().fillna(1) < 1e-9
    groups = (~same).cumsum()
    run_len = same.groupby(groups).transform("sum") + 1  # include the first value of the run
    return (run_len >= run) & (same | same.shift(-1, fill_value=False))


def _segments(mask: pd.Series) -> list[tuple[int, int]]:
    segs, start = [], None
    arr = mask.to_numpy()
    for i, flag in enumerate(arr):
        if flag and start is None:
            start = i
        elif not flag and start is not None:
            segs.append((start, i))
            start = None
    if start is not None:
        segs.append((start, len(arr)))
    return segs


def detect_sensor(sensor_id: str, df: pd.DataFrame) -> list[Alert]:
    """df: columns ts (datetime, UTC), value. Resampled onto the 15-minute grid first."""
    s = df.set_index("ts")["value"].sort_index().resample("15min").mean()
    asset = sensor_id.split("-")[0]
    asset_id = asset[:-2] + "-" + asset[-2:]
    metric = sensor_id.split("-")[1]
    flat = flatline_mask(s.dropna()).reindex(s.index, fill_value=False)
    profile = diurnal_profile(s.mask(flat))
    z, med = rolling_z((s - profile).mask(flat))  # stuck readings are not a valid baseline
    mean = profile + med  # expected value at each timestamp
    alerts: list[Alert] = []
    for lo, hi in _segments(flat):
        alerts.append(Alert("", sensor_id, asset_id, metric, "flatline", "flat",
                            s.index[lo].isoformat(), s.index[hi - 1].isoformat(), hi - lo, 0.0,
                            round(float(mean.iloc[lo]), 2), round(float(s.iloc[lo]), 2)))
    hot = (z.abs() >= Z_THRESHOLD) & ~flat
    segs: list[tuple[int, int]] = []
    for lo, hi in _segments(hot):
        sign = np.sign(np.nanmean(z.iloc[lo:hi].to_numpy()))
        if segs and lo - segs[-1][1] <= MERGE_GAP and sign == np.sign(
                np.nanmean(z.iloc[segs[-1][0]:segs[-1][1]].to_numpy())):
            segs[-1] = (segs[-1][0], hi)
        else:
            segs.append((lo, hi))
    for lo, hi in segs:
        if int(hot.iloc[lo:hi].sum()) < MIN_CONSECUTIVE:
            continue
        seg = z.iloc[lo:hi]
        k = int(np.nanargmax(seg.abs().to_numpy()))
        peak_z = float(seg.iloc[k])
        alerts.append(Alert("", sensor_id, asset_id, metric, "zscore",
                            "spike" if peak_z > 0 else "drop", s.index[lo].isoformat(),
                            s.index[hi - 1].isoformat(), hi - lo, round(peak_z, 1),
                            round(float(mean.iloc[lo]), 2), round(float(s.iloc[lo + k]), 2)))
    return _mark_recoveries(sorted(alerts, key=lambda a: a.start_utc))


def _mark_recoveries(alerts: list[Alert]) -> list[Alert]:
    """An opposite-direction alert shortly after an alert ends is the signal returning to
    normal (the rolling baseline still remembers the anomaly). Keep it, but label it."""
    for prev, cur in pairwise(alerts):
        gap = datetime.fromisoformat(cur.start_utc) - datetime.fromisoformat(prev.end_utc)
        opposite = {prev.direction, cur.direction} == {"spike", "drop"} or prev.kind == "flatline"
        back_to_normal = abs(cur.peak_value - prev.baseline_mean) < 0.5 * abs(
            prev.peak_value - prev.baseline_mean)
        if (cur.kind == "zscore" and opposite and back_to_normal
                and gap <= timedelta(hours=RECOVERY_HOURS)):
            cur.kind = "recovery"
    return alerts


def detect_all(con: sqlite3.Connection) -> list[Alert]:
    df = pd.read_sql_query("SELECT sensor_id, ts_utc, value FROM sensor_readings", con)
    df["ts"] = pd.to_datetime(df["ts_utc"], utc=True, format="ISO8601")
    alerts: list[Alert] = []
    for sid, g in df.groupby("sensor_id"):
        alerts.extend(detect_sensor(sid, g))
    alerts.sort(key=lambda a: (a.start_utc, a.sensor_id))
    for i, a in enumerate(alerts, start=1):
        a.alert_id = f"AL-{i:04d}"
    _group(alerts)
    return alerts


def _group(alerts: list[Alert]) -> None:
    """Alerts at the same asset that start within 1 hour of each other form one incident group."""
    groups: list[tuple[str, datetime, str]] = []
    for a in alerts:
        t = datetime.fromisoformat(a.start_utc)
        match = next((g for g in groups if g[0] == a.asset_id
                      and abs((t - g[1]).total_seconds()) <= 3600), None)
        if match:
            a.group_id = match[2]
        else:
            gid = f"INC-{len(groups) + 1:03d}"
            groups.append((a.asset_id, t, gid))
            a.group_id = gid


def nearby_work_orders(con, lat: float, lon: float, when: datetime,
                       radius_km: float = WO_RADIUS_KM, hours: int = WO_WINDOW_HOURS) -> list[dict]:
    """Work orders within radius_km of a point, opened within +/- hours of `when`.

    Date-only work orders (no time in the export) get one extra day of slack, because their
    "opened" time is midnight local, not the real time."""
    lo, hi = when - timedelta(hours=hours), when + timedelta(hours=hours)
    out = []
    rows = con.execute(
        "SELECT w.wo_id, w.asset_id, w.asset_source, w.opened_utc, w.date_only, w.status, w.type,"
        " w.priority, w.notes, COALESCE(w.lat, a.lat) AS lat, COALESCE(w.lon, a.lon) AS lon"
        " FROM work_orders w LEFT JOIN assets a ON a.asset_id = w.asset_id"
        " WHERE w.opened_utc BETWEEN ? AND ?",
        ((lo - timedelta(days=1)).isoformat(), hi.isoformat())).fetchall()
    for r in rows:
        if r["lat"] is None:
            continue
        if not r["date_only"] and r["opened_utc"] < lo.isoformat():
            continue
        d = haversine_km(lat, lon, r["lat"], r["lon"])
        if d <= radius_km:
            out.append({**{k: r[k] for k in ("wo_id", "asset_id", "asset_source", "opened_utc",
                                             "date_only", "status", "type", "priority",
                                             "notes")},
                        "distance_km": round(d, 3)})
    return sorted(out, key=lambda x: x["distance_km"])


def enrich(con, alerts: list[Alert]) -> None:
    assets = {r["asset_id"]: r for r in con.execute("SELECT * FROM assets")}
    for a in alerts:
        asset = assets[a.asset_id]
        a.asset_name, a.lat, a.lon = asset["name"], asset["lat"], asset["lon"]
        a.nearby_work_orders = nearby_work_orders(con, a.lat, a.lon,
                                                  datetime.fromisoformat(a.start_utc))


def run_detect(paths: Paths) -> list[Alert]:
    con = sqlite3.connect(paths.db)
    con.row_factory = sqlite3.Row
    alerts = detect_all(con)
    enrich(con, alerts)
    con.executescript(ALERT_SCHEMA)
    for a in alerts:
        d = asdict(a)
        d["nearby_work_orders"] = json.dumps(d["nearby_work_orders"])
        d["detector_version"] = DETECTOR_VERSION
        con.execute(f"INSERT INTO alerts VALUES ({','.join('?' * len(d))})", tuple(d.values()))
    con.commit()
    con.close()
    (paths.reports / "alerts.md").write_text(render_alerts(alerts))
    return alerts


def load_alerts(con) -> list[Alert]:
    con.row_factory = sqlite3.Row
    return [Alert.from_row(r) for r in con.execute("SELECT * FROM alerts ORDER BY alert_id")]


def render_alerts(alerts: list[Alert]) -> str:
    lines = [f"# Alerts (synthetic data, detector `{DETECTOR_VERSION}`)", "",
             f"{len(alerts)} alerts in {len({a.group_id for a in alerts})} incident groups.", "",
             "| alert | group | sensor | kind | dir | start (UTC) | pts | peak z | value | "
             "baseline | nearby WOs |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for a in alerts:
        wos = ", ".join(w["wo_id"] for w in a.nearby_work_orders) or "-"
        lines.append(f"| {a.alert_id} | {a.group_id} | {a.sensor_id} | {a.kind} | {a.direction} |"
                     f" {a.start_utc[:16]} | {a.n_points} | {a.peak_z} | {a.peak_value} | "
                     f"{a.baseline_mean} | {wos} |")
    return "\n".join(lines) + "\n"
