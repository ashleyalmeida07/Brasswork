import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import pipeline


def good(app_id="A1", name="Asha Rao", dob="1990-01-01", when="2026-11-01T10:00:00+05:30", email="a@x.org"):
    return {"application_id": app_id, "submitted_at": when, "channel": "web",
            "applicant": {"name": name, "email": email, "phone": "", "date_of_birth": dob}, "guardian": None,
            "requested_areas": ["WOOD"], "availability": {"timezone": "Asia/Kolkata", "windows": [], "notes": ""},
            "experience": "I did carpentry.", "project_idea": "Shelf", "inductions": [], "emergency_contact": None}


def make_input(tmp_path, lines):
    d = tmp_path / "in"
    d.mkdir()
    (d / "areas.json").write_text((ROOT / "data" / "areas.json").read_text())
    (d / "applications.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return d


def test_bad_lines_never_stop_the_run(tmp_path):
    lines = [json.dumps(good("A1")), "{not json", "", json.dumps([1, 2]), json.dumps({**good("A2"), "requested_areas": []}),
             json.dumps(good("A1")), json.dumps({**good("A3"), "applicant": {"name": "X", "email": "", "phone": ""}})]
    apps, rejected = pipeline.read_applications(make_input(tmp_path, lines) / "applications.jsonl")
    assert [a["application_id"] for a in apps] == ["A1"]
    assert [r["line_number"] for r in rejected] == [2, 3, 4, 5, 6, 7]


def test_latest_submission_wins_but_family_email_does_not_merge(tmp_path):
    lines = [json.dumps(good("OLD", when="2026-11-01T10:00:00+05:30")),
             json.dumps(good("NEW", name="ASHA  RAO", when="2026-11-09T10:00:00+05:30", email="other@x.org")),
             json.dumps(good("SIB", name="Dev Rao", dob="2012-02-02", email="a@x.org"))]
    apps, _ = pipeline.read_applications(make_input(tmp_path, lines) / "applications.jsonl")
    current, superseded = pipeline.split_current_and_superseded(apps)
    assert {a["application_id"] for a in current} == {"NEW", "SIB"}
    assert superseded == [{"application_id": "OLD", "replaced_by": "NEW"}]


def test_offline_run_writes_every_file(tmp_path):
    out = tmp_path / "out"
    assert pipeline.main(["--input", str(ROOT / "data"), "--output", str(out), "--offline"]) == 0
    for name in ["rejected.csv", "superseded.csv", "rule_checks.csv", "drafts.jsonl"]:
        assert (out / name).exists()
    drafts = [json.loads(l) for l in (out / "drafts.jsonl").read_text().splitlines()]
    assert drafts and all({"application_id", "tags", "summary", "needs_review", "drafted_by", "model"} <= d.keys() for d in drafts)


def test_review_app_keeps_decisions_and_history(tmp_path, monkeypatch):
    out = tmp_path / "out"
    pipeline.main(["--input", str(ROOT / "data"), "--output", str(out), "--offline"])
    monkeypatch.setenv("OUTPUT_DIR", str(out))
    monkeypatch.setenv("DB_PATH", str(tmp_path / "review.db"))
    from webapp.main import app
    c = TestClient(app)
    app_id = c.get("/api/applications").json()[0]["application_id"]
    assert c.post(f"/api/applications/{app_id}/decision", json={"decision": "decline"}).status_code == 422   # reason needed
    assert c.post(f"/api/applications/{app_id}/decision", json={"decision": "more_info", "staff": "Sam"}).status_code == 200
    assert c.post(f"/api/applications/{app_id}/decision", json={"decision": "decline", "reason": "Closed area"}).status_code == 200
    detail = c.get(f"/api/applications/{app_id}").json()
    assert detail["decision"]["decision"] == "decline" and len(detail["history"]) == 2
    assert detail["draft"]["application_id"] == app_id                        # draft stored apart from decision
    assert c.get("/api/applications?decision=decline").json()[0]["application_id"] == app_id
    csv_text = c.get("/api/export/decisions.csv").text
    assert app_id in csv_text and "decline" in csv_text
