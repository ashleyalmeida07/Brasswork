import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from rules import add_months, check_age, check_availability, check_induction

AS_OF = date(2026, 12, 1)
WOOD = {"area_id": "WOOD", "name": "Woodshop", "min_age": 16, "guardian_below": 18, "induction": "IND-WOOD",
        "open_slots": [["Tue", "18:00", "21:00"], ["Sat", "10:00", "16:00"]]}


def app(dob="1990-01-01", guardian=None, inductions=(), tz="Asia/Kolkata", windows=(), stated=None):
    return {"applicant": {"date_of_birth": dob, "stated_age": stated}, "guardian": guardian,
            "inductions": list(inductions),
            "availability": {"timezone": tz, "windows": list(windows), "notes": ""}}


def test_age_birthday_not_yet_reached():
    assert check_age(app(dob="2010-12-02"), WOOD, AS_OF)[0] == "fail"       # 15, one day short of 16
    assert check_age(app(dob="2010-12-01", guardian={"name": "A"}), WOOD, AS_OF)[0] == "pass"  # turns 16 today


def test_minor_needs_named_guardian():
    assert check_age(app(dob="2009-01-01"), WOOD, AS_OF)[0] == "fail"
    assert check_age(app(dob="2009-01-01", guardian={"name": " "}), WOOD, AS_OF)[0] == "fail"
    assert check_age(app(dob="2009-01-01", guardian={"name": "Asha"}), WOOD, AS_OF)[0] == "pass"


def test_stated_age_mismatch_is_unclear():
    assert check_age(app(dob="2011-04-07", stated=19), WOOD, AS_OF)[0] == "unclear"


def test_induction_valid_twelve_months():
    ind = lambda d: [{"induction": "IND-WOOD", "completed_on": d}]
    assert check_induction(app(inductions=ind("2025-12-01")), WOOD, AS_OF)[0] == "pass"   # last valid day
    assert check_induction(app(inductions=ind("2025-11-30")), WOOD, AS_OF)[0] == "fail"   # expired yesterday
    assert check_induction(app(inductions=[]), WOOD, AS_OF)[0] == "fail"
    assert check_induction(app(inductions=[{"induction": "IND-ELEC", "completed_on": "2026-01-01"}]), WOOD, AS_OF)[0] == "fail"


def test_add_months_leap_day():
    assert add_months(date(2024, 2, 29), 12) == date(2025, 2, 28)


def test_availability_same_timezone():
    w = [{"day": "Sat", "from": "14:00", "to": "15:00"}]
    assert check_availability(app(windows=w), WOOD, "Asia/Kolkata")[0] == "pass"         # exactly 60 min
    w = [{"day": "Sat", "from": "15:30", "to": "17:00"}]
    assert check_availability(app(windows=w), WOOD, "Asia/Kolkata")[0] == "fail"         # only 30 min


def test_availability_converts_timezone():
    # 05:00-07:00 London (GMT in winter) = 10:30-12:30 India, inside Saturday 10:00-16:00
    w = [{"day": "Sat", "from": "05:00", "to": "07:00"}]
    assert check_availability(app(tz="Europe/London", windows=w), WOOD, "Asia/Kolkata")[0] == "pass"
    assert check_availability(app(tz="Asia/Kolkata", windows=w), WOOD, "Asia/Kolkata")[0] == "fail"


def test_availability_missing_timezone_or_windows_is_unclear():
    w = [{"day": "Sat", "from": "10:00", "to": "12:00"}]
    assert check_availability(app(tz=None, windows=w), WOOD, "Asia/Kolkata")[0] == "unclear"
    assert check_availability(app(windows=[]), WOOD, "Asia/Kolkata")[0] == "unclear"


def test_window_ending_at_midnight():
    w = [{"day": "Tue", "from": "20:00", "to": "00:00"}]   # 00:00 means end of day
    assert check_availability(app(windows=w), WOOD, "Asia/Kolkata")[0] == "pass"            # 20:00-21:00 overlap = 60
