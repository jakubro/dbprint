"""SPEC 2.2.6 rounding, over generated measurements: stable once applied, and never zero from nonzero."""

from __future__ import annotations

import datetime
import math
import uuid
from decimal import Decimal
from fractions import Fraction
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from dbprint.spec.rounding import (
    RATIO_CEILING,
    RATIO_FLOOR,
    UnrepresentableValue,
    bounded_ratio,
    is_rounded,
    measured_text,
    measured_value,
    number_text,
    round_bound,
    round_statistic,
)


class TestRoundStatisticProperties:
    @given(st.floats(allow_nan=False, allow_infinity=False))
    def test_a_rounded_float_is_already_rounded(self, value: float) -> None:
        assert is_rounded(round_statistic(value))

    @given(st.decimals(allow_nan=False, allow_infinity=False))
    def test_rounding_a_rounded_decimal_changes_nothing(self, value: Decimal) -> None:
        once = round_statistic(value)

        assert round_statistic(once) == once

    @given(st.floats(allow_nan=False, allow_infinity=False).filter(bool))
    def test_a_nonzero_float_never_rounds_to_zero(self, value: float) -> None:
        assert round_statistic(value) != 0

    @given(st.decimals(allow_nan=False, allow_infinity=False).filter(bool))
    def test_a_nonzero_decimal_never_rounds_to_zero(self, value: Decimal) -> None:
        assert round_statistic(value) != 0


_FINITE_DECIMALS = st.decimals(allow_nan=False, allow_infinity=False)
_FINITE_FLOATS = st.floats(allow_nan=False, allow_infinity=False)


class TestRoundBoundProperties:
    @given(_FINITE_FLOATS | _FINITE_DECIMALS)
    def test_a_bound_never_lies_inside_its_value(self, value: float | Decimal) -> None:
        assert round_bound(value, "min") <= value <= round_bound(value, "max")

    @given((_FINITE_FLOATS | _FINITE_DECIMALS).filter(bool))
    def test_a_nonzero_bound_keeps_its_sign_and_is_never_zero(self, value: float | Decimal) -> None:
        for edge in ("min", "max"):
            bound = round_bound(value, edge)

            assert bound != 0
            assert (bound > 0) == (value > 0)

    @given(_FINITE_FLOATS | _FINITE_DECIMALS)
    def test_rounding_a_bound_again_changes_nothing(self, value: float | Decimal) -> None:
        for edge in ("min", "max"):
            once = round_bound(value, edge)

            assert round_bound(once, edge) == once

    @given(_FINITE_FLOATS | _FINITE_DECIMALS)
    def test_a_nearest_rounded_statistic_is_already_a_bound(self, value: float | Decimal) -> None:
        nearest = round_statistic(value)

        assert round_bound(nearest, "min") == nearest
        assert round_bound(nearest, "max") == nearest

    @given(
        st.floats(min_value=-1e9, max_value=1e9, allow_nan=False),
        st.floats(min_value=0, max_value=1e9, allow_nan=False),
        st.floats(min_value=0, max_value=1, allow_nan=False),
    )
    def test_a_rounded_statistic_between_two_values_stays_within_their_bounds(
        self,
        low: float,
        spread: float,
        position: float,
    ) -> None:
        high = low + spread
        inside = min(max(low + spread * position, low), high)

        assert round_bound(low, "min") <= round_statistic(inside) <= round_bound(high, "max")


@pytest.mark.parametrize(
    ("value", "floor", "ceiling"),
    [
        (1.12345678, 1.123456, 1.123457),
        (Decimal("1.12345678"), Decimal("1.123456"), Decimal("1.123457")),
        (Decimal("1.00000001"), Decimal("1.000000"), Decimal("1.000001")),
        (7.1234567e-07, 7.12345e-07, 0.000001),
        (-7.1234567e-07, -0.000001, -7.12345e-07),
        (1.23456789e-07, 1.23456e-07, 1.23457e-07),
        (Decimal("-20.0"), -20, -20),
        (None, None, None),
        (7, 7, 7),
        (3.0, 3.0, 3.0),
        (2.0**60, 2.0**60, 2.0**60),
        (1e300, 1e300, 1e300),
    ],
)
def test_round_bound_rounds_outward_at_the_statistic_precision(
    value: object,
    floor: object,
    ceiling: object,
) -> None:
    for edge, expected in (("min", floor), ("max", ceiling)):
        got = round_bound(value, edge)

        assert (type(got), got) == (type(expected), expected)


@pytest.mark.parametrize(
    ("value", "exact_int", "expected"),
    [
        (None, False, None),
        (7, False, 7),
        (1.23456789, False, 1.234568),
        (-1.2345678e-07, False, -1.23457e-07),
        ("n/a", False, "n/a"),
        (Decimal("1.2345678"), False, Decimal("1.234568")),
        (Decimal("0.0000005"), False, Decimal("5.00000E-7")),
        (Decimal("1.2345678E-7"), False, Decimal("1.23457E-7")),
        (
            Decimal("123456789012345678901234567890.1234567"),
            False,
            Decimal("123456789012345678901234567890.123457"),
        ),
    ],
)
def test_round_statistic_rounds_to_six_places_and_floors_at_six_figures(
    value: object,
    exact_int: bool,
    expected: object,
) -> None:
    got = round_statistic(value, exact_int=exact_int)

    assert (type(got), got) == (type(expected), expected)
    assert str(got) == str(expected)


def test_an_integral_decimal_is_an_int_only_for_a_count() -> None:
    assert type(round_statistic(Decimal(5), exact_int=True)) is int
    assert type(round_statistic(Decimal(5))) is Decimal
    assert type(round_statistic(Decimal("2.5"), exact_int=True)) is Decimal


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        (True, True),
        (3, 3),
        (1.5, 1.5),
        ("x", "x"),
        (Decimal("12.3400"), Decimal("12.34")),
        (Decimal("0.50"), Decimal("0.5")),
        (Decimal("5.00"), 5),
        (datetime.date(2024, 1, 2), "2024-01-02"),
        (datetime.datetime(2024, 1, 2, 3, 4, 5, tzinfo=datetime.UTC), "2024-01-02T03:04:05Z"),
        (uuid.UUID(int=1), "00000000-0000-0000-0000-000000000001"),
    ],
)
def test_measured_value_publishes_each_cell_exactly(value: object, expected: object) -> None:
    got = measured_value(value, "values")

    assert (type(got), str(got)) == (type(expected), str(expected))


def test_a_non_finite_decimal_is_published_as_a_float() -> None:
    nan = measured_value(Decimal("NaN"))

    assert isinstance(nan, float) and math.isnan(nan)
    assert measured_value(Decimal("-Infinity")) == -math.inf


class _Int(int):
    pass


@pytest.mark.parametrize(
    ("value", "type_name"),
    [
        (b"x", "bytes"),
        (Fraction(1, 3), "fractions.Fraction"),
        (_Int(3), "tests.spec.test_rounding._Int"),
    ],
)
def test_measured_value_refuses_a_type_it_cannot_spell(value: object, type_name: str) -> None:
    with pytest.raises(UnrepresentableValue) as refused:
        measured_value(value, "range.min")

    assert refused.value.field == "range.min"
    assert str(refused.value).startswith(f"range.min is {type_name}, ")


def test_measured_text_spells_a_temporal_and_refuses_a_number() -> None:
    assert measured_text(datetime.date(2024, 5, 6), "timeline.bucket") == "2024-05-06"

    with pytest.raises(UnrepresentableValue, match=r"^timeline\.bucket is int, "):
        measured_text(4, "timeline.bucket")

    with pytest.raises(UnrepresentableValue, match=r"^timeline\.bucket is bytes, "):
        measured_text(b"4", "timeline.bucket")


def test_an_unrepresentable_value_names_where_it_was_found() -> None:
    suffix = "which has no artifact spelling (producer defect; please report)"

    assert str(UnrepresentableValue(b"x", table="a.t", column="c", field="values")) == (
        f"table 'a.t', column 'c': values is bytes, {suffix}"
    )
    assert str(UnrepresentableValue(b"x", column="c")) == f"column 'c': a value is bytes, {suffix}"
    assert str(UnrepresentableValue(Fraction(1, 2))) == f"a value is fractions.Fraction, {suffix}"


@pytest.mark.parametrize(
    ("numerator", "denominator", "expected"),
    [
        pytest.param(1, 3_000_000, RATIO_FLOOR, id="a_nonzero_numerator_never_reads_zero"),
        pytest.param(2_999_999, 3_000_000, RATIO_CEILING, id="one_short_never_reads_one"),
        pytest.param(
            1_999_999,
            2_000_000,
            RATIO_CEILING,
            id="the_smallest_denominator_that_rounds_onto_one",
        ),
        pytest.param(0, 3_000_000, 0.0, id="zero_stays_zero"),
        pytest.param(3_000_000, 3_000_000, 1.0, id="a_whole_stays_one"),
        pytest.param(1, 3, 0.333333, id="an_ordinary_share_rounds_to_six_places"),
        pytest.param(5, 4, 1.25, id="a_numerator_above_its_denominator_passes_unclamped"),
        pytest.param(2.5, 5, 0.5, id="a_float_numerator"),
    ],
)
def test_bounded_ratio_keeps_a_bound_for_the_counts_that_sit_on_it(
    numerator: float,
    denominator: float,
    expected: float,
) -> None:
    assert bounded_ratio(numerator, denominator) == expected


_EQUALS = [
    pytest.param(
        lambda: number_text(Decimal("2.50")),
        "2.5",
        id="test_number_text_is_positional_with_a_decimal_point",
    ),
    pytest.param(
        lambda: number_text(Decimal(10)),
        "10.0",
        id="test_number_text_is_positional_with_a_decimal_point",
    ),
    pytest.param(
        lambda: number_text(1e22),
        "10000000000000000000000.0",
        id="test_number_text_is_positional_with_a_decimal_point",
    ),
]


@pytest.mark.parametrize(("call", "expected"), _EQUALS)
def test_each_value_reads_as_expected(call: Any, expected: Any) -> None:
    assert call() == expected
