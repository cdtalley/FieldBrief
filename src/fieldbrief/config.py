"""Shared constants and project paths."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

# Bump this whenever cleaning logic changes; it is stamped on every record.
TRANSFORM_VERSION = "1.0.0"

SEED = 7
START = datetime(2026, 11, 9, tzinfo=UTC)
DAYS = 7
STEP_MINUTES = 15
LOCAL_TZ = ZoneInfo("America/New_York")  # Riverbend's SCADA "local time"

KPA_PER_PSI = 6.89476

DIAGNOSES = (
    "main_break",
    "pump_trip",
    "prv_failure",
    "sensor_fault",
    "pump_bearing_wear",
    "planned_flushing",
)

# Which SOP is the authority for each diagnosis (used for citation scoring).
SOP_FOR_DIAGNOSIS = {
    "main_break": "SOP-101",
    "pump_trip": "SOP-102",
    "prv_failure": "SOP-103",
    "pump_bearing_wear": "SOP-104",
    "planned_flushing": "SOP-105",
    "sensor_fault": "SOP-106",
}

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Paths:
    root: Path

    @property
    def raw(self) -> Path:
        return self.root / "data" / "raw"

    @property
    def sops(self) -> Path:
        return self.raw / "sops"

    @property
    def db(self) -> Path:
        return self.root / "data" / "fieldbrief.db"

    @property
    def reports(self) -> Path:
        return self.root / "reports"

    @property
    def runs(self) -> Path:
        return self.root / "runs"

    @property
    def traces(self) -> Path:
        return self.runs / "traces"

    @property
    def evals(self) -> Path:
        return self.root / "evals"

    def ensure(self) -> Paths:
        for p in (self.raw, self.sops, self.reports, self.traces, self.evals):
            p.mkdir(parents=True, exist_ok=True)
        return self
