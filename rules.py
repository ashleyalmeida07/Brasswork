"""Rule checks. Plain code, no model. One function per rule, each returns (result, detail)."""
import calendar
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MIN_OVERLAP_MIN = 60
REF_MONDAY = date(2026, 11, 30)  # any Monday works; availability repeats weekly


def parse_date(value):
    try:
        return date.fromisoformat(str(value)[:10])
    except (ValueError, TypeError):
        return None


def age_on(dob, as_of):
    return as_of.year - dob.year - ((as_of.month, as_of.day) < (dob.month, dob.day))


def add_months(d, months):
    year, month0 = divmod(d.month - 1 + months, 12)
    year += d.year
    month = month0 + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


# ---------- individual rules ----------

def check_area_open(area):
    if area is None:
        return "fail", "unknown area"
    if area.get("status") != "open":
        until = area.get("closed_until")
        return "fail", f"{area['name']} is {area.get('status')}" + (f" until {until}" if until else "")
    return "pass", f"{area['name']} is open"


def check_age(app, area, as_of):
    dob = parse_date(app["applicant"].get("date_of_birth"))
    if dob is None or dob > as_of:
        return "unclear", "date_of_birth missing or invalid"
    age = age_on(dob, as_of)
    stated = app["applicant"].get("stated_age")
    try:
        if stated not in (None, "") and int(stated) != age:
            return "unclear", f"date_of_birth gives age {age} but stated_age is {stated}"
    except (ValueError, TypeError):
        return "unclear", f"stated_age {stated!r} is not a number"
    if age < area["min_age"]:
        return "fail", f"age {age} is below minimum {area['min_age']}"
    if age < area["guardian_below"]:
        guardian = app.get("guardian") or {}
        if str(guardian.get("name") or "").strip():
            return "pass", f"age {age}; named guardian {guardian['name']}"
        return "fail", f"age {age} is under {area['guardian_below']} and no named guardian"
    return "pass", f"age {age} (minimum {area['min_age']})"


def check_induction(app, area, as_of):
    needed = area["induction"]
    found = [i for i in app["inductions"] if isinstance(i, dict) and i.get("induction") == needed]
    if not found:
        return "fail", f"no {needed} on record"
    best_valid, problem = None, None
    for i in found:
        done = parse_date(i.get("completed_on"))
        if done is None or done > as_of:
            problem = f"{needed} has an invalid date: {i.get('completed_on')!r}"
            continue
        valid_until = add_months(done, 12)
        if as_of <= valid_until:  # valid through the last day, inclusive
            best_valid = (done, valid_until)
        elif problem is None:
            problem = f"{needed} completed {done} expired on {valid_until}"
    if best_valid:
        return "pass", f"{needed} completed {best_valid[0]}, valid until {best_valid[1]}"
    return ("unclear" if "invalid" in problem else "fail"), problem


def _minutes(hhmm):
    h, m = str(hhmm).split(":")
    return int(h) * 60 + int(m)


def _interval(day, start_min, end_min, tz):
    """Weekly slot -> (start, end) datetimes in the reference week. end 00:00 means midnight."""
    if end_min == 0:
        end_min = 1440
    if day not in DAYS or not (0 <= start_min < end_min <= 1440):
        return None
    midnight = datetime.combine(REF_MONDAY + timedelta(days=DAYS.index(day)), time(0), tzinfo=tz)
    return midnight + timedelta(minutes=start_min), midnight + timedelta(minutes=end_min)


def check_availability(app, area, slot_tz_name):
    avail = app["availability"]
    tz_name = avail.get("timezone")
    if not tz_name:
        return "unclear", "no timezone given"
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        return "unclear", f"unknown timezone {tz_name!r}"
    slot_tz = ZoneInfo(slot_tz_name)

    windows = []
    for w in avail["windows"]:
        try:
            iv = _interval(w["day"], _minutes(w["from"]), _minutes(w["to"]), tz)
        except (KeyError, ValueError, TypeError, AttributeError):
            iv = None
        if iv:
            windows.append((w, iv[0].astimezone(slot_tz), iv[1].astimezone(slot_tz)))
    if not windows:
        return "unclear", "no usable availability windows" + (f" (notes: {avail['notes']})" if avail["notes"] else "")

    for day, start, end in area["open_slots"]:
        slot = _interval(day, _minutes(start), _minutes(end), slot_tz)
        for week_shift in (-7, 0, 7):  # a window can wrap past Sunday/Monday after a timezone change
            s0, s1 = slot[0] + timedelta(days=week_shift), slot[1] + timedelta(days=week_shift)
            for w, w0, w1 in windows:
                overlap = (min(s1, w1) - max(s0, w0)).total_seconds() / 60
                if overlap >= MIN_OVERLAP_MIN:
                    return "pass", f"{w['day']} {w['from']}-{w['to']} ({tz_name}) overlaps {day} {start}-{end} by {int(overlap)} min"
    return "fail", f"no window overlaps {area['name']} hours by {MIN_OVERLAP_MIN}+ min"


# ---------- all rules for one application ----------

def check_application(app, areas_doc):
    as_of = date.fromisoformat(areas_doc["as_of"])
    by_id = {a["area_id"]: a for a in areas_doc["areas"]}
    rows, seen = [], set()
    for area_id in app["requested_areas"]:
        if area_id in seen:
            continue
        seen.add(area_id)
        area = by_id.get(area_id)

        def row(check, result_detail):
            rows.append({"application_id": app["application_id"], "area_id": area_id,
                         "check": check, "result": result_detail[0], "detail": result_detail[1]})

        row("area_open", check_area_open(area))
        if rows[-1]["result"] != "pass":
            continue  # closed or unknown: only the area_open row
        row("age", check_age(app, area, as_of))
        row("induction", check_induction(app, area, as_of))
        row("availability", check_availability(app, area, areas_doc["slot_timezone"]))
    return rows
