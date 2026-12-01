"""Day-count arithmetic per SPEC 2.2.4, shared by every producer and the conformance validator.

`day_count` and `elapsed_days` (published instants, to the nanosecond) are SPEC 2.2.4's whole
elapsed days; every other helper derives from them, so the two sides can never round differently.
"""

from __future__ import annotations

import math
import re
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from .classification import is_time_of_day_type
from .temporal_range import leading_year


FreshnessClassification = Literal["live", "stale", "dormant"]

LIVE_CEILING_DAYS = 7
STALE_CEILING_DAYS = 90

_DAY_NANOSECONDS = 86_400_000_000_000
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_FINE_FRACTION_RE = re.compile(r"\.\d{6}(\d{1,3})\d*(?=[Zz]|[+-]\d{2}(?::?\d{2})?$|$)")
_CALENDAR_RE = re.compile(
    r"^(?P<sign>[+-]?)(?P<year>\d{1,9})-(?P<month>\d{2})-(?P<day>\d{2})"
    r"(?:[T ](?P<hour>\d{2}):(?P<minute>\d{2})(?::(?P<second>\d{2})(?:\.(?P<fraction>\d{1,9}))?)?)?"
    r"\s*(?P<zone>[Zz]|[+-]\d{2}(?::?\d{2})?)?"
    r"(?P<era>\s*\(?BC\)?)?$",
)


def day_count(earlier: datetime, later: datetime) -> int:
    """Whole elapsed days between two instants, fractional seconds included, with no float."""

    return (later - earlier) // timedelta(days=1)


def parse_instant(value: object) -> datetime | None:
    """`value` as a UTC-aware datetime, or None when it carries no date to compute against.

    A date reads as midnight UTC, an int as a YEAR's Jan 1, and a naive reading as UTC (SPEC 2.2.4).
    """

    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)

    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC)

    if isinstance(value, int) and not isinstance(value, bool):
        try:
            return datetime(value, 1, 1, tzinfo=UTC)
        except ValueError:
            return None

    if not isinstance(value, str):
        return None

    # `fromisoformat` refuses the lower-case UTC designator RFC 3339 permits.
    text = value[:-1] + "Z" if value.endswith("z") else value

    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None

    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def sub_microsecond(value: object) -> int:
    """The nanoseconds past the microsecond a string's seventh to ninth fraction digits spell."""

    if not isinstance(value, str) or (match := _FINE_FRACTION_RE.search(value)) is None:
        return 0

    return int(match[1].ljust(3, "0"))


def instant_nanoseconds(value: object) -> int | None:
    """`value` as nanoseconds since the epoch at any year, digits past the sixth kept; None when
    it names no instant (SPEC 2.2.4).
    """

    if (instant := parse_instant(value)) is not None:
        return (instant - _EPOCH) // timedelta(microseconds=1) * 1000 + sub_microsecond(value)

    return _calendar_nanoseconds(value) if isinstance(value, str) else None


def names_no_instant(value: object) -> bool:
    """Whether a published bound is `infinity`, `-infinity`, a date no calendar day matches or a
    MySQL `YEAR`'s zero value - the values no day count reaches (SPEC 2.2.4).
    """

    if isinstance(value, int) and not isinstance(value, bool):
        return value == 0

    if (year := leading_year(value)) is None:
        return False

    return math.isinf(year.year) or instant_nanoseconds(value) is None


def later_than_every_instant(value: object) -> bool:
    """Whether `value` is `infinity`, a maximum that has not happened yet (SPEC 2.2.4)."""

    year = leading_year(value)

    return year is not None and math.isinf(year.year) and year.year > 0


def elapsed_days(earlier: object, later: object) -> int | None:
    """`day_count` between two published instants, to the nanosecond; None if one is unparseable."""

    start = instant_nanoseconds(earlier)
    end = instant_nanoseconds(later)

    if start is None or end is None:
        return None

    return (end - start) // _DAY_NANOSECONDS


def age_days(range_max: object, profiled_at: object, sql_type: str) -> int | None:
    """SPEC 2.2.4's `max_age_days`: `0` for a time of day and for `infinity`, else
    `max(0, day_count(range_max, profiled_at))`; None where the maximum names no instant.
    """

    if is_time_of_day_type(sql_type) or later_than_every_instant(range_max):
        return 0

    days = elapsed_days(range_max, profiled_at)

    return None if days is None else max(0, days)


def day_span(low: object, high: object, sql_type: str) -> int | None:
    """SPEC 2.2.4's `range.span_days`: `0` for a time of day, else `day_count(low, high)`; None
    where a bound names no instant.
    """

    if is_time_of_day_type(sql_type):
        return 0

    return elapsed_days(low, high)


def freshness_classification(days: int) -> FreshnessClassification:
    """SPEC 2.2.4 thresholds: `live` under 7 days, `stale` under 90, `dormant` otherwise."""

    if days < LIVE_CEILING_DAYS:
        return "live"
    elif days < STALE_CEILING_DAYS:
        return "stale"
    else:
        return "dormant"


def negative_max_age_refusal(subject: str, value: float) -> str:
    """Why a negative `max_age_days` is refused, wherever one is read; `subject` names its site."""

    return (
        f"{subject} is {value}, which no print can ever satisfy: every table re-extracts on every "
        f"run and check reports every one of them stale. Use 0 to ask for that deliberately, or a "
        f"positive number of days."
    )


def _calendar_nanoseconds(text: str) -> int | None:
    match = _CALENDAR_RE.match(text.strip())

    if match is None:
        return None

    year = int(match["year"])

    if match["era"]:
        if match["sign"] or year == 0:
            return None

        year = 1 - year
    elif match["sign"] == "-":
        year = -year

    month, day = int(match["month"]), int(match["day"])
    hour, minute, second = (
        int(match["hour"] or 0),
        int(match["minute"] or 0),
        int(match["second"] or 0),
    )

    if not (1 <= month <= 12 and 1 <= day <= _days_in_month(year, month)):
        return None

    if hour > 23 or minute > 59 or second > 59:
        return None

    fraction = int((match["fraction"] or "").ljust(9, "0"))
    seconds = (
        _days_from_civil(year, month, day) * 86_400
        + hour * 3600
        + minute * 60
        + second
        - _offset_seconds(match["zone"])
    )

    return seconds * 1_000_000_000 + fraction


def _days_in_month(year: int, month: int) -> int:
    if month == 2:
        return 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28

    return 30 if month in (4, 6, 9, 11) else 31


def _days_from_civil(year: int, month: int, day: int) -> int:
    shifted = year - 1 if month <= 2 else year
    era = shifted // 400
    year_of_era = shifted - era * 400
    day_of_year = (153 * (month + (-3 if month > 2 else 9)) + 2) // 5 + day - 1
    day_of_era = year_of_era * 365 + year_of_era // 4 - year_of_era // 100 + day_of_year

    return era * 146_097 + day_of_era - 719_468


def _offset_seconds(zone: str | None) -> int:
    if zone is None or zone in ("Z", "z"):
        return 0

    digits = zone[1:].replace(":", "")
    seconds = int(digits[:2]) * 3600 + int(digits[2:4] or 0) * 60

    return -seconds if zone[0] == "-" else seconds
