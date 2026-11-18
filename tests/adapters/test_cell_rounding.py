"""The rounding floor (SPEC 2.2.6), the exact-integer path and the cell rule (SPEC 2.2.7).

One shared rule, tested once; `test_exact_numerics.py` pins every adapter's substrate to it.
"""

from __future__ import annotations

import math
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from dbprint.engine.yaml_dumper import dump_yaml
from dbprint.spec import rounding
from dbprint.spec.rounding import measured_value, round_statistic


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param(2.7182818284e-07, pytest.approx(2.71828e-07), id="below-half-a-millionth"),
        pytest.param(1.23456789e-09, pytest.approx(1.23457e-09), id="six-significant-figures"),
        pytest.param(-4.0e-07, pytest.approx(-4.0e-07), id="sign-kept"),
        pytest.param(0.0, 0.0, id="a-real-zero"),
        pytest.param(1 / 3, 0.333333, id="six-decimals-above-the-floor"),
        pytest.param(
            Decimal("12345678901234.5678915"),
            Decimal("12345678901234.567892"),
            id="decimal-arithmetic",
        ),
        pytest.param(Decimal("4E-7"), Decimal("4E-7"), id="the-floor-on-a-decimal"),
    ],
)
def test_a_statistic_rounds_to_six_decimals_floored_at_six_significant_figures(
    value: float | Decimal,
    expected: object,
) -> None:
    assert round_statistic(value) == expected


@given(st.floats(allow_nan=False, allow_infinity=False))
def test_rounding_never_turns_a_nonzero_measurement_into_zero(value: float) -> None:
    """SPEC 2.2.6: a column of measurements below half of one decimal must not publish as zeros."""

    rounded = round_statistic(value)

    assert (rounded == 0) == (value == 0)
    assert math.copysign(1, rounded) == math.copysign(1, value) or value == 0


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param(31.41592653, 31.41592653, id="past-the-sixth-decimal"),
        pytest.param(Decimal("1.2500"), Decimal("1.25"), id="a-non-integral-decimal-stays-exact"),
        pytest.param(Decimal("-20.0"), -20, id="an-integral-decimal-becomes-an-integer"),
        pytest.param(
            Decimal("12345678901234567890.123456789012345678"),
            Decimal("12345678901234567890.123456789012345678"),
            id="a-38-digit-fraction",
        ),
        pytest.param(2**53 + 1, 2**53 + 1, id="an-integer-past-float64"),
        pytest.param("alpha", "alpha", id="not-a-number"),
        pytest.param(True, True, id="a-bool"),
    ],
)
def test_a_listed_value_is_published_as_measured_and_nothing_rounds_it(
    value: object,
    expected: object,
) -> None:
    """SPEC 2.2.7: a cell value is not a computed statistic."""

    published = measured_value(value)

    assert (type(published), published) == (type(expected), expected)
    assert measured_value(31.4159265) != measured_value(31.4159266)


def test_a_small_decimal_is_spelled_without_an_exponent() -> None:
    assert rounding.number_text(Decimal("1E-7")) == "0.0000001"


def test_an_integral_total_publishes_exact_only_where_asked() -> None:
    """SPEC 2.2.6: float64 loses precision above 2**53, so a count-like total stays an int."""

    big = Decimal(2**53 + 1)
    exact = round_statistic(big, exact_int=True)
    rate_valued = round_statistic(Decimal(7))

    assert (type(exact), exact) == (int, 2**53 + 1)
    assert round_statistic(Decimal("1.5"), exact_int=True) == 1.5  # noqa: RUF069 - the expected value is an exact literal
    assert isinstance(rate_valued, Decimal)
    assert dump_yaml({"mean": rate_valued}).strip() == "mean: 7.0"


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity"])
def test_a_non_finite_decimal_returns_a_value_rather_than_failing_its_table(literal: str) -> None:
    """Postgres and Redshift `numeric` hold `NaN` and the infinities, and `SUM` returns one."""

    out = round_statistic(Decimal(literal), exact_int=True)

    assert isinstance(out, float)
    assert math.isnan(out) or math.isinf(out)
