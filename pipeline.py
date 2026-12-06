"""Command line pipeline.

python pipeline.py --input data --output output [--offline] [--provider ollama] [--workers 4]
"""
import argparse
import csv
import json
import re
import sys
import unicodedata
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from drafting import draft_text
from llm import ConfigError, load_config
from rules import check_application

DEFAULT_TZ = ZoneInfo("Asia/Kolkata")


# ---------------------------------------------------------------- step 1: read and validate
def read_applications(path):
    """Return (valid_apps, rejected). Each app is the parsed dict plus '_line'."""
    valid, rejected, seen_ids = [], [], {}
    with open(path, "rb") as f:
        for line_number, raw in enumerate(f, start=1):
            def reject(reason, app_id=""):
                rejected.append({"line_number": line_number, "application_id": app_id, "reason": reason})

            try:
                text = raw.decode("utf-8-sig").strip()
            except UnicodeDecodeError:
                reject("not valid UTF-8")
                continue
            if not text:
                reject("empty line")
                continue
            try:
                app = json.loads(text)
            except json.JSONDecodeError as e:
                reject(f"invalid JSON: {e.msg}")
                continue
            reason = validate(app)
            app_id = app.get("application_id", "") if isinstance(app, dict) else ""
            if reason is None and app_id in seen_ids:
                reason = f"duplicate application_id (first seen on line {seen_ids[app_id]})"
            if reason:
                reject(reason, app_id if isinstance(app_id, str) else "")
                continue
            seen_ids[app_id] = line_number
            app = normalise(app)
            app["_line"] = line_number
            valid.append(app)
    return valid, rejected


def validate(app):
    """Return a reason string if the line is unusable, else None. Required fields come from the data dictionary."""
    if not isinstance(app, dict):
        return "line is not a JSON object"
    if not isinstance(app.get("application_id"), str) or not app["application_id"].strip():
        return "missing application_id"
    applicant = app.get("applicant")
    if not isinstance(applicant, dict) or not str(applicant.get("name") or "").strip():
        return "missing applicant name"
    if not str(applicant.get("email") or "").strip() and not str(applicant.get("phone") or "").strip():
        return "no email or phone"
    areas = app.get("requested_areas")
    if not isinstance(areas, list) or not [a for a in areas if isinstance(a, str) and a.strip()]:
        return "no requested areas"
    return None


def normalise(app):
    """Make optional fields safe to read, so later code does not need try/except everywhere."""
    app["requested_areas"] = [a.strip() for a in app["requested_areas"] if isinstance(a, str) and a.strip()]
    avail = app.get("availability") if isinstance(app.get("availability"), dict) else {}
    app["availability"] = {"timezone": avail.get("timezone"),
                           "windows": avail.get("windows") if isinstance(avail.get("windows"), list) else [],
                           "notes": str(avail.get("notes") or "")}
    if not isinstance(app.get("inductions"), list):
        app["inductions"] = []
    app["guardian"] = app["guardian"] if isinstance(app.get("guardian"), dict) else None
    app["experience"] = str(app.get("experience") or "")
    app["project_idea"] = str(app.get("project_idea") or "")
    return app


# ---------------------------------------------------------------- step 2: people who apply again
def person_key(app):
    """Same person = same name and date of birth. Email alone is not enough: families share one."""
    name = unicodedata.normalize("NFKC", app["applicant"]["name"])
    name = re.sub(r"[\u200b-\u200f\ufeff]", "", name)
    return " ".join(name.casefold().split()), str(app["applicant"].get("date_of_birth") or "")


def submitted(app):
    try:
        dt = datetime.fromisoformat(str(app.get("submitted_at")).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=DEFAULT_TZ)
    except ValueError:
        return datetime.min.replace(tzinfo=DEFAULT_TZ)


def split_current_and_superseded(apps):
    groups = defaultdict(list)
    for app in apps:
        groups[person_key(app)].append(app)
    current, superseded = [], []
    for group in groups.values():
        group.sort(key=lambda a: (submitted(a), a["_line"]))  # latest submission last
        newest = group[-1]
        current.append(newest)
        superseded += [{"application_id": a["application_id"], "replaced_by": newest["application_id"]}
                       for a in group[:-1]]
    current.sort(key=lambda a: a["_line"])
    return current, superseded


# ---------------------------------------------------------------- output helpers
def write_csv(path, fields, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def rule_reasons(checks):
    """Rule results that a person should look at (closed/unknown area, age problem, anything unclear)."""
    reasons = []
    for c in checks:
        if c["result"] == "unclear":
            reasons.append(f"{c['area_id']} {c['check']} unclear: {c['detail']}")
        elif c["check"] == "area_open" and c["result"] == "fail":
            reasons.append(f"{c['area_id']} not available: {c['detail']}")
        elif c["check"] == "age" and c["result"] == "fail":
            reasons.append(f"{c['area_id']} age rule failed: {c['detail']}")
    return reasons


def main(argv=None):
    p = argparse.ArgumentParser(description="Brasswork application pipeline")
    p.add_argument("--input", required=True, help="folder with applications.jsonl and areas.json")
    p.add_argument("--output", required=True, help="folder for the output files")
    p.add_argument("--offline", action="store_true", help="no network calls, no key; keyword drafting")
    p.add_argument("--provider", choices=["env", "ollama"], default="env",
                   help="env = LLM_* variables (default); ollama = local Ollama shortcut")
    p.add_argument("--workers", type=int, default=1, help="drafts to run in parallel")
    args = p.parse_args(argv)

    cfg = None
    if not args.offline:
        try:
            cfg = load_config(args.provider)
        except ConfigError as e:
            print(f"Config error: {e}", file=sys.stderr)
            return 2

    in_dir, out_dir = Path(args.input), Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)
    areas_doc = json.loads((in_dir / "areas.json").read_text(encoding="utf-8"))

    apps, rejected = read_applications(in_dir / "applications.jsonl")
    current, superseded = split_current_and_superseded(apps)

    checks = []
    for app in current:
        checks += check_application(app, areas_doc)
    checks_by_app = defaultdict(list)
    for c in checks:
        checks_by_app[c["application_id"]].append(c)

    def draft_one(app):
        draft = draft_text(app["experience"], app["project_idea"], areas_doc["areas"], cfg)
        reasons = rule_reasons(checks_by_app[app["application_id"]])
        draft["review_reasons"] += reasons
        draft["needs_review"] = draft["needs_review"] or bool(reasons)
        return {"application_id": app["application_id"], **draft}

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        drafts = []
        for i, d in enumerate(pool.map(draft_one, current), start=1):
            drafts.append(d)
            if i % 20 == 0 or i == len(current):
                print(f"drafted {i}/{len(current)}")

    write_csv(out_dir / "rejected.csv", ["line_number", "application_id", "reason"], rejected)
    write_csv(out_dir / "superseded.csv", ["application_id", "replaced_by"], superseded)
    write_csv(out_dir / "rule_checks.csv", ["application_id", "area_id", "check", "result", "detail"], checks)
    with open(out_dir / "drafts.jsonl", "w", encoding="utf-8") as f:
        for d in drafts:
            f.write(json.dumps(d, ensure_ascii=False) + "\n")
    with open(out_dir / "applications_clean.jsonl", "w", encoding="utf-8") as f:  # the review app reads this
        for app in current:
            f.write(json.dumps({k: v for k, v in app.items() if k != "_line"}, ensure_ascii=False) + "\n")

    fallbacks = sum(d["drafted_by"] == "offline-fallback" for d in drafts)
    print(f"read {len(apps) + len(rejected)} lines: {len(rejected)} rejected, {len(superseded)} superseded, "
          f"{len(current)} current, {fallbacks} model fallbacks. Files in {out_dir}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
