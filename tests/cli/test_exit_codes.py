"""The CLI's exit codes come from one vocabulary; `worst_exit` picks the worst of several."""

from __future__ import annotations

import pytest

from dbprint.engine import (
    EXIT_ASSERTION,
    EXIT_CONNECTION,
    EXIT_DRIFT,
    EXIT_GENERIC,
    EXIT_OK,
    EXIT_PARTIAL,
    EXIT_STALENESS,
    EXIT_TOTAL_FAILURE,
    worst_exit,
)


@pytest.mark.parametrize(
    ("codes", "worst"),
    [
        ((EXIT_STALENESS, EXIT_GENERIC), EXIT_GENERIC),
        ((EXIT_ASSERTION, EXIT_GENERIC), EXIT_GENERIC),
        ((EXIT_ASSERTION, EXIT_CONNECTION), EXIT_CONNECTION),
        ((EXIT_ASSERTION, EXIT_PARTIAL), EXIT_PARTIAL),
        ((EXIT_DRIFT, EXIT_ASSERTION), EXIT_ASSERTION),
        ((EXIT_TOTAL_FAILURE, EXIT_CONNECTION), EXIT_CONNECTION),
        ((EXIT_PARTIAL, EXIT_TOTAL_FAILURE), EXIT_TOTAL_FAILURE),
        ((EXIT_DRIFT, EXIT_STALENESS, EXIT_OK), EXIT_DRIFT),
        ((EXIT_OK, EXIT_OK), EXIT_OK),
        ((), EXIT_OK),
    ],
)
def test_the_worst_code_is_the_first_in_the_order(codes: tuple[int, ...], worst: int) -> None:
    assert worst_exit(*codes) == worst


def test_a_number_outside_the_vocabulary_is_refused() -> None:
    with pytest.raises(ValueError, match="not an exit code"):
        worst_exit(EXIT_DRIFT, 9)
