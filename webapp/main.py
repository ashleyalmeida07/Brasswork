"""Review web app where staff read AI drafts and record their own decisions.

Start:
    uvicorn webapp.main:app --port 8000
Then open:
    http://localhost:8000

Reads the pipeline's files from OUTPUT_DIR (default ./output).
Saves decisions to a SQLite database file (DB_PATH, default ./review.db).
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
    """Return the folder containing pipeline output files."""
    return Path(os.getenv("OUTPUT_DIR", "output"))


def db():
    """Open the SQLite database and create tables if they do not exist yet."""
    db_path = os.getenv("DB_PATH", "review.db")
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS decisions (
            application_id TEXT PRIMARY KEY,
            decision TEXT NOT NULL,
            reason TEXT,
            staff TEXT,
            decided_at TEXT
        );
        CREATE TABLE IF NOT EXISTS decision_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            application_id TEXT NOT NULL,
            decision TEXT NOT NULL,
            reason TEXT,
            staff TEXT,
            decided_at TEXT NOT NULL
        );
        """
    )
    return conn


# ---------------------------------------------------------------- reading pipeline files

def read_jsonl(path):
    """Read a JSON Lines file into a list of dictionaries."""
    if not path.exists():
        return []

    items = []
    lines = path.read_text(encoding="utf-8").splitlines()
    for line in lines:
        if line.strip():
            items.append(json.loads(line))
    return items


def load_all():
    """Load applications, drafts, and rule checks from the output folder."""
    out = output_dir()

    apps = {}
    for app_item in read_jsonl(out / "applications_clean.jsonl"):
        apps[app_item["application_id"]] = app_item

    drafts = {}
    for draft_item in read_jsonl(out / "drafts.jsonl"):
        drafts[draft_item["application_id"]] = draft_item

    checks = {}
    checks_path = out / "rule_checks.csv"
    if checks_path.exists():
        with open(checks_path, newline="", encoding="utf-8") as file:
            for row in csv.DictReader(file):
                app_id = row["application_id"]
                if app_id not in checks:
                    checks[app_id] = []
                checks[app_id].append(row)

    return apps, drafts, checks


def _submitted_sort_key(row):
    """Sort key for ordering applications by submission time."""
    return row["submitted_at"]


# ---------------------------------------------------------------- API routes

@app.get("/api/applications")
def list_applications(q: str = "", decision: str = "all", needs_review: str = "all", area: str = ""):
    """Return filtered summary rows for the left-hand application list."""
    apps, drafts, checks = load_all()

    decided = {}
    with db() as conn:
        for row in conn.execute("SELECT * FROM decisions"):
            decided[row["application_id"]] = row["decision"]

    rows = []
    search_text = q.lower()

    for app_id, app_data in apps.items():
        draft = drafts.get(app_id, {})
        status = decided.get(app_id, "undecided")
        applicant_name = app_data["applicant"].get("name", "")

        searchable = f"{app_id} {applicant_name} {app_data['experience']} {app_data['project_idea']}".lower()
        if search_text and search_text not in searchable:
            continue

        if decision != "all" and status != decision:
            continue

        flag_value = bool(draft.get("needs_review"))
        if needs_review == "yes" and not flag_value:
            continue
        if needs_review == "no" and flag_value:
            continue

        if area and area not in app_data["requested_areas"]:
            continue

        app_checks = checks.get(app_id, [])
        fail_count = 0
        unclear_count = 0
        for check in app_checks:
            if check["result"] == "fail":
                fail_count += 1
            elif check["result"] == "unclear":
                unclear_count += 1

        rows.append({
            "application_id": app_id,
            "name": applicant_name,
            "submitted_at": app_data.get("submitted_at", ""),
            "requested_areas": app_data["requested_areas"],
            "tags": draft.get("tags", []),
            "needs_review": draft.get("needs_review", False),
            "rule_fails": fail_count,
            "rule_unclear": unclear_count,
            "decision": status,
        })

    rows.sort(key=_submitted_sort_key)
    return rows


def history_for(conn, app_id):
    """Fetch decision history for one application, newest change first."""
    rows = conn.execute(
        "SELECT decision, reason, staff, decided_at "
        "FROM decision_history WHERE application_id=? ORDER BY id DESC",
        (app_id,),
    )
    history = []
    for row in rows:
        history.append(dict(row))
    return history


@app.get("/api/applications/{app_id}")
def get_application(app_id: str):
    """Return full details, rule checks, draft, current decision, and history."""
    apps, drafts, checks = load_all()
    if app_id not in apps:
        raise HTTPException(404, "application not found")

    with db() as conn:
        current = conn.execute(
            "SELECT decision, reason, staff, decided_at FROM decisions WHERE application_id=?",
            (app_id,),
        ).fetchone()
        history = history_for(conn, app_id)

    if current is not None:
        current_decision = dict(current)
    else:
        current_decision = None

    return {
        "application": apps[app_id],
        "rule_checks": checks.get(app_id, []),
        "draft": drafts.get(app_id),
        "decision": current_decision,
        "history": history,
    }


class DecisionIn(BaseModel):
    decision: Literal["book_induction", "more_info", "decline"]
    reason: str = ""
    staff: Optional[str] = ""


@app.post("/api/applications/{app_id}/decision")
def record_decision(app_id: str, body: DecisionIn):
    """Save a staff decision and append it to decision_history."""
    apps, _, _ = load_all()
    if app_id not in apps:
        raise HTTPException(404, "application not found")

    reason = body.reason.strip()
    if body.decision == "decline" and not reason:
        raise HTTPException(422, "A reason is required when declining")

    staff_name = body.staff or ""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    with db() as conn:
        conn.execute(
            "INSERT INTO decision_history (application_id, decision, reason, staff, decided_at) "
            "VALUES (?,?,?,?,?)",
            (app_id, body.decision, reason, staff_name, now),
        )
        conn.execute(
            "INSERT INTO decisions (application_id, decision, reason, staff, decided_at) VALUES (?,?,?,?,?) "
            "ON CONFLICT(application_id) DO UPDATE SET decision=excluded.decision, reason=excluded.reason, "
            "staff=excluded.staff, decided_at=excluded.decided_at",
            (app_id, body.decision, reason, staff_name, now),
        )
        history = history_for(conn, app_id)

    return {
        "decision": body.decision,
        "reason": reason,
        "decided_at": now,
        "history": history,
    }


@app.get("/api/export/decisions.csv")
def export_decisions():
    """Download all current decisions as a CSV file."""
    apps, _, _ = load_all()
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["application_id", "applicant_name", "decision", "reason", "staff", "decided_at", "changes"])

    with db() as conn:
        for row in conn.execute("SELECT * FROM decisions ORDER BY decided_at"):
            app_id = row["application_id"]
            changes = conn.execute(
                "SELECT COUNT(*) FROM decision_history WHERE application_id=?",
                (app_id,),
            ).fetchone()[0]

            if app_id in apps:
                name = apps[app_id].get("applicant", {}).get("name", "")
            else:
                name = ""

            writer.writerow([
                app_id,
                name,
                row["decision"],
                row["reason"],
                row["staff"],
                row["decided_at"],
                changes,
            ])

    return Response(
        buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=decisions.csv"},
    )


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
