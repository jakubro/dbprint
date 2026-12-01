"""Epoch-unit detection: the bounds rule, the per-value rule, and their shared windows."""

from __future__ import annotations

import importlib.resources
import json
from decimal import Decimal
from typing import Any, get_args

import pytest

from dbprint.spec.epoch import EpochUnit, bounds_epoch_unit, sample_epoch_unit


# isdigit()-true, isdecimal()-false: a superscript, a subscript, and a circled digit.
_HOSTILE_DIGITS = ("\u00b9", "\u2081", "\u2460")


class TestEnumAgreement:
    """The Python `Literal` and the JSON Schema enum are hand-maintained twins."""

    def test_the_literal_and_the_schema_enum_carry_the_same_values(self) -> None:
        text = importlib.resources.files("dbprint.spec.v1").joinpath("statistics.schema.json")
        schema = json.loads(text.read_text())
        schema_values = set(schema["$defs"]["EpochUnit"]["enum"])

        assert set(get_args(EpochUnit)) == schema_values


class TestPerValueRule:
    """The three SPEC 4.1.5 sampled classifications: reuses `looks_like`'s own threshold."""

    def test_native_int_values_are_detected(self) -> None:
        """A native `BIGINT` epoch column's categorical sample, unstringified."""

        values: list[object] = [1704067200 + i for i in range(30)]

        assert sample_epoch_unit(values) == "seconds"


class TestNonFiniteValues:
    """A NaN or an infinity is no instant: it scores nothing and costs the column nothing."""

    def test_one_infinity_in_a_sample_keeps_its_unit(self) -> None:
        values: list[object] = [float("inf"), *(1704067200 + i for i in range(29))]

        assert sample_epoch_unit(values) == "seconds"


class TestHostileCharacters:
    """isdigit()-true, isdecimal()-false codepoints must not reach `int()` and raise."""

    @pytest.mark.parametrize("digit", _HOSTILE_DIGITS)
    def test_a_hostile_digit_in_the_sample_does_not_raise(self, digit: str) -> None:
        values = [f"19{digit}1949"] * 30

        assert sample_epoch_unit(values) is None

    @pytest.mark.parametrize("digit", _HOSTILE_DIGITS)
    def test_a_hostile_digit_in_a_bound_does_not_raise(self, digit: str) -> None:
        assert bounds_epoch_unit(f"19{digit}1949", 1786492800) is None


class TestTheTwoRulesAreDisjointByConstruction:
    """SPEC 4.5: a column reached by both rules cannot disagree with itself.

    `numeric` carries no sample and the other four no `range` (SPEC 2.2.3), so no column
    gets both verdicts.
    """

    def test_bounds_and_sample_verdicts_agree_on_the_same_instants(self) -> None:
        lo, hi = 1704067200, 1786492800
        values = [str(lo), str(hi)] * 15

        assert bounds_epoch_unit(lo, hi) == sample_epoch_unit(values) == "seconds"


_EQUALS = [
    pytest.param(
        lambda: sample_epoch_unit([str(1704067200 + i) for i in range(30)]),
        "seconds",
        id="TestPerValueRule.test_a_seconds_text_column_is_detected",
    ),
    pytest.param(
        lambda: sample_epoch_unit([str(1704067200000 + i) for i in range(30)]),
        "milliseconds",
        id="TestPerValueRule.test_a_milliseconds_text_column_is_detected",
    ),
    pytest.param(
        lambda: sample_epoch_unit([str(1704067200 + i) for i in range(29)] + ["unknown"]),
        "seconds",
        id="TestPerValueRule.test_noise_within_tolerance_still_detects",
    ),
    pytest.param(
        lambda: sample_epoch_unit([1500000000] * 19 + ["x"]),
        "seconds",
        id="test_nineteen_of_twenty_is_enough",
    ),
    pytest.param(
        lambda: sample_epoch_unit([1500000000000] * 19 + ["x"]),
        "milliseconds",
        id="test_nineteen_of_twenty_is_enough",
    ),
    pytest.param(
        lambda: sample_epoch_unit([1000000000, 2000000000]),
        "seconds",
        id="test_the_window_endpoints_are_inside",
    ),
    pytest.param(
        lambda: bounds_epoch_unit(1704067200, 1786492800),
        "seconds",
        id="TestBoundsRule.test_a_seconds_window_column_is_detected",
    ),
    pytest.param(
        lambda: bounds_epoch_unit(1704067200000, 1786492800000),
        "milliseconds",
        id="TestBoundsRule.test_a_milliseconds_window_column_is_detected",
    ),
    pytest.param(
        lambda: bounds_epoch_unit(1000000042, 1000998765),
        "seconds",
        id="TestBoundsRule.test_an_id_sequence_seeded_at_the_floor_is_a_named_positive",
    ),
    pytest.param(
        lambda: bounds_epoch_unit(1704067200.0, 1786492800.0),
        "seconds",
        id="TestBoundsRule.test_a_whole_float_bound_is_detected",
    ),
    pytest.param(
        lambda: bounds_epoch_unit(Decimal(1704067200), Decimal(1786492800)),
        "seconds",
        id="TestBoundsRule.test_a_whole_float_bound_is_detected",
    ),
    pytest.param(
        lambda: bounds_epoch_unit(1_000_000_000, 2_000_000_000),
        "seconds",
        id="TestBoundsRule.test_both_windows_boundaries_are_inclusive",
    ),
    pytest.param(
        lambda: bounds_epoch_unit(1_000_000_000_000, 2_000_000_000_000),
        "milliseconds",
        id="TestBoundsRule.test_both_windows_boundaries_are_inclusive",
    ),
]
_IS = [
    pytest.param(
        lambda: sample_epoch_unit([str(1704067200 + i) for i in range(27)] + ["unknown"] * 3),
        None,
        id="TestPerValueRule.test_a_mixed_column_below_threshold_is_not_detected",
    ),
    pytest.param(
        lambda: sample_epoch_unit([]),
        None,
        id="TestPerValueRule.test_an_empty_sample_is_not_detected",
    ),
    pytest.param(
        lambda: sample_epoch_unit(["not-a-number"] * 30),
        None,
        id="TestPerValueRule.test_non_integral_values_are_not_detected",
    ),
    pytest.param(
        lambda: sample_epoch_unit([str(i) for i in range(30)]),
        None,
        id="TestPerValueRule.test_an_ordinary_digit_string_column_is_not_detected",
    ),
    pytest.param(
        lambda: sample_epoch_unit([float("nan"), float("inf")]),
        None,
        id="TestNonFiniteValues.test_a_sample_of_non_finite_values_names_no_unit",
    ),
    pytest.param(
        lambda: sample_epoch_unit([1500000000] * 18 + ["x", "y"]),
        None,
        id="test_nineteen_of_twenty_is_enough",
    ),
    pytest.param(
        lambda: sample_epoch_unit(["1500000000-"]),
        None,
        id="test_a_trailing_minus_is_not_a_signed_integer",
    ),
    pytest.param(
        lambda: bounds_epoch_unit(1073741824, 2147000000),
        None,
        id="TestBoundsRule.test_a_32_bit_id_past_the_ceiling_is_not_detected",
    ),
    pytest.param(
        lambda: bounds_epoch_unit(0, 1800000000),
        None,
        id="TestBoundsRule.test_byte_sizes_are_not_detected",
    ),
    pytest.param(
        lambda: bounds_epoch_unit(2015550100, 9995550199),
        None,
        id="TestBoundsRule.test_a_nanp_phone_number_is_not_detected",
    ),
    pytest.param(
        lambda: bounds_epoch_unit(0, 5000),
        None,
        id="TestBoundsRule.test_ordinary_counts_are_not_detected",
    ),
    pytest.param(
        lambda: bounds_epoch_unit(1704067200000000, 1786492800000000),
        None,
        id="TestBoundsRule.test_epoch_microseconds_are_a_stated_gap",
    ),
    pytest.param(
        lambda: bounds_epoch_unit(1704067200.5, 1786492800),
        None,
        id="TestBoundsRule.test_a_non_integral_bound_is_not_detected",
    ),
    pytest.param(
        lambda: bounds_epoch_unit(True, True),
        None,
        id="TestBoundsRule.test_a_boolean_bound_is_not_detected",
    ),
    pytest.param(
        lambda: bounds_epoch_unit("not a number", 1786492800),
        None,
        id="TestBoundsRule.test_a_non_numeric_bound_is_not_detected",
    ),
    pytest.param(
        lambda: bounds_epoch_unit(1_000_000_000, 2_000_000_001),
        None,
        id="TestBoundsRule.test_just_outside_the_seconds_ceiling_is_not_detected",
    ),
    pytest.param(
        lambda: bounds_epoch_unit(999_999_999, 2_000_000_000),
        None,
        id="TestBoundsRule.test_just_outside_the_seconds_floor_is_not_detected",
    ),
]


@pytest.mark.parametrize(("call", "expected"), _EQUALS)
def test_bounds_epoch_unit_reads_each_value_as_expected(call: Any, expected: Any) -> None:
    assert call() == expected


@pytest.mark.parametrize(("call", "expected"), _IS)
def test_bounds_epoch_unit_reads_each_value_as_a_flag(call: Any, expected: Any) -> None:
    assert call() is expected
