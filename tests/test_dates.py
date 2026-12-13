"""Date and waiting-period calculations: month ends, leap years, fractional periods."""

from datetime import date

import pytest

from policy_matching.text_utils import add_months, parse_date, parse_duration, waiting_period_end


@pytest.mark.parametrize(
    "start,months,expected",
    [
        (date(2024, 1, 31), 1, date(2024, 2, 29)),  # leap February
        (date(2023, 1, 31), 1, date(2023, 2, 28)),
        (date(2023, 1, 31), 3, date(2023, 4, 30)),
        (date(2024, 2, 29), 12, date(2025, 2, 28)),  # leap day + 1 year
        (date(2024, 2, 29), 48, date(2028, 2, 29)),
        (date(2025, 12, 31), 2, date(2026, 2, 28)),  # year rollover
        (date(2025, 11, 30), 3, date(2026, 2, 28)),
        (date(2025, 1, 15), 0, date(2025, 1, 15)),
        (date(2025, 1, 15), 24, date(2027, 1, 15)),
        (date(1999, 12, 31), 1, date(2000, 1, 31)),
    ],
)
def test_add_months(start, months, expected):
    assert add_months(start, months) == expected


@pytest.mark.parametrize(
    "start,text,expected",
    [
        (date(2024, 2, 29), "1 year", date(2025, 2, 28)),
        (date(2024, 2, 29), "one year", date(2025, 2, 28)),
        (date(2023, 3, 1), "366 days", date(2024, 3, 1)),
        (date(2024, 3, 1), "366 days", date(2025, 3, 2)),
        (date(2024, 3, 1), "365 days", date(2025, 3, 1)),
        (date(2025, 1, 1), "52 weeks", date(2025, 12, 31)),
        (date(2025, 1, 1), "2 weeks", date(2025, 1, 15)),
        (date(2025, 1, 1), "30 days", date(2025, 1, 31)),
        (date(2025, 1, 1), "0 days", date(2025, 1, 1)),
        (date(2025, 1, 31), "1 month", date(2025, 2, 28)),
        (date(2025, 1, 1), "0.5 months", date(2025, 1, 16)),  # 15 days
        (date(2025, 1, 1), "0.5 years", date(2025, 7, 1)),  # 6 months
        (date(2025, 1, 1), "1.25 years", date(2026, 4, 1)),  # 15 months
        (date(2025, 1, 1), "2.5 months", date(2025, 3, 17)),  # 75 days
        (date(2025, 1, 1), "1,000 days", date(2027, 9, 28)),
        (date(2025, 1, 1), "36 months", date(2028, 1, 1)),
        (date(2025, 1, 1), "three years", date(2028, 1, 1)),
    ],
)
def test_waiting_period_end(start, text, expected):
    assert waiting_period_end(start, text) == expected


@pytest.mark.parametrize("text", ["", "soon", "a long time", None, "years", "about twenty"])
def test_unclear_periods_give_no_date(text):
    assert waiting_period_end(date(2025, 1, 1), text) is None


@pytest.mark.parametrize("text", ["99999 years", "9999999 days", "5000000 months"])
def test_absurd_periods_give_no_date_instead_of_crashing(text):
    assert waiting_period_end(date(2025, 1, 1), text) is None


def test_period_ending_in_year_9999_does_not_crash():
    assert waiting_period_end(date(9998, 6, 1), "5 years") is None


def test_week_rounding_is_not_lossy():
    assert parse_duration("2 weeks") == (2, "week")
    assert parse_duration("90 days") == (90, "day")


@pytest.mark.parametrize(
    "value,expected",
    [
        ("2024-02-29", date(2024, 2, 29)),
        ("2024-02-30", None),
        ("2025-02-29", None),  # not a leap year
        ("2025-13-01", None),
        (" 2025-03-01 ", date(2025, 3, 1)),
        ("2025-03-01T10:30:00", date(2025, 3, 1)),
        ("01/03/2025", None),
        ("", None),
        (None, None),
        (date(2025, 3, 1), date(2025, 3, 1)),
    ],
)
def test_parse_date(value, expected):
    assert parse_date(value) == expected


# ---------- the boundary around a waiting period, through the whole matcher ----------

from helpers import clause, finding, simple_patient  # noqa: E402

from policy_matching import match_case  # noqa: E402

COVER = clause("C", "COVERAGE", "Cataract surgery is covered.")


def status_for(start, admission, period):
    wait = clause("W", "WAITING_PERIOD", f"Cataract has a waiting period of {period}.", {"duration": period})
    patient = simple_patient(admission_date=admission, discharge_date=admission)
    patient["case_context"]["policy_start_date"] = start
    return finding(match_case(patient, [COVER, wait]), "cataract")["status"]


@pytest.mark.parametrize(
    "start,admission,period,expected",
    [
        ("2023-02-28", "2024-02-27", "1 year", "CONFLICT"),  # one day early
        ("2023-02-28", "2024-02-28", "1 year", "SUPPORTED"),  # exactly one year: period is over
        ("2024-02-29", "2025-02-27", "1 year", "CONFLICT"),  # leap-day start
        ("2024-02-29", "2025-02-28", "1 year", "SUPPORTED"),
        ("2025-01-31", "2025-02-27", "1 month", "CONFLICT"),
        ("2025-01-31", "2025-02-28", "1 month", "SUPPORTED"),
        ("2025-01-01", "2025-07-01", "0.5 years", "SUPPORTED"),
        ("2025-01-01", "2025-06-30", "0.5 years", "CONFLICT"),
        ("2025-01-01", "2025-12-31", "52 weeks", "SUPPORTED"),
        ("2025-01-01", "2025-12-30", "52 weeks", "CONFLICT"),
    ],
)
def test_waiting_period_boundaries(start, admission, period, expected):
    assert status_for(start, admission, period) == expected


def test_unclear_policy_start_needs_review_not_a_guess():
    assert status_for("not a date", "2025-03-01", "1 year") == "NEEDS_REVIEW"
    assert status_for(None, "2025-03-01", "1 year") == "NEEDS_REVIEW"


def test_unparseable_duration_needs_review():
    assert status_for("2020-01-01", "2025-03-01", "a while") == "NEEDS_REVIEW"
