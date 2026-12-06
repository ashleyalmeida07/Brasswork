"""Review web app. Staff read the AI draft and record their own decision.

Start:  uvicorn webapp.main:app --port 8000      then open http://localhost:8000
Reads the pipeline's files from OUTPUT_DIR (default ./output). Decisions go to a SQLite file (DB_PATH).
"""
import csv
import io
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

app = FastAPI(title="Brasswork review")
STATIC_DIR = Path(__file__).parent / "static"
DECISIONS = ("book_induction", "more_info", "decline")


def output_dir():
    return Path(os.getenv("OUTPUT_DIR", "output"))


def db():
    conn = sqlite3.connect(os.getenv("DB_PATH", "review.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS decisions (        -- the current decision per application
            application_id TEXT PRIMARY KEY, decision TEXT NOT NULL, reason TEXT, staff TEXT, decided_at TEXT);
        CREATE TABLE IF NOT EXISTS decision_history ( -- every change, never edited
            id INTEGER PRIMARY KEY AUTOINCREMENT, application_id TEXT NOT NULL,
            decision TEXT NOT NULL, reason TEXT, staff TEXT, decided_at TEXT NOT NULL);
    """)
    return conn


# ---------------------------------------------------------------- reading pipeline files
def read_jsonl(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def load_all():
    out = output_dir()
    apps = {a["application_id"]: a for a in read_jsonl(out / "applications_clean.jsonl")}
    drafts = {d["application_id"]: d for d in read_jsonl(out / "drafts.jsonl")}
    checks = {}
    path = out / "rule_checks.csv"
    if path.exists():
        with open(path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                checks.setdefault(row["application_id"], []).append(row)
    return apps, drafts, checks


# ---------------------------------------------------------------- API
@app.get("/api/applications")
def list_applications(q: str = "", decision: str = "all", needs_review: str = "all", area: str = ""):
    apps, drafts, checks = load_all()
    with db() as conn:
        decided = {r["application_id"]: r["decision"] for r in conn.execute("SELECT * FROM decisions")}
    rows = []
    for app_id, a in apps.items():
        d = drafts.get(app_id, {})
        status = decided.get(app_id, "undecided")
        text = f"{app_id} {a['applicant'].get('name', '')} {a['experience']} {a['project_idea']}".lower()
        if q and q.lower() not in text:
            continue
        if decision != "all" and status != decision:
            continue
        if needs_review != "all" and bool(d.get("needs_review")) != (needs_review == "yes"):
            continue
        if area and area not in a["requested_areas"]:
            continue
        results = [c["result"] for c in checks.get(app_id, [])]
        rows.append({"application_id": app_id, "name": a["applicant"].get("name", ""),
                     "submitted_at": a.get("submitted_at", ""), "requested_areas": a["requested_areas"],
                     "tags": d.get("tags", []), "needs_review": d.get("needs_review", False),
                     "rule_fails": results.count("fail"), "rule_unclear": results.count("unclear"),
                     "decision": status})
    rows.sort(key=lambda r: r["submitted_at"])
    return rows


def history_for(conn, app_id):
    return [dict(r) for r in conn.execute(
        "SELECT decision, reason, staff, decided_at FROM decision_history WHERE application_id=? ORDER BY id DESC",
        (app_id,))]


@app.get("/api/applications/{app_id}")
def get_application(app_id: str):
    apps, drafts, checks = load_all()
    if app_id not in apps:
        raise HTTPException(404, "application not found")
    with db() as conn:
        current = conn.execute("SELECT decision, reason, staff, decided_at FROM decisions WHERE application_id=?",
                               (app_id,)).fetchone()
        history = history_for(conn, app_id)
    return {"application": apps[app_id], "rule_checks": checks.get(app_id, []), "draft": drafts.get(app_id),
            "decision": dict(current) if current else None, "history": history}


class DecisionIn(BaseModel):
    decision: Literal["book_induction", "more_info", "decline"]
    reason: str = ""
    staff: Optional[str] = ""


@app.post("/api/applications/{app_id}/decision")
def record_decision(app_id: str, body: DecisionIn):
    apps, _, _ = load_all()
    if app_id not in apps:
        raise HTTPException(404, "application not found")
    reason = body.reason.strip()
    if body.decision == "decline" and not reason:
        raise HTTPException(422, "A reason is required when declining")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with db() as conn:
        conn.execute("INSERT INTO decision_history (application_id, decision, reason, staff, decided_at) "
                     "VALUES (?,?,?,?,?)", (app_id, body.decision, reason, body.staff or "", now))
        conn.execute("INSERT INTO decisions (application_id, decision, reason, staff, decided_at) VALUES (?,?,?,?,?) "
                     "ON CONFLICT(application_id) DO UPDATE SET decision=excluded.decision, reason=excluded.reason, "
                     "staff=excluded.staff, decided_at=excluded.decided_at",
                     (app_id, body.decision, reason, body.staff or "", now))
        history = history_for(conn, app_id)
    return {"decision": body.decision, "reason": reason, "decided_at": now, "history": history}


@app.get("/api/export/decisions.csv")
def export_decisions():
    apps, _, _ = load_all()
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["application_id", "applicant_name", "decision", "reason", "staff", "decided_at", "changes"])
    with db() as conn:
        for r in conn.execute("SELECT * FROM decisions ORDER BY decided_at"):
            changes = conn.execute("SELECT COUNT(*) FROM decision_history WHERE application_id=?",
                                   (r["application_id"],)).fetchone()[0]
            name = apps.get(r["application_id"], {}).get("applicant", {}).get("name", "")
            writer.writerow([r["application_id"], name, r["decision"], r["reason"], r["staff"], r["decided_at"], changes])
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=decisions.csv"})


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
