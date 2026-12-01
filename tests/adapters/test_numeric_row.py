"""`numeric_row` re-issues a failed numeric statement; `numeric_block_from_row` rounds a bound outward."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from dbprint.adapters import StatisticsConfig
from dbprint.adapters.base import numeric_block_from_row, numeric_row
from dbprint.adapters.errors import QueryFailed
from dbprint.spec.rounding import UnrepresentableValue


class _Reads:
    def __init__(self, failure: Exception | None) -> None:
        self._failure = failure
        self.calls: list[bool] = []

    def __call__(self, aggregates: bool) -> tuple[int, int, int | None, int | None]:
        self.calls.append(aggregates)

        if aggregates and self._failure is not None:
            raise self._failure

        return (1, 2, 3, 4) if aggregates else (1, 2, None, None)


def test_a_statement_that_succeeds_is_read_once() -> None:
    reads = _Reads(None)

    assert numeric_row(reads) == ((1, 2, 3, 4), None)
    assert reads.calls == [True]


def test_a_failure_is_re_issued_without_the_totals_and_returned() -> None:
    failure = RuntimeError("Out of Range Error: Overflow in HUGEINT addition")
    reads = _Reads(failure)

    assert numeric_row(reads) == ((1, 2, None, None), failure)
    assert reads.calls == [True, False]


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(
            QueryFailed(RuntimeError("canceling statement"), "SELECT 1", timed_out=True),
            id="timed-out",
        ),
        pytest.param(UnrepresentableValue("12345-01-01"), id="unrepresentable"),
    ],
)
def test_a_timeout_or_an_unrepresentable_value_is_not_re_issued(failure: Exception) -> None:
    reads = _Reads(failure)

    with pytest.raises(type(failure)):
        numeric_row(reads)

    assert reads.calls == [True]


@pytest.mark.parametrize(
    ("low", "high", "expected"),
    [
        pytest.param(
            Decimal("1.12345678"),
            Decimal("100.98765432"),
            (Decimal("1.123456"), Decimal("100.987655")),
            id="decimal",
        ),
        pytest.param(1.12345678, 100.98765432, (1.123456, 100.987655), id="float"),
        pytest.param(7.1234567e-07, 9.7964567e-07, (7.12345e-07, 0.000001), id="floor-zone"),
        pytest.param(-9.7964567e-07, -7.1234567e-07, (-0.000001, -7.12345e-07), id="negative"),
        pytest.param(1.23456789e-07, 4.79856789e-07, (1.23456e-07, 4.79857e-07), id="tiny"),
        pytest.param(Decimal("0.25"), Decimal(25), (Decimal("0.25"), 25), id="exact-decimal"),
        pytest.param(1, 100, (1, 100), id="integer"),
        pytest.param(2.0**60, 2.0**61, (2.0**60, 2.0**61), id="past-2-53"),
    ],
)
def test_a_numeric_bound_is_rounded_outward(low: Any, high: Any, expected: tuple[Any, Any]) -> None:
    block = numeric_block_from_row((low, high, 1, 1), [], StatisticsConfig(), None)
    rng = block[0]

    assert rng is not None
    assert (rng.min, rng.max) == expected
