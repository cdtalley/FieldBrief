"""Optional status page: `pip install -e ".[dashboard]"` then `make dashboard`.

Reads only the local SQLite database and report files produced by `make demo`."""

import json
import sqlite3
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "fieldbrief.db"

st.set_page_config(page_title="FieldBrief - Riverbend Water (synthetic)", layout="wide")
st.title("FieldBrief: alert triage status")
st.caption("Riverbend Water is fictional. All data is synthetic.")

if not DB.exists():
    st.warning("No database yet. Run `make demo` first.")
    st.stop()

con = sqlite3.connect(DB)
alerts = pd.read_sql_query("SELECT * FROM alerts", con)
assets = pd.read_sql_query("SELECT * FROM assets", con)
queue = pd.read_sql_query("SELECT approval_id, alert_id, status, created_at, draft_json"
                          " FROM approval_queue ORDER BY approval_id DESC", con)

c1, c2, c3, c4 = st.columns(4)
c1.metric("Alerts", len(alerts))
c2.metric("Incident groups", alerts["group_id"].nunique())
c3.metric("Drafts pending approval", int((queue["status"] == "pending").sum()))
eval_path = ROOT / "reports" / "eval_mock.json"
if eval_path.exists():
    m = json.loads(eval_path.read_text())["metrics"]
    c4.metric("Golden-set diagnosis accuracy (mock)", f"{m['diagnosis_accuracy']:.0%}")

st.subheader("Assets and alert counts")
counts = alerts.groupby("asset_id").size().rename("alerts").reset_index()
geo = assets.merge(counts, on="asset_id", how="left").fillna({"alerts": 0})
geo["size"] = 40 + geo["alerts"] * 40
st.map(geo, latitude="lat", longitude="lon", size="size")
st.dataframe(geo[["asset_id", "name", "type", "zone", "criticality", "alerts"]],
             hide_index=True, use_container_width=True)

st.subheader("Approval queue")
if len(queue):
    drafts = queue["draft_json"].map(json.loads)
    queue["asset"] = drafts.map(lambda d: d["asset_id"])
    queue["diagnosis"] = drafts.map(lambda d: d["diagnosis"])
    queue["priority"] = drafts.map(lambda d: d["priority"])
    queue["escalate"] = drafts.map(lambda d: d["needs_human_review"])
    st.dataframe(queue.drop(columns="draft_json"), hide_index=True, use_container_width=True)

st.subheader("Alerts")
st.dataframe(alerts.drop(columns=["nearby_work_orders"]), hide_index=True,
             use_container_width=True)
