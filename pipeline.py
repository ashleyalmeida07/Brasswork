"""Command-line pipeline for reading, checking, and drafting applications.

Example:
    python pipeline.py --input data --output output [--offline] [--provider ollama] [--workers 4]
"""

import argparse
import csv
import json
import re
import sys
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from drafting import draft_text
from llm import ConfigError, load_config
from rules import check_application

DEFAULT_TZ = ZoneInfo("Asia/Kolkata")


# ---------------------------------------------------------------- step 1: read and validate

def _rejected_entry(line_number, app_id, reason):
    """Build one row for rejected.csv."""
    if not isinstance(app_id, str):
        app_id = ""
    return {
        "line_number": line_number,
        "application_id": app_id,
        "reason": reason,
    }


def read_applications(path):
    """Read applications.jsonl line by line and return (valid_apps, rejected_rows)."""
    valid = []
    rejected = []
    seen_ids = {}

    with open(path, "rb") as file:
        for line_number, raw_bytes in enumerate(file, start=1):
            try:
                text = raw_bytes.decode("utf-8-sig").strip()
            except UnicodeDecodeError:
                rejected.append(_rejected_entry(line_number, "", "not valid UTF-8"))
                continue

            if not text:
                rejected.append(_rejected_entry(line_number, "", "empty line"))
                continue

            try:
                app = json.loads(text)
            except json.JSONDecodeError as exc:
                rejected.append(_rejected_entry(line_number, "", f"invalid JSON: {exc.msg}"))
                continue

            if isinstance(app, dict):
                app_id = app.get("application_id", "")
            else:
                app_id = ""

            reason = validate(app)
            if reason is None and app_id in seen_ids:
                first_line = seen_ids[app_id]
                reason = f"duplicate application_id (first seen on line {first_line})"

            if reason is not None:
                rejected.append(_rejected_entry(line_number, app_id, reason))
                continue

            seen_ids[app_id] = line_number
            app = normalise(app)
            app["_line"] = line_number
            valid.append(app)

    return valid, rejected


def validate(app):
    """Return an error message if required fields are missing, or None if valid."""
    if not isinstance(app, dict):
        return "line is not a JSON object"

    app_id = app.get("application_id")
    if not isinstance(app_id, str) or not app_id.strip():
        return "missing application_id"

    applicant = app.get("applicant")
    if not isinstance(applicant, dict):
        return "missing applicant name"

    name = str(applicant.get("name") or "").strip()
    if not name:
        return "missing applicant name"

    email = str(applicant.get("email") or "").strip()
    phone = str(applicant.get("phone") or "").strip()
    if not email and not phone:
        return "no email or phone"

    areas = app.get("requested_areas")
    if not isinstance(areas, list):
        return "no requested areas"

    has_valid_area = False
    for area in areas:
        if isinstance(area, str) and area.strip():
            has_valid_area = True
            break

    if not has_valid_area:
        return "no requested areas"

    return None


def normalise(app):
    """Fill in safe defaults for optional fields so later code is simpler."""
    clean_areas = []
    for area in app["requested_areas"]:
        if isinstance(area, str) and area.strip():
            clean_areas.append(area.strip())
    app["requested_areas"] = clean_areas

    raw_avail = app.get("availability")
    if not isinstance(raw_avail, dict):
        raw_avail = {}

    raw_windows = raw_avail.get("windows")
    if not isinstance(raw_windows, list):
        raw_windows = []

    app["availability"] = {
        "timezone": raw_avail.get("timezone"),
        "windows": raw_windows,
        "notes": str(raw_avail.get("notes") or ""),
    }

    if not isinstance(app.get("inductions"), list):
        app["inductions"] = []

    if not isinstance(app.get("guardian"), dict):
        app["guardian"] = None

    app["experience"] = str(app.get("experience") or "")
    app["project_idea"] = str(app.get("project_idea") or "")
    return app


# ---------------------------------------------------------------- step 2: repeat applicants

def person_key(app):
    """Identify a person by normalised name + date of birth (not email, which families share)."""
    raw_name = app["applicant"]["name"]
    name = unicodedata.normalize("NFKC", raw_name)
    name = re.sub(r"[\u200b-\u200f\ufeff]", "", name)
    clean_name = " ".join(name.casefold().split())
    dob = str(app["applicant"].get("date_of_birth") or "")
    return clean_name, dob


def submitted(app):
    """Parse submitted_at timestamp so we can sort oldest to newest."""
    raw_time = str(app.get("submitted_at")).replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(raw_time)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=DEFAULT_TZ)
        return dt
    except ValueError:
        return datetime.min.replace(tzinfo=DEFAULT_TZ)


def _submission_sort_key(app):
    """Sort key: earliest submission first, breaking ties by line number."""
    return submitted(app), app["_line"]


def _line_sort_key(app):
    """Sort key: original line order in applications.jsonl."""
    return app["_line"]


def split_current_and_superseded(apps):
    """Keep only each person's latest submission; mark older ones as superseded."""
    groups = {}
    for app in apps:
        key = person_key(app)
        if key not in groups:
            groups[key] = []
        groups[key].append(app)

    current = []
    superseded = []

    for group in groups.values():
        group.sort(key=_submission_sort_key)
        newest = group[-1]
        current.append(newest)

        for older in group[:-1]:
            superseded.append({
                "application_id": older["application_id"],
                "replaced_by": newest["application_id"],
            })

    current.sort(key=_line_sort_key)
    return current, superseded


# ---------------------------------------------------------------- output helpers

def write_csv(path, fields, rows):
    """Write a list of dictionaries to a CSV file."""
    with open(path, "w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def rule_reasons(checks):
    """Turn failed or unclear rule checks into human-readable review reasons."""
    reasons = []
    for check in checks:
        result = check["result"]
        check_name = check["check"]
        area_id = check["area_id"]
        detail = check["detail"]

        if result == "unclear":
            reasons.append(f"{area_id} {check_name} unclear: {detail}")
        elif check_name == "area_open" and result == "fail":
            reasons.append(f"{area_id} not available: {detail}")
        elif check_name == "age" and result == "fail":
            reasons.append(f"{area_id} age rule failed: {detail}")
    return reasons


def _draft_one_application(app, areas_list, app_checks, cfg):
    """Draft one application and combine AI flags with code rule flags."""
    draft = draft_text(app["experience"], app["project_idea"], areas_list, cfg)
    reasons = rule_reasons(app_checks)
    for reason in reasons:
        draft["review_reasons"].append(reason)
    if reasons:
        draft["needs_review"] = True

    result = {"application_id": app["application_id"]}
    result.update(draft)
    return result


def _create_all_drafts(current, areas_list, checks_by_app, cfg, workers):
    """Run drafting for all current applications, either sequentially or in parallel."""
    total = len(current)
    drafts = []

    if workers <= 1:
        for index, app in enumerate(current, start=1):
            app_checks = checks_by_app.get(app["application_id"], [])
            draft = _draft_one_application(app, areas_list, app_checks, cfg)
            drafts.append(draft)
            if index % 20 == 0 or index == total:
                print(f"drafted {index}/{total}")
        return drafts

    def worker_task(app):
        app_checks = checks_by_app.get(app["application_id"], [])
        return _draft_one_application(app, areas_list, app_checks, cfg)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for index, draft in enumerate(pool.map(worker_task, current), start=1):
            drafts.append(draft)
            if index % 20 == 0 or index == total:
                print(f"drafted {index}/{total}")

    return drafts


def main(argv=None):
    """Run the full pipeline from reading applications to writing output files."""
    parser = argparse.ArgumentParser(description="Brasswork application pipeline")
    parser.add_argument("--input", required=True, help="folder with applications.jsonl and areas.json")
    parser.add_argument("--output", required=True, help="folder for the output files")
    parser.add_argument("--offline", action="store_true", help="no network calls, no key; keyword drafting")
    parser.add_argument(
        "--provider",
        choices=["env", "ollama"],
        default="env",
        help="env = LLM_* variables (default); ollama = local Ollama shortcut",
    )
    parser.add_argument("--workers", type=int, default=1, help="drafts to run in parallel")
    args = parser.parse_args(argv)

    cfg = None
    if not args.offline:
        try:
            cfg = load_config(args.provider)
        except ConfigError as exc:
            print(f"Config error: {exc}", file=sys.stderr)
            return 2

    in_dir = Path(args.input)
    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)

    areas_text = (in_dir / "areas.json").read_text(encoding="utf-8")
    areas_doc = json.loads(areas_text)

    apps, rejected = read_applications(in_dir / "applications.jsonl")
    current, superseded = split_current_and_superseded(apps)

    checks = []
    checks_by_app = {}
    for app in current:
        app_checks = check_application(app, areas_doc)
        checks.extend(app_checks)
        checks_by_app[app["application_id"]] = app_checks

    workers = max(1, args.workers)
    drafts = _create_all_drafts(current, areas_doc["areas"], checks_by_app, cfg, workers)

    write_csv(out_dir / "rejected.csv", ["line_number", "application_id", "reason"], rejected)
    write_csv(out_dir / "superseded.csv", ["application_id", "replaced_by"], superseded)
    write_csv(
        out_dir / "rule_checks.csv",
        ["application_id", "area_id", "check", "result", "detail"],
        checks,
    )

    with open(out_dir / "drafts.jsonl", "w", encoding="utf-8") as file:
        for draft in drafts:
            file.write(json.dumps(draft, ensure_ascii=False) + "\n")

    with open(out_dir / "applications_clean.jsonl", "w", encoding="utf-8") as file:
        for app in current:
            clean_app = dict(app)
            clean_app.pop("_line", None)
            file.write(json.dumps(clean_app, ensure_ascii=False) + "\n")

    fallbacks = 0
    for draft in drafts:
        if draft["drafted_by"] == "offline-fallback":
            fallbacks += 1

    total_lines = len(apps) + len(rejected)
    print(
        f"read {total_lines} lines: {len(rejected)} rejected, {len(superseded)} superseded, "
        f"{len(current)} current, {fallbacks} model fallbacks. Files in {out_dir}/"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
