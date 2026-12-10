"""Rule checks written in plain Python (no AI model).

Each rule function returns a tuple: (result, detail),
where result is 'pass', 'fail', or 'unclear'.
"""

import calendar
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MIN_OVERLAP_MIN = 60
REF_MONDAY = date(2026, 11, 30)  # Any Monday works because availability repeats weekly.


def parse_date(value):
    """Parse a YYYY-MM-DD date string, or return None if invalid."""
    if value is None:
        return None
    try:
        date_part = str(value)[:10]
        return date.fromisoformat(date_part)
    except (ValueError, TypeError):
        return None


def age_on(dob, as_of):
    """Calculate a person's age in full years on the given date."""
    years = as_of.year - dob.year
    # Subtract 1 if their birthday has not happened yet this year.
    if (as_of.month, as_of.day) < (dob.month, dob.day):
        years -= 1
    return years


def add_months(d, months):
    """Add a number of months to a date, clamping to the end of shorter months."""
    total_months = (d.month - 1) + months
    year = d.year + (total_months // 12)
    month = (total_months % 12) + 1
    last_day_of_month = calendar.monthrange(year, month)[1]
    day = min(d.day, last_day_of_month)
    return date(year, month, day)


# ---------- individual rules ----------

def check_area_open(area):
    """Check whether the requested workshop area exists and is currently open."""
    if area is None:
        return "fail", "unknown area"

    status = area.get("status")
    if status != "open":
        message = f"{area['name']} is {status}"
        closed_until = area.get("closed_until")
        if closed_until:
            message = f"{message} until {closed_until}"
        return "fail", message

    return "pass", f"{area['name']} is open"


def check_age(app, area, as_of):
    """Check minimum age, stated-age consistency, and guardian requirement."""
    applicant = app["applicant"]
    dob = parse_date(applicant.get("date_of_birth"))
    if dob is None or dob > as_of:
        return "unclear", "date_of_birth missing or invalid"

    age = age_on(dob, as_of)
    stated = applicant.get("stated_age")
    if stated is not None and stated != "":
        try:
            stated_age = int(stated)
        except (ValueError, TypeError):
            return "unclear", f"stated_age {stated!r} is not a number"
        if stated_age != age:
            return "unclear", f"date_of_birth gives age {age} but stated_age is {stated}"

    if age < area["min_age"]:
        return "fail", f"age {age} is below minimum {area['min_age']}"

    if age < area["guardian_below"]:
        guardian = app.get("guardian")
        if isinstance(guardian, dict):
            guardian_name = str(guardian.get("name") or "").strip()
        else:
            guardian_name = ""

        if guardian_name:
            return "pass", f"age {age}; named guardian {guardian['name']}"
        return "fail", f"age {age} is under {area['guardian_below']} and no named guardian"

    return "pass", f"age {age} (minimum {area['min_age']})"


def check_induction(app, area, as_of):
    """Check whether the applicant has a valid safety induction within 12 months."""
    needed = area["induction"]

    matching_records = []
    for item in app["inductions"]:
        if isinstance(item, dict) and item.get("induction") == needed:
            matching_records.append(item)

    if not matching_records:
        return "fail", f"no {needed} on record"

    best_valid = None
    invalid_problem = None
    expired_problem = None

    for record in matching_records:
        raw_date = record.get("completed_on")
        done = parse_date(raw_date)
        if done is None or done > as_of:
            invalid_problem = f"{needed} has an invalid date: {raw_date!r}"
            continue

        valid_until = add_months(done, 12)
        if as_of <= valid_until:  # Valid through the last day, inclusive.
            best_valid = (done, valid_until)
        elif expired_problem is None:
            expired_problem = f"{needed} completed {done} expired on {valid_until}"

    if best_valid is not None:
        done_date, valid_date = best_valid
        return "pass", f"{needed} completed {done_date}, valid until {valid_date}"

    if invalid_problem is not None:
        return "unclear", invalid_problem

    return "fail", expired_problem


def _minutes(hhmm):
    """Convert 'HH:MM' text into minutes since midnight."""
    parts = str(hhmm).split(":")
    hours = int(parts[0])
    minutes = int(parts[1])
    return (hours * 60) + minutes


def _interval(day, start_min, end_min, tz):
    """Convert a weekly day + minute range into (start, end) datetimes."""
    if end_min == 0:
        end_min = 1440  # 00:00 at the end of a range means midnight.
    if day not in DAYS:
        return None
    if not (0 <= start_min < end_min <= 1440):
        return None

    day_offset = DAYS.index(day)
    target_date = REF_MONDAY + timedelta(days=day_offset)
    midnight = datetime.combine(target_date, time(0), tzinfo=tz)
    start_dt = midnight + timedelta(minutes=start_min)
    end_dt = midnight + timedelta(minutes=end_min)
    return start_dt, end_dt


def check_availability(app, area, slot_tz_name):
    """Check whether any applicant availability window overlaps open slots by 60+ minutes."""
    avail = app["availability"]
    tz_name = avail.get("timezone")
    if not tz_name:
        return "unclear", "no timezone given"

    try:
        applicant_tz = ZoneInfo(tz_name)
    except Exception:
        return "unclear", f"unknown timezone {tz_name!r}"

    slot_tz = ZoneInfo(slot_tz_name)

    converted_windows = []
    for window in avail["windows"]:
        try:
            start_min = _minutes(window["from"])
            end_min = _minutes(window["to"])
            interval = _interval(window["day"], start_min, end_min, applicant_tz)
        except (KeyError, ValueError, TypeError, AttributeError):
            interval = None

        if interval is not None:
            start_in_slot_tz = interval[0].astimezone(slot_tz)
            end_in_slot_tz = interval[1].astimezone(slot_tz)
            converted_windows.append((window, start_in_slot_tz, end_in_slot_tz))

    if not converted_windows:
        message = "no usable availability windows"
        if avail["notes"]:
            message = f"{message} (notes: {avail['notes']})"
        return "unclear", message

    for day, start_str, end_str in area["open_slots"]:
        slot = _interval(day, _minutes(start_str), _minutes(end_str), slot_tz)
        if slot is None:
            continue

        # Also check -7 and +7 days in case timezone conversion crosses Sunday/Monday.
        for week_shift in (-7, 0, 7):
            slot_start = slot[0] + timedelta(days=week_shift)
            slot_end = slot[1] + timedelta(days=week_shift)

            for window, win_start, win_end in converted_windows:
                overlap_start = max(slot_start, win_start)
                overlap_end = min(slot_end, win_end)
                overlap_minutes = (overlap_end - overlap_start).total_seconds() / 60

                if overlap_minutes >= MIN_OVERLAP_MIN:
                    return (
                        "pass",
                        f"{window['day']} {window['from']}-{window['to']} ({tz_name}) "
                        f"overlaps {day} {start_str}-{end_str} by {int(overlap_minutes)} min",
                    )

    return "fail", f"no window overlaps {area['name']} hours by {MIN_OVERLAP_MIN}+ min"


# ---------- all rules for one application ----------

def _make_check_row(application_id, area_id, check_name, result_tuple):
    """Build one rule-check dictionary for CSV/API output."""
    return {
        "application_id": application_id,
        "area_id": area_id,
        "check": check_name,
        "result": result_tuple[0],
        "detail": result_tuple[1],
    }


def check_application(app, areas_doc):
    """Run all applicable rule checks for every area requested by one application."""
    as_of = date.fromisoformat(areas_doc["as_of"])

    areas_by_id = {}
    for area in areas_doc["areas"]:
        areas_by_id[area["area_id"]] = area

    rows = []
    seen_areas = set()

    for area_id in app["requested_areas"]:
        if area_id in seen_areas:
            continue
        seen_areas.add(area_id)

        area = areas_by_id.get(area_id)

        area_open_result = check_area_open(area)
        rows.append(_make_check_row(app["application_id"], area_id, "area_open", area_open_result))

        if area_open_result[0] != "pass":
            # Closed or unknown area: stop checking further rules for this area.
            continue

        age_result = check_age(app, area, as_of)
        rows.append(_make_check_row(app["application_id"], area_id, "age", age_result))

        induction_result = check_induction(app, area, as_of)
        rows.append(_make_check_row(app["application_id"], area_id, "induction", induction_result))

        availability_result = check_availability(app, area, areas_doc["slot_timezone"])
        rows.append(_make_check_row(app["application_id"], area_id, "availability", availability_result))

    return rows
