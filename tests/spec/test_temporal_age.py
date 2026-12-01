"""Day-count arithmetic (spec/temporal_age.py): the `freshness` rule the validator recomputes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from dbprint.spec.temporal_age import (
    age_days,
    day_count,
    day_span,
    elapsed_days,
    freshness_classification,
    instant_nanoseconds,
    names_no_instant,
    parse_instant,
)


class TestNamesNoInstant:
    """SPEC 2.2.4: the values no day count reaches."""

    @pytest.mark.parametrize(
        "value",
        ["infinity", "-infinity", "Infinity", "0000-00-00", "2024-05-00", "2026-02-30", 0],
    )
    def test_sentinels_and_zero_dates(self, value: object) -> None:
        assert names_no_instant(value)

    @pytest.mark.parametrize(
        "value",
        ["2016-01-01", "0100-03-15 BC", "12000-01-01", "08:00:00", 1960, None],
    )
    def test_instants_and_date_less_readings(self, value: object) -> None:
        assert not names_no_instant(value)


_EQUALS = [
    pytest.param(
        lambda: elapsed_days("2026-03-04T00:00:00.000000600", "2026-03-05T00:00:00.000000400"),
        0,
        id="TestNanosecondInstants.test_a_span_short_of_a_day_by_200_nanoseconds_is_no_day",
    ),
    pytest.param(
        lambda: elapsed_days("2026-03-04T00:00:00.000000600", "2026-03-05T00:00:00.000000600"),
        1,
        id="TestNanosecondInstants.test_a_span_short_of_a_day_by_200_nanoseconds_is_no_day",
    ),
    pytest.param(
        lambda: elapsed_days("0199-03-15 BC", "0100-03-15 BC"),
        36159,
        id="TestAnyYear.test_a_span_outside_the_calendar",
    ),
    pytest.param(
        lambda: elapsed_days("2020-01-01", "12000-01-01"),
        3645120,
        id="TestAnyYear.test_a_span_outside_the_calendar",
    ),
    pytest.param(
        lambda: elapsed_days("1970-01-01T00:00:00", "52030-01-01T00:00:00"),
        18284040,
        id="TestAnyYear.test_a_span_outside_the_calendar",
    ),
    pytest.param(
        lambda: day_span("08:00:00", "17:00:00", "time"),
        0,
        id="TestDaySpan.test_a_time_of_day_spans_zero",
    ),
    pytest.param(
        lambda: age_days("1400-03-01T12:18:38.000001", "2026-09-24T12:18:38Z", "timestamp"),
        228848,
        id="TestDayCount.test_a_far_past_maximum_one_microsecond_past_the_clock_ages_exactly",
    ),
    pytest.param(
        lambda: age_days("2026-03-04T06:00:00.000000100Z", "2026-03-05T06:00:00Z", "timestamp"),
        0,
        id="TestNanosecondInstants.test_a_maximum_one_nanosecond_into_a_day_ages_a_day_less",
    ),
    pytest.param(
        lambda: age_days("2026-08-11T00:00:00Z", "2026-08-17T00:00:00Z", "timestamp"),
        6,
        id="TestAgeDays.test_the_age_of_a_maximum",
    ),
    pytest.param(
        lambda: age_days("3000-01-01T00:00:00Z", "2026-08-17T00:00:00Z", "timestamp"),
        0,
        id="TestAgeDays.test_the_age_of_a_maximum",
    ),
    pytest.param(
        lambda: age_days("infinity", "2026-08-17T00:00:00Z", "date"),
        0,
        id="TestAgeDays.test_the_age_of_a_maximum",
    ),
    pytest.param(
        lambda: age_days("16:47:47", "2026-08-17T00:00:00Z", "time"),
        0,
        id="TestAgeDays.test_the_age_of_a_maximum",
    ),
    pytest.param(
        lambda: age_days(1960, "2026-08-17T00:00:00Z", "year"),
        24335,
        id="TestAgeDays.test_the_age_of_a_maximum",
    ),
    pytest.param(
        lambda: age_days("2024-05-00", "2026-08-17T00:00:00Z", "date"),
        None,
        id="TestAgeDays.test_the_age_of_a_maximum",
    ),
    pytest.param(
        lambda: age_days("-infinity", "2026-08-17T00:00:00Z", "date"),
        None,
        id="TestAgeDays.test_the_age_of_a_maximum",
    ),
    pytest.param(
        lambda: age_days("0100-03-15 BC", "2026-11-14T21:53:36Z", "date"),
        776385,
        id="TestAgeDays.test_a_bc_maximum_ages_by_the_whole_days_since",
    ),
    pytest.param(
        lambda: parse_instant("2026-08-10T16:47:47Z"),
        datetime(2026, 8, 10, 16, 47, 47, tzinfo=UTC),
        id="TestParseInstant.test_a_zone_aware_string_parses",
    ),
    pytest.param(
        lambda: parse_instant("2026-08-10T16:47:47"),
        datetime(2026, 8, 10, 16, 47, 47, tzinfo=UTC),
        id="TestParseInstant.test_a_naive_string_is_read_as_utc",
    ),
    pytest.param(
        lambda: parse_instant("2026-08-10"),
        datetime(2026, 8, 10, tzinfo=UTC),
        id="TestParseInstant.test_a_date_only_string_parses_at_midnight",
    ),
    pytest.param(
        lambda: parse_instant(1960),
        datetime(1960, 1, 1, tzinfo=UTC),
        id="TestParseInstant.test_a_bare_year_int_is_read_as_january_first",
    ),
    pytest.param(
        lambda: parse_instant(datetime(2026, 8, 10, 16, 47, 47)),
        datetime(2026, 8, 10, 16, 47, 47, tzinfo=UTC),
        id="TestParseInstant.test_a_datetime_object_passes_through_normalized",
    ),
    pytest.param(
        lambda: parse_instant("2025-01-01T10:00:00z"),
        datetime(2025, 1, 1, 10, tzinfo=UTC),
        id="TestAnyYear.test_a_lower_case_z_is_utc",
    ),
    pytest.param(
        lambda: parse_instant(datetime(2024, 1, 1, 12, tzinfo=timezone(timedelta(hours=2)))),
        datetime(2024, 1, 1, 10, tzinfo=UTC),
        id="test_an_aware_instant_keeps_its_offset",
    ),
    pytest.param(
        lambda: instant_nanoseconds("2026-03-04T06:00:00.000000100Z"),
        1772604000000000100,
        id="TestNanosecondInstants.test_digits_past_the_sixth_are_kept",
    ),
    pytest.param(
        lambda: instant_nanoseconds("2026-03-04T06:00:00.000000100+02:00"),
        1772596800000000100,
        id="TestNanosecondInstants.test_digits_past_the_sixth_are_kept",
    ),
    pytest.param(
        lambda: instant_nanoseconds("1969-12-31T23:59:59.999999999"),
        -1,
        id="TestNanosecondInstants.test_an_instant_before_the_epoch_keeps_its_last_nanosecond",
    ),
    pytest.param(
        lambda: instant_nanoseconds("2026-03-04T06:00:00.500000"),
        1772604000500000000,
        id="TestNanosecondInstants.test_a_microsecond_spelling_reads_as_before",
    ),
    pytest.param(
        lambda: instant_nanoseconds("-99-03-15"),
        instant_nanoseconds("0100-03-15 BC"),
        id="TestAnyYear.test_two_bc_spellings_read_the_same_day",
    ),
    pytest.param(
        lambda: instant_nanoseconds("9999-12-31T23:59:59.999999"),
        253402300799999999000,
        id="TestAnyYear.test_the_last_microsecond_of_the_calendar",
    ),
    pytest.param(
        lambda: day_count(datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 7, tzinfo=UTC)),
        6,
        id="TestDayCount.test_a_six_day_gap_counts_six",
    ),
    pytest.param(
        lambda: day_count(
            datetime(2026, 1, 1, 1, 0, 0, tzinfo=UTC),
            datetime(2026, 1, 1, 20, 0, 0, tzinfo=UTC),
        ),
        0,
        id="TestDayCount.test_a_sub_day_span_floors_to_zero",
    ),
    pytest.param(
        lambda: day_count(
            datetime(2026, 1, 1, 23, 50, 0, tzinfo=UTC),
            datetime(2026, 1, 2, 0, 10, 0, tzinfo=UTC),
        ),
        0,
        id="TestDayCount.test_a_midnight_crossing_under_a_day_still_floors_to_zero",
    ),
    pytest.param(
        lambda: day_count(
            datetime(2000, 1, 1, tzinfo=UTC),
            datetime(2000, 1, 1, tzinfo=UTC) + timedelta(days=198842) - timedelta(microseconds=1),
        ),
        198841,
        id="TestDayCount.test_one_microsecond_short_of_a_day_boundary_at_float_precision_limits",
    ),
    pytest.param(
        lambda: freshness_classification(0),
        "live",
        id="TestFreshnessClassification.test_zero_days_is_live",
    ),
    pytest.param(
        lambda: freshness_classification(6),
        "live",
        id="TestFreshnessClassification.test_six_days_is_live",
    ),
    pytest.param(
        lambda: freshness_classification(7),
        "stale",
        id="TestFreshnessClassification.test_seven_days_is_stale",
    ),
    pytest.param(
        lambda: freshness_classification(89),
        "stale",
        id="TestFreshnessClassification.test_eighty_nine_days_is_stale",
    ),
    pytest.param(
        lambda: freshness_classification(90),
        "dormant",
        id="TestFreshnessClassification.test_ninety_days_is_dormant",
    ),
]


_IS = [
    pytest.param(
        lambda: day_span("2016-01-01", "infinity", "date"),
        None,
        id="TestDaySpan.test_a_bound_naming_no_instant_spans_nothing",
    ),
    pytest.param(
        lambda: parse_instant(True),
        None,
        id="TestParseInstant.test_a_bool_is_not_a_year",
    ),
    pytest.param(
        lambda: parse_instant("16:47:47"),
        None,
        id="TestParseInstant.test_a_time_only_reading_does_not_parse",
    ),
    pytest.param(
        lambda: parse_instant("infinity"),
        None,
        id="TestParseInstant.test_an_infinity_sentinel_does_not_parse",
    ),
    pytest.param(
        lambda: parse_instant("0001-01-01T00:00:00 BC"),
        None,
        id="TestParseInstant.test_a_bc_year_does_not_parse",
    ),
    pytest.param(
        lambda: parse_instant("52030-01-01T00:00:00"),
        None,
        id="TestParseInstant.test_a_year_outside_the_representable_range_does_not_parse",
    ),
    pytest.param(lambda: parse_instant(None), None, id="TestParseInstant.test_none_does_not_parse"),
    pytest.param(
        lambda: instant_nanoseconds("next tuesday"),
        None,
        id="TestNanosecondInstants.test_a_microsecond_spelling_reads_as_before",
    ),
    pytest.param(
        lambda: instant_nanoseconds("2026-02-30"),
        None,
        id="TestAnyYear.test_a_date_no_calendar_holds_names_no_instant",
    ),
    pytest.param(
        lambda: instant_nanoseconds("2024-05-00"),
        None,
        id="TestAnyYear.test_a_date_no_calendar_holds_names_no_instant",
    ),
    pytest.param(
        lambda: instant_nanoseconds("0000-00-00"),
        None,
        id="TestAnyYear.test_a_date_no_calendar_holds_names_no_instant",
    ),
    pytest.param(
        lambda: instant_nanoseconds("2026-01-01T24:00:00"),
        None,
        id="TestAnyYear.test_a_date_no_calendar_holds_names_no_instant",
    ),
]


@pytest.mark.parametrize(("call", "expected"), _EQUALS)
def test_freshness_classification_reads_each_value_as_expected(call: Any, expected: Any) -> None:
    assert call() == expected


@pytest.mark.parametrize(("call", "expected"), _IS)
def test_temporal_age_reads_each_value_as_a_flag(call: Any, expected: Any) -> None:
    assert call() is expected
