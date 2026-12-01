"""`compute_null_rate` (spec/classification.py) - the shared rule every adapter writes
`null_rate` through and the conformance validator recomputes, guarded against a copy.
"""

from __future__ import annotations

from typing import Any

import pytest

from dbprint.spec.classification import compute_null_rate


class TestComputeNullRate:
    def test_a_nonzero_non_null_count_never_rounds_up_to_one(self) -> None:
        assert round(9_999_999 / 10_000_000, 6) == 1.0  # noqa: RUF069 - the expected value is an exact literal
        assert compute_null_rate(9_999_999, 10_000_000) == 0.999999  # noqa: RUF069 - the expected value is an exact literal


_EQUALS = [
    pytest.param(
        lambda: compute_null_rate(1, 3),
        0.333333,
        id="TestComputeNullRate.test_rounds_to_six_places",
    ),
    pytest.param(
        lambda: compute_null_rate(0, 1000),
        0.0,
        id="TestComputeNullRate.test_zero_nulls_is_zero",
    ),
    pytest.param(
        lambda: compute_null_rate(0, 0),
        0.0,
        id="TestComputeNullRate.test_no_rows_scanned_is_zero",
    ),
    pytest.param(
        lambda: compute_null_rate(1000, 1000),
        1.0,
        id="TestComputeNullRate.test_an_all_null_column_still_reports_the_true_sentinel",
    ),
]


@pytest.mark.parametrize(("call", "expected"), _EQUALS)
def test_each_value_reads_as_expected(call: Any, expected: Any) -> None:
    assert call() == expected
