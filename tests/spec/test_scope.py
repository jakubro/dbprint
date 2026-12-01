"""A file read over part of its table is scoped whichever signal says so, and qualifies its claims."""

from __future__ import annotations

from typing import Any

import pytest

from dbprint.spec.scope import (
    SCANNED_DOMAIN_STATEMENT,
    WHOLE_DOMAIN_STATEMENT,
    coverage_statement,
    list_is_complete,
    list_is_table_domain,
    qualify,
    reply_scope,
    rows_scanned,
    scanned_nothing,
    scope_line,
    scope_of,
)


_LIST = {"classification": "categorical", "values": [{"value": "a", "count": 3}]}


def test_a_scope_block_makes_the_file_scoped() -> None:
    scope = scope_of({"row_count": 1000, "scope": {"rows_scanned": 250, "sample": 0.25}})

    assert scope is not None
    assert (scope.rows_scanned, scope.share, scope.sample) == (250, 0.25, 0.25)


def test_a_malformed_block_is_still_scoped() -> None:
    scope = scope_of({"scope": "rows 1-10", "columns": {}})

    assert scope is not None
    assert scope.block == {}


def test_a_column_echo_without_a_block_is_still_scoped() -> None:
    scope = scope_of({"columns": {"plot": {"rows_scanned": 40}}})

    assert scope is not None
    assert scope.rows_scanned == 40


@pytest.mark.parametrize(
    ("statistics", "expected"),
    [
        ({"scope": {"rows_scanned": 0}}, True),
        ({"scope": {"rows_scanned": 3}}, False),
        ({"scope": {"rows_scanned": True}}, False),
        ({"scope": {"rows_scanned": "0"}}, False),
        ({"scope": "none"}, False),
        ({"columns": {"plot": {"rows_scanned": 0}}}, False),
        ({"row_count": 0, "columns": {}}, False),
        (None, False),
    ],
)
def test_only_a_scope_block_reading_zero_rows_scanned_nothing(
    statistics: dict | None,
    expected: bool,
) -> None:
    assert scanned_nothing(statistics) is expected


def test_a_complete_list_is_the_table_domain_only_unscoped() -> None:
    column = {**_LIST, "values_coverage": 1.0}
    scope = scope_of({"scope": {"rows_scanned": 9}})

    assert list_is_complete(column)
    assert list_is_table_domain(column, None)
    assert not list_is_table_domain(column, scope)


def test_a_numeric_list_listing_an_exact_cardinality_is_complete() -> None:
    column = {
        "classification": "numeric",
        "cardinality": 3,
        "cardinality_method": "exact",
        "frequencies": {"listed": 3},
    }

    assert list_is_complete(column)
    assert not list_is_complete({**column, "cardinality_method": "approximate"})


def test_the_coverage_statement_follows_the_scope() -> None:
    scope = scope_of({"scope": {"rows_scanned": 9}})

    assert coverage_statement(1.0, None) == WHOLE_DOMAIN_STATEMENT
    assert coverage_statement(1.0, scope) == SCANNED_DOMAIN_STATEMENT


def test_the_scope_line_names_the_narrowing() -> None:
    filtered = scope_of({"row_count": 1000, "scope": {"rows_scanned": 900, "filter": "id <= 900"}})
    echo_only = scope_of({"columns": {"plot": {"rows_scanned": 40}}})

    assert filtered is not None
    assert echo_only is not None
    assert scope_line(filtered) == "Scanned: 900 of 1000 rows (90%); filtered by `id <= 900`"
    assert scope_line(echo_only) == "Scanned: 40 rows"


def test_a_malformed_scope_field_reads_as_absent() -> None:
    scope = scope_of(
        {"row_count": "10", "scope": {"rows_scanned": 4, "sample": True, "filter": 5}},
    )

    assert scope is not None
    assert (scope.rows_scanned, scope.row_count, scope.sample, scope.filter, scope.share) == (
        4,
        None,
        None,
        None,
        None,
    )


def test_a_numeric_sample_and_a_string_filter_are_kept() -> None:
    scope = scope_of(
        {"row_count": 8, "scope": {"rows_scanned": 4, "sample": 0.5, "filter": "a > 1"}},
    )

    assert scope is not None
    assert (scope.sample, scope.filter, scope.share) == (0.5, "a > 1", 0.5)


@pytest.mark.parametrize(
    ("statistics", "expected"),
    [
        ({"scope": {"sample": 0.5}}, "Scanned: part of the table; sampled"),
        ({"row_count": 0, "scope": {"rows_scanned": 4}}, "Scanned: 4 rows"),
        (
            {"row_count": 8, "scope": {"rows_scanned": 4, "filter": "a > 1"}},
            "Scanned: 4 of 8 rows (50%); filtered by `a > 1`",
        ),
        (
            {"row_count": 8, "scope": {"rows_scanned": 4, "filter": "  "}},
            "Scanned: 4 of 8 rows (50%)",
        ),
    ],
)
def test_the_scanned_line(statistics: dict[str, object], expected: str) -> None:
    scope = scope_of(statistics)

    assert scope is not None
    assert scope_line(scope) == expected


_EQUALS = [
    pytest.param(
        lambda: qualify("2 distinct", None),
        "2 distinct",
        id="test_qualify_is_a_no_op_unscoped",
    ),
    pytest.param(
        lambda: qualify("2 distinct", scope_of({"scope": {"rows_scanned": 9}})),
        "2 distinct over the rows scanned",
        id="test_qualify_is_a_no_op_unscoped",
    ),
    pytest.param(
        lambda: reply_scope(
            scope_of({"row_count": 12, "scope": {"rows_scanned": 0, "filter": "false"}}),
        ),
        {"scope": {"rows_scanned": 0, "filter": "false"}, "row_count": 12},
        id="test_a_reply_carries_the_block_verbatim_and_the_row_count",
    ),
    pytest.param(
        lambda: reply_scope(None),
        {},
        id="test_a_reply_carries_the_block_verbatim_and_the_row_count",
    ),
    pytest.param(
        lambda: rows_scanned({"classification": "text"}, scope_of({"scope": {"rows_scanned": 9}})),
        9,
        id="test_a_column_missing_its_echo_takes_the_files_population",
    ),
    pytest.param(
        lambda: rows_scanned(
            {"rows_scanned": 7},
            scope_of({"row_count": 20, "scope": {"rows_scanned": 10}}),
        ),
        7,
        id="test_a_columns_own_echo_wins_over_the_files",
    ),
    pytest.param(
        lambda: rows_scanned({}, scope_of({"row_count": 20, "scope": {"rows_scanned": 10}})),
        10,
        id="test_a_columns_own_echo_wins_over_the_files",
    ),
    pytest.param(
        lambda: rows_scanned(
            {"rows_scanned": "7"},
            scope_of({"row_count": 20, "scope": {"rows_scanned": 10}}),
        ),
        10,
        id="test_a_columns_own_echo_wins_over_the_files",
    ),
]
_IS = [
    pytest.param(
        lambda: scope_of({"row_count": 5, "columns": {"plot": {"cardinality": 5}}}),
        None,
        id="test_neither_signal_is_unscoped",
    ),
    pytest.param(lambda: scope_of(None), None, id="test_neither_signal_is_unscoped"),
    pytest.param(
        lambda: rows_scanned({"rows_scanned": 9}, None),
        None,
        id="test_a_column_missing_its_echo_takes_the_files_population",
    ),
]


@pytest.mark.parametrize(("call", "expected"), _EQUALS)
def test_each_value_reads_as_expected(call: Any, expected: Any) -> None:
    assert call() == expected


@pytest.mark.parametrize(("call", "expected"), _IS)
def test_each_value_reads_as_a_flag(call: Any, expected: Any) -> None:
    assert call() is expected
