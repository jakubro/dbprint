"""A rendered temporal literal's year classifies and orders it, sign, era and infinity included."""

from __future__ import annotations

import math
from typing import Any

import pytest

from dbprint.spec.temporal_range import is_representable, leading_year


@pytest.mark.parametrize(
    ("rendered", "year"),
    [
        ("2024-03-01", 2024),
        ("294276-01-01", 294276),
        ("-0005-01-01", -5),
        ("0001-01-01 BC", 0),
        ("infinity", math.inf),
        ("-infinity", -math.inf),
    ],
)
def test_the_leading_year_orders_every_rendering(rendered: str, year: float) -> None:
    found = leading_year(rendered)

    assert found is not None
    assert found.year == year


def test_a_bc_marker_is_read_past_trailing_space() -> None:
    assert is_representable("0044-03-15 BC ") is False
    year = leading_year("0044-03-15 BC ")

    assert year is not None and year.year == -43


_IS = [
    pytest.param(
        lambda: leading_year("next tuesday"),
        None,
        id="test_text_naming_no_year_has_none",
    ),
    pytest.param(lambda: leading_year(2024), None, id="test_text_naming_no_year_has_none"),
    pytest.param(
        lambda: is_representable("2024-03-01"),
        True,
        id="test_the_representable_range_is_years_one_to_9999",
    ),
    pytest.param(
        lambda: is_representable("0001-01-01T00:00:00"),
        True,
        id="test_the_representable_range_is_years_one_to_9999",
    ),
    pytest.param(
        lambda: is_representable("10000-01-01"),
        False,
        id="test_the_representable_range_is_years_one_to_9999",
    ),
    pytest.param(
        lambda: is_representable("-0005-01-01"),
        False,
        id="test_the_representable_range_is_years_one_to_9999",
    ),
    pytest.param(
        lambda: is_representable("0044-03-15 BC"),
        False,
        id="test_the_representable_range_is_years_one_to_9999",
    ),
    pytest.param(
        lambda: is_representable("infinity"),
        False,
        id="test_the_representable_range_is_years_one_to_9999",
    ),
    pytest.param(
        lambda: is_representable("9999-12-31"),
        True,
        id="test_the_last_representable_year_is_9999",
    ),
    pytest.param(
        lambda: is_representable("0001-01-01"),
        True,
        id="test_the_last_representable_year_is_9999",
    ),
]


@pytest.mark.parametrize(("call", "expected"), _IS)
def test_each_value_reads_as_a_flag(call: Any, expected: Any) -> None:
    assert call() is expected
