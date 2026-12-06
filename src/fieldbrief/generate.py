"""Seeded generator for Riverbend Water's synthetic (and deliberately messy) inputs.

Everything here is fictional. The generator plants 20 field incidents in the sensor data and
writes them out as the golden answer key used by the evals. The pipeline itself never reads
the answer key.
"""

from __future__ import annotations

import csv
import json
import random
import shutil
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from importlib import resources

import numpy as np

from fieldbrief.config import (
    DAYS,
    KPA_PER_PSI,
    LOCAL_TZ,
    SEED,
    SOP_FOR_DIAGNOSIS,
    START,
    STEP_MINUTES,
    Paths,
)

# asset_id, name, type, lat, lon, zone, install_year, criticality
ASSETS = [
    ("PS-01", "Mill Creek Pump Station", "pump_station", 34.5120, -84.9310, "Z1", 1998, "high"),
    ("PS-02", "Hilltop Booster Station", "pump_station", 34.5380, -84.9020, "Z2", 2006, "high"),
    ("PS-03", "Oak Ridge Pump Station", "pump_station", 34.4870, -84.8740, "Z3", 2011, "medium"),
    ("PRV-11", "Depot St PRV Vault", "prv", 34.5210, -84.9150, "Z1", 1987, "medium"),
    ("PRV-12", "Riverside Dr PRV Vault", "prv", 34.4990, -84.8930, "Z3", 1993, "high"),
    ("PRV-13", "Cedar Ln PRV Vault", "prv", 34.5310, -84.8680, "Z2", 2015, "medium"),
    ("TNK-21", "Hilltop Elevated Tank", "tank", 34.5402, -84.8991, "Z2", 1979, "high"),
    ("HYD-301", "Hydrant 301 (Depot St)", "hydrant", 34.5228, -84.9131, "Z1", 2001, "low"),
    ("HYD-302", "Hydrant 302 (Riverside Dr)", "hydrant", 34.5004, -84.8951, "Z3", 1995, "low"),
    ("HYD-303", "Hydrant 303 (Cedar Ln)", "hydrant", 34.5296, -84.8702, "Z2", 2016, "low"),
    ("HYD-304", "Hydrant 304 (Depot St S)", "hydrant", 34.5191, -84.9166, "Z1", 2003, "low"),
]
ASSET_BY_ID = {a[0]: a for a in ASSETS}
FLUSH_HYDRANTS = {"PRV-11": ["HYD-301", "HYD-304"], "PRV-12": ["HYD-302"], "PRV-13": ["HYD-303"]}
METRICS = {"pump_station": ["PRESS", "FLOW", "VIB"], "prv": ["PRESS", "FLOW"]}
UNITS = {"PRESS": "psi", "FLOW": "gpm", "VIB": "mm/s"}
# (mean, noise sd, diurnal amplitude)
BASELINE = {
    ("pump_station", "PRESS"): (85.0, 0.8, -1.5),
    ("pump_station", "FLOW"): (800.0, 15.0, 200.0),
    ("pump_station", "VIB"): (2.2, 0.12, 0.0),
    ("prv", "PRESS"): (62.0, 0.6, -2.5),
    ("prv", "FLOW"): (300.0, 8.0, 80.0),
}
NORTH = ("PS-01", "PS-02", "PRV-11")  # UTC export
SOUTH = ("PS-03", "PRV-12", "PRV-13")  # local-time export, pressure in kPa

INCIDENT_MIX = (
    ["main_break"] * 4
    + ["pump_trip"] * 3
    + ["prv_failure"] * 3
    + ["sensor_fault"] * 3
    + ["pump_bearing_wear"] * 3
    + ["planned_flushing"] * 4
)
DURATION_STEPS = {
    "main_break": 16,
    "pump_trip": 8,
    "prv_failure": 10,
    "sensor_fault": 16,
    "pump_bearing_wear": 16,
    "planned_flushing": 10,
}
N_STEPS = DAYS * 24 * 60 // STEP_MINUTES


def compact(asset_id: str) -> str:
    return asset_id.replace("-", "")


def sensor_id(asset_id: str, metric: str) -> str:
    return f"{compact(asset_id)}-{metric}"


def ts_at(step: int) -> datetime:
    return START + timedelta(minutes=STEP_MINUTES * step)


@dataclass
class Incident:
    case_id: str
    diagnosis: str
    asset_id: str
    sensor_id: str
    start_utc: str
    end_utc: str
    start_step: int
    end_step: int
    detail: dict

    def golden(self) -> dict:
        expected_tools = [
            "lookup_asset",
            "get_sensor_history",
            "get_related_sensors",
            "search_work_orders",
            "search_sops",
        ]
        if self.diagnosis == "pump_bearing_wear":
            expected_tools.remove("get_related_sensors")
        return {
            "case_id": self.case_id,
            "sensor_id": self.sensor_id,
            "asset_id": self.asset_id,
            "window_start_utc": self.start_utc,
            "window_end_utc": self.end_utc,
            "expected_diagnosis": self.diagnosis,
            "expected_tools": expected_tools,
            "expected_sop": SOP_FOR_DIAGNOSIS[self.diagnosis],
        }


def _plan_incidents(rng: random.Random) -> list[Incident]:
    kinds = INCIDENT_MIX[:]
    rng.shuffle(kinds)
    busy: dict[str, list[tuple[int, int]]] = {}
    out: list[Incident] = []
    for i, kind in enumerate(kinds, start=1):
        for _ in range(500):
            if kind in ("main_break", "prv_failure", "planned_flushing"):
                asset = rng.choice(["PRV-11", "PRV-12", "PRV-13"])
            elif kind in ("pump_trip", "pump_bearing_wear"):
                asset = rng.choice(["PS-01", "PS-02", "PS-03"])
            else:
                asset = rng.choice(["PS-01", "PS-02", "PS-03", "PRV-11", "PRV-12", "PRV-13"])
            dur = DURATION_STEPS[kind]
            if kind == "planned_flushing":  # daytime, 9am-2pm local = 14-19 UTC
                day = rng.randrange(1, DAYS)
                start = day * 96 + rng.randrange(14 * 4, 19 * 4)
            else:
                start = rng.randrange(32, N_STEPS - dur - 16)
            gap = 48  # 12 hours of quiet between incidents at the same asset
            if all(start > e + gap or start + dur + gap < s for s, e in busy.get(asset, [])):
                break
        else:  # pragma: no cover - planning space is large
            raise RuntimeError("could not place incident")
        busy.setdefault(asset, []).append((start, start + dur))
        if kind == "pump_bearing_wear":
            metric = "VIB"
        elif kind == "planned_flushing":
            metric = "FLOW"
        elif kind == "sensor_fault":
            metric = rng.choice(["PRESS", "FLOW"])
        else:
            metric = "PRESS"
        out.append(
            Incident(
                case_id=f"G{i:02d}",
                diagnosis=kind,
                asset_id=asset,
                sensor_id=sensor_id(asset, metric),
                start_utc=ts_at(start).isoformat(),
                end_utc=ts_at(start + dur).isoformat(),
                start_step=start,
                end_step=start + dur,
                detail={},
            )
        )
    return sorted(out, key=lambda x: x.case_id)


def _baseline_series(nrng: np.random.Generator) -> dict[str, np.ndarray]:
    steps = np.arange(N_STEPS)
    hours = steps * STEP_MINUTES / 60
    diurnal = np.sin(2 * np.pi * (hours - 7) / 24)  # demand peaks mid-day UTC
    series: dict[str, np.ndarray] = {}
    for asset_id, _, kind, *_ in ASSETS:
        for metric in METRICS.get(kind, []):
            mean, sd, amp = BASELINE[(kind, metric)]
            series[sensor_id(asset_id, metric)] = mean + amp * diurnal + nrng.normal(0, sd, N_STEPS)
    return series


def _apply(inc: Incident, s: dict[str, np.ndarray], rng: random.Random) -> None:
    a, lo, hi = inc.asset_id, inc.start_step, inc.end_step
    press, flow, vib = (s.get(sensor_id(a, m)) for m in ("PRESS", "FLOW", "VIB"))
    if inc.diagnosis == "main_break":
        drop, rise = rng.uniform(18, 30), rng.uniform(0.6, 1.0)
        press[lo:hi] -= drop
        flow[lo:hi] *= 1 + rise
        inc.detail = {"pressure_drop_psi": round(drop, 1), "flow_rise_pct": round(rise * 100)}
    elif inc.diagnosis == "pump_trip":
        static = rng.uniform(40, 50)
        noise = np.random.default_rng(lo)
        press[lo:hi] = static + noise.normal(0, 0.5, hi - lo)
        flow[lo:hi] = rng.uniform(5, 25) + noise.normal(0, 2.0, hi - lo)
        vib[lo:hi] = 0.3 + noise.normal(0, 0.04, hi - lo)
        inc.detail = {"static_head_psi": round(static, 1)}
    elif inc.diagnosis == "prv_failure":
        rise = rng.uniform(25, 38)
        press[lo:hi] += rise
        flow[lo:hi] *= 1.1
        inc.detail = {"pressure_rise_psi": round(rise, 1)}
    elif inc.diagnosis == "sensor_fault":
        target = s[inc.sensor_id]
        target[lo:hi] = target[lo - 1]
        inc.detail = {"stuck_value": round(float(target[lo - 1]), 2)}
    elif inc.diagnosis == "pump_bearing_wear":
        peak = rng.uniform(6.0, 9.0)
        ramp = np.linspace(vib[lo], peak, 6)
        vib[lo : lo + 6] = ramp
        vib[lo + 6 : hi] = peak + np.random.default_rng(lo).normal(0, 0.15, hi - lo - 6)
        inc.detail = {"peak_vibration_mm_s": round(peak, 2)}
    elif inc.diagnosis == "planned_flushing":
        rise, dip = rng.uniform(1.2, 2.0), rng.uniform(2, 4)
        flow[lo:hi] *= 1 + rise
        press[lo:hi] -= dip
        inc.detail = {"flow_rise_pct": round(rise * 100), "pressure_dip_psi": round(dip, 1)}


def _messy_id(sid: str, rng: random.Random) -> str:
    r = rng.random()
    if r < 0.08:
        return sid.lower()
    if r < 0.12:
        return f" {sid} "
    if r < 0.15:
        return sid.replace("-", "_")
    return sid


def _bad_value(rng: random.Random) -> str:
    return rng.choice(["#ERR", "", "NaN", "--"])


def _round(metric: str, v: float) -> float:
    return round(float(v), 1 if metric == "FLOW" else 2)


def _write_sensor_files(paths: Paths, s: dict[str, np.ndarray], rng: random.Random,
                        incidents: list[Incident]) -> None:
    # A three-hour communications outage on one sensor (a real gap, not an incident).
    busy = [(i.start_step, i.end_step) for i in incidents if i.asset_id == "PS-02"]
    gap_start = next(
        st for st in range(200, N_STEPS - 20, 7) if all(st > e + 8 or st + 20 < b for b, e in busy)
    )
    gap = {(sensor_id("PS-02", "FLOW"), k) for k in range(gap_start, gap_start + 12)}

    north_rows, south_rows, hist_rows = [], [], []
    for sid, values in sorted(s.items()):
        asset = next(a for a in ASSET_BY_ID if compact(a) == sid.split("-")[0])
        metric = sid.split("-")[1]
        for k in range(N_STEPS):
            if (sid, k) in gap or rng.random() < 0.01:
                continue  # dropped sample
            v = _round(metric, values[k])
            t = ts_at(k)
            missing_ts = rng.random() < 0.004
            bad = rng.random() < 0.003
            if asset in NORTH:
                unit = UNITS[metric]
                if rng.random() < 0.1:
                    unit = unit.upper()
                row = [
                    "" if missing_ts else t.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    _messy_id(sid, rng),
                    _bad_value(rng) if bad else v,
                    unit,
                ]
                north_rows.append(row)
                if rng.random() < 0.01:
                    north_rows.append(list(row))  # exact duplicate line
                if asset in ("PS-01", "PRV-11") and 2 * 96 <= k < 3 * 96:
                    local = t.astimezone(LOCAL_TZ)
                    hist_rows.append([local.isoformat(), sid, round(v, 1), UNITS[metric]])
            else:
                unit = UNITS[metric]
                if metric == "PRESS":
                    v = round(v * KPA_PER_PSI, 1)
                    unit = rng.choice(["kPa", "kPa", "kpa", "KPA"])
                local = t.astimezone(LOCAL_TZ).replace(tzinfo=None)
                tag = sid.lower().replace("-", "_")
                south_rows.append([
                    "" if missing_ts else local.strftime("%m/%d/%Y %H:%M"),
                    tag if rng.random() > 0.05 else tag.upper(),
                    _bad_value(rng) if bad else v,
                    unit,
                ])
    _write_csv(paths.raw / "scada_north_export.csv", ["timestamp", "sensor_id", "value", "unit"],
               north_rows)
    _write_csv(paths.raw / "scada_south_export.csv",
               ["Timestamp (local)", "Tag", "Reading", "Units"], south_rows)
    _write_csv(paths.raw / "historian_backfill.csv", ["ts", "point", "val", "uom"], hist_rows)


def _write_csv(path, header, rows) -> None:
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


DATE_FORMATS = ["%m/%d/%Y %H:%M", "%Y-%m-%dT%H:%M", "%b %d %Y %I:%M%p", "%d-%b-%y %H:%M",
                "%m/%d/%y"]
# (work type, note template, asset types it applies to; None = any)
ROUTINE = [
    ("PM", "Valve exercising, {a} area, 6 valves", None),
    ("PM", "Quarterly generator test at {a}", {"pump_station"}),
    ("PM", "Lubricate pump bearings at {a}", {"pump_station"}),
    ("Inspection", "Vault inspection {a}, check for standing water", {"prv"}),
    ("Customer Complaint", "Customer reports discolored water near {a}", {"hydrant", "prv"}),
    ("CM", "Replace leaking packing on isolation valve near {a}", None),
    ("PM", "Meter replacement route near {a}", {"prv", "hydrant"}),
    ("Inspection", "Security fence damage at {a}, photos attached", {"pump_station", "tank"}),
    ("PM", "Tank level transmitter check at {a}", {"tank"}),
]


def _typo(text: str, rng: random.Random) -> str:
    if rng.random() > 0.35 or len(text) < 10:
        return text
    i = rng.randrange(1, len(text) - 2)
    return text[:i] + text[i + 1] + text[i] + text[i + 2:]


def _messy_asset(asset_id: str, rng: random.Random) -> str:
    return rng.choice([asset_id, asset_id, asset_id.lower(), compact(asset_id),
                       asset_id.replace("-", " ")])


def _wo_row(rng, wo, asset_id, opened_utc, status, wtype, priority, notes, keep_asset=True,
            keep_latlon=True):
    a = ASSET_BY_ID[asset_id]
    lat = round(a[3] + rng.uniform(-0.0012, 0.0012), 5)
    lon = round(a[4] + rng.uniform(-0.0012, 0.0012), 5)
    local = opened_utc.astimezone(LOCAL_TZ)
    fmt = rng.choice(DATE_FORMATS)
    return [
        wo,
        _messy_asset(asset_id, rng) if keep_asset else "",
        local.strftime(fmt),
        rng.choice({"Open": ["Open", "OPEN", "open"], "Closed": ["Closed", "closed"],
                    "In Progress": ["In Progress", "in prog"]}[status]),
        wtype,
        priority,
        _typo(notes, rng),
        a[1],
        lat if keep_latlon else "",
        lon if keep_latlon else "",
    ]


def _write_work_orders(paths: Paths, incidents: list[Incident], rng: random.Random) -> None:
    rows = []
    n = 24000
    for inc in incidents:
        start = datetime.fromisoformat(inc.start_utc)
        if inc.diagnosis == "planned_flushing":
            hyd = rng.choice(FLUSH_HYDRANTS[inc.asset_id])
            n += 1
            rows.append(_wo_row(
                rng, f"WO-{n}", hyd, start - timedelta(hours=rng.uniform(24, 40)), "Open",
                "Flushing", 4, f"Unidirectional hydrant flushing {hyd} zone "
                f"{ASSET_BY_ID[inc.asset_id][5]}, crew B, approx 2.5 hrs",
                keep_asset=rng.random() > 0.5,
            ))
        if inc.diagnosis == "main_break" and rng.random() < 0.6:
            n += 1
            rows.append(_wo_row(
                rng, f"WO-{n}", inc.asset_id, start + timedelta(hours=rng.uniform(0.7, 1.8)),
                "Open", "Customer Complaint", 3,
                "low presure complaint, customer says no water upstairs", keep_asset=False,
            ))
    # A decoy flushing order far from any planned incident.
    n += 1
    rows.append(_wo_row(rng, f"WO-{n}", "HYD-303", START + timedelta(days=1, hours=15), "Closed",
                        "Flushing", 4, "Flushing HYD-303, completed, no issues"))
    pool = [a[0] for a in ASSETS]
    for _ in range(34):
        n += 1
        asset = rng.choice(pool)
        kind = ASSET_BY_ID[asset][2]
        wtype, note, _ = rng.choice([r for r in ROUTINE if r[2] is None or kind in r[2]])
        opened = START + timedelta(hours=rng.uniform(-72, DAYS * 24))
        rows.append(_wo_row(
            rng, f"WO-{n}", asset, opened, rng.choice(["Open", "Closed", "Closed", "In Progress"]),
            wtype, rng.choice([3, 4, 5]), note.format(a=ASSET_BY_ID[asset][1]),
            keep_asset=rng.random() > 0.25, keep_latlon=rng.random() > 0.12,
        ))
    rng.shuffle(rows)
    rows.append(list(rows[3]))  # the export repeats a row
    _write_csv(paths.raw / "work_orders_export.csv",
               ["WO #", "Asset", "Opened", "Status", "Type", "Priority", "Notes", "Location",
                "Lat", "Lon"], rows)


def generate(paths: Paths, seed: int = SEED, write_golden: bool = False) -> list[Incident]:
    """Write all raw inputs under paths.raw and return the planted incidents."""
    paths.ensure()
    rng = random.Random(seed)
    nrng = np.random.default_rng(seed)
    incidents = _plan_incidents(rng)
    series = _baseline_series(nrng)
    for inc in incidents:
        _apply(inc, series, rng)
    _write_sensor_files(paths, series, rng, incidents)
    _write_work_orders(paths, incidents, rng)
    _write_csv(paths.raw / "asset_registry.csv",
               ["asset_id", "name", "type", "lat", "lon", "zone", "install_year", "criticality"],
               [list(a) for a in ASSETS])
    for src in resources.files("fieldbrief.seed_sops").iterdir():
        if src.name.endswith(".md"):
            with resources.as_file(src) as p:
                shutil.copy(p, paths.sops / src.name)
    answer_key = paths.raw / "ANSWER_KEY_incidents.json"  # never read by the pipeline
    answer_key.write_text(json.dumps([asdict(i) for i in incidents], indent=2))
    if write_golden:
        write_golden_file(paths, incidents)
    return incidents


def write_golden_file(paths: Paths, incidents: list[Incident]) -> None:
    with (paths.evals / "golden_alerts.jsonl").open("w") as f:
        for inc in incidents:
            f.write(json.dumps(inc.golden()) + "\n")
