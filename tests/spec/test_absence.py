"""The resolver reads each absence as SPEC 7.2/7.3 defines it: five states, never found/not-found."""

from __future__ import annotations

from typing import Any

import pytest

from dbprint.spec.absence import (
    Absence,
    column_value,
    disabled_of,
    emits,
    read_column_field,
    read_table_block,
    sample_verdicts,
    verdict_withheld,
)


def _column(**fields: object) -> dict[str, object]:
    return {"sql_type": "VARCHAR", "classification": "categorical", **fields}


def test_a_statement_by_absence_carries_its_implied_value() -> None:
    assert column_value(_column(), "unmeasured") == []
    assert read_column_field(_column(), "inferred.sensitivity").state is Absence.OMITTED


def test_an_unknown_path_raises_rather_than_reading_as_absent() -> None:
    with pytest.raises(KeyError):
        read_column_field(_column(), "cardinalty")


def test_numeric_string_is_withheld_only_on_a_numeric_type() -> None:
    assert verdict_withheld({"sql_type": "INTEGER"}, "looks_like", "numeric_string")
    assert not verdict_withheld({"sql_type": "VARCHAR"}, "looks_like", "numeric_string")
    assert not verdict_withheld({"sql_type": "INTEGER"}, "looks_like", "email")


_COLUMN_READINGS = [
    (_column(cardinality=5), "cardinality", ("present", 5, "§2.2.3")),
    (
        _column(unmeasured=["values"]),
        "values",
        ("unmeasured", None, "§2.2.4"),
    ),
    (
        _column(classification="boolean"),
        "percentiles",
        ("not_applicable", None, "§2.2.3"),
    ),
    (
        _column(classification="temporal"),
        "inferred.epoch_unit",
        ("not_applicable", None, "§2.2.3"),
    ),
    (
        _column(redacted="hash"),
        "sketch",
        ("withheld", None, "§2.2.9"),
    ),
    (
        _column(classification="numeric", redacted="drop"),
        "percentiles",
        ("withheld", None, "§2.2.9"),
    ),
    (
        _column(cardinality_ratio=0.2),
        "inferred.candidate_key",
        ("omitted", False, "§4.2"),
    ),
    (
        _column(),
        "inferred.candidate_key",
        ("not_applicable", None, "§4.2"),
    ),
    (
        _column(cardinality=1),
        "inferred.looks_like",
        ("omitted", None, "§4.1.2"),
    ),
    (
        _column(cardinality=0),
        "inferred.looks_like",
        ("not_applicable", None, "§4.1.5"),
    ),
    (
        _column(),
        "inferred.sensitivity",
        ("omitted", None, "§4.4.2"),
    ),
    (
        _column(),
        "unmeasured",
        ("omitted", [], "§2.2.4"),
    ),
    (
        _column(),
        "cardinality_method",
        ("not_applicable", None, "§7.2"),
    ),
    (_column(range={"min": {"at": 1}}), "range.min.at", ("present", 1, "§2.2.3")),
    (
        _column(cardinality=3, inferred={"looks_like": "email"}),
        "inferred.looks_like.pattern",
        ("omitted", None, "§4.1.2"),
    ),
    (
        _column(classification="temporal", range={"min": "2016-01-01", "max": "infinity"}),
        "range.span_days",
        (
            "not_applicable",
            None,
            "§2.2.4",
        ),
    ),
    (
        _column(
            classification="temporal",
            range={"min": "2016-01-01", "max": "2024-05-00"},
            unmeasured=["freshness"],
        ),
        "freshness.max_age_days",
        (
            "unmeasured",
            None,
            "§2.2.4",
        ),
    ),
    (
        _column(
            classification="temporal",
            range={"min": "2016-01-01", "max": "infinity"},
            unmeasured=["freshness"],
        ),
        "freshness",
        ("unmeasured", None, "§2.2.4"),
    ),
    (
        _column(classification="unrecognised"),
        "range",
        ("not_applicable", None, "§7.2"),
    ),
]


_STATES = [
    ("column", _column(values=[], values_coverage=1.0), "values", "present", []),
    ("column", _column(cardinality_ratio=0.01), "inferred.candidate_key", "omitted", False),
    (
        "column",
        _column(unmeasured=["cardinality_ratio"]),
        "inferred.candidate_key",
        "unmeasured",
        None,
    ),
    ("column", _column(classification="json"), "inferred.candidate_key", "not_applicable", None),
    ("column", _column(cardinality=40), "inferred.looks_like", "omitted", None),
    ("column", _column(cardinality=0), "inferred.looks_like", "not_applicable", None),
    (
        "column",
        _column(classification="numeric", sql_type="INTEGER", cardinality=5),
        "inferred.looks_like",
        "not_applicable",
        None,
    ),
    (
        "column",
        _column(classification="boolean", sql_type="BOOLEAN", cardinality=2),
        "inferred.looks_like",
        "not_applicable",
        None,
    ),
    (
        "column",
        _column(cardinality=40, unmeasured=["inferred.epoch_unit", "inferred.looks_like"]),
        "inferred.sampled",
        "unmeasured",
        None,
    ),
    (
        "column",
        _column(classification="boolean", unmeasured=["values", "values_coverage"]),
        "values",
        "unmeasured",
        None,
    ),
    ("column", _column(classification="numeric", redacted="mask"), "mean", "withheld", None),
    (
        "column",
        _column(classification="numeric", redacted="drop"),
        "range.min",
        "withheld",
        None,
    ),
    (
        "column",
        _column(classification="numeric", redacted="mask"),
        "range.min",
        "not_applicable",
        None,
    ),
    ("table", {"catalog_only": True, "columns": {}}, "row_count", "not_applicable", None),
    (
        "table",
        {"type": "view", "row_count": 4, "row_count_method": "exact", "columns": {}},
        "row_count",
        "present",
        4,
    ),
    ("table", {"type": "view", "columns": {}}, "physical_layout", "omitted", None),
    ("table", {"unmeasured": ["physical_layout"]}, "physical_layout", "unmeasured", None),
    ("table", {"type": "view"}, "depends_on", "unmeasured", None),
    ("table", {"type": "table"}, "depends_on", "not_applicable", None),
    ("table", {"scope": {"rows_scanned": 40}}, "scope.rows_scanned", "present", 40),
]


@pytest.mark.parametrize(("kind", "data", "path", "state", "value"), _STATES)
def test_an_absence_reads_as_its_state_and_value(
    kind: str,
    data: dict[str, object],
    path: str,
    state: str,
    value: object,
) -> None:
    read = read_column_field if kind == "column" else read_table_block
    got = read(data, path)

    assert (got.state.value, got.value) == (state, value)


@pytest.mark.parametrize(("column", "path", "expected"), _COLUMN_READINGS)
def test_a_column_reading_names_its_state_value_and_section(
    column: dict[str, object],
    path: str,
    expected: tuple[str, object, str],
) -> None:
    got = read_column_field(column, path)

    assert (got.state.value, got.value, got.spec_ref) == expected


_TABLE_READINGS = [
    ({"row_count": 9}, "row_count", ("present", 9, "§2.2.1")),
    (
        {"unmeasured": ["grain"]},
        "grain",
        ("unmeasured", None, "§2.2.1"),
    ),
    (
        {"unmeasured": ["null_patterns.coverage_method"]},
        "null_patterns.coverage_method",
        ("unmeasured", None, "§2.2.1"),
    ),
    (
        {"catalog_only": True},
        "row_count",
        ("not_applicable", None, "§2.2.15"),
    ),
    ({"catalog_only": True}, "scope", ("omitted", None, "§2.2.8")),
    ({}, "row_count", ("not_applicable", None, "§7.3")),
    ({}, "catalog_only", ("omitted", False, "§2.2.15")),
    ({}, "scope", ("omitted", None, "§2.2.8")),
    ({}, "null_patterns", ("omitted", None, "§2.2.10")),
    ({}, "physical_layout", ("omitted", None, "§2.2.11")),
    ({}, "unmeasured", ("omitted", [], "§2.2.1")),
    (
        {},
        "timeline",
        (
            "omitted",
            None,
            "§2.2.16",
        ),
    ),
    (
        {"type": "matview"},
        "depends_on",
        ("unmeasured", None, "§2.2.17"),
    ),
    (
        {"type": "table"},
        "depends_on",
        ("not_applicable", None, "§2.2.17"),
    ),
    (
        {"physical_layout": {"keys": {"sort": ["a"]}}},
        "physical_layout.keys.sort",
        ("present", ["a"], "§2.2.1"),
    ),
]


@pytest.mark.parametrize(("statistics", "name", "expected"), _TABLE_READINGS)
def test_a_table_reading_names_its_state_value_and_section(
    statistics: dict[str, object],
    name: str,
    expected: tuple[str, object, str],
) -> None:
    got = read_table_block(statistics, name)

    assert (got.state.value, got.value, got.spec_ref) == expected


def test_an_unknown_path_is_named_in_the_error() -> None:
    with pytest.raises(KeyError, match="no_such_field"):
        read_column_field(_column(), "no_such_field")

    with pytest.raises(KeyError, match="no_such_block"):
        read_table_block({}, "no_such_block")


def test_numeric_string_is_withheld_under_its_inferred_path_too() -> None:
    column = {"sql_type": "INTEGER", "classification": "numeric"}

    assert verdict_withheld(column, "inferred.looks_like", "numeric_string")


def test_emits_answers_whether_the_column_carries_the_key() -> None:
    column = _column(inferred={"looks_like": "email"})

    assert emits(column, "inferred.looks_like")
    assert not emits(column, "inferred.sensitivity")
    assert not emits(column, "range.min")


@pytest.mark.parametrize(
    ("column", "path", "feature"),
    [
        ({"classification": "text", "cardinality": 3}, "inferred.looks_like", "looks_like"),
        ({"classification": "text", "cardinality": 3}, "inferred.epoch_unit", "looks_like"),
        ({"classification": "unsupported"}, "parts", "parts"),
        ({"classification": "json"}, "size", "parts"),
        ({"classification": "text", "sql_type": "text"}, "sketch", "sketches"),
        ({"classification": "numeric"}, "populated", "timeline"),
    ],
)
def test_a_switched_off_field_reads_disabled_where_the_column_could_carry_it(
    column: dict[str, object],
    path: str,
    feature: str,
) -> None:
    assert read_column_field(column, path, disabled={feature}).state is Absence.DISABLED
    assert read_column_field(column, path).state is not Absence.DISABLED


@pytest.mark.parametrize(
    ("column", "path", "feature"),
    [
        ({"classification": "numeric"}, "inferred.looks_like", "looks_like"),
        ({"classification": "binary"}, "inferred.epoch_unit", "looks_like"),
        ({"classification": "text", "sql_type": "text", "redacted": "mask"}, "sketch", "sketches"),
    ],
)
def test_a_field_the_column_never_carries_is_not_read_as_switched_off(
    column: dict[str, object],
    path: str,
    feature: str,
) -> None:
    assert read_column_field(column, path, disabled={feature}).state is not Absence.DISABLED


def test_a_switched_off_block_reads_disabled_and_the_list_drops_unknown_names() -> None:
    statistics = {"disabled": ["null_patterns", "from_the_future"]}

    assert disabled_of(statistics) == frozenset({"null_patterns"})
    assert read_table_block(statistics, "null_patterns").state is Absence.DISABLED
    assert read_table_block(statistics, "timeline").state is Absence.OMITTED
    assert read_table_block({}, "disabled").value == []


_EQUALS = [
    pytest.param(
        lambda: sample_verdicts("text"),
        {"inferred.looks_like", "inferred.epoch_unit"},
        id="test_a_failed_draw_owes_only_the_verdicts_its_classification_allows",
    ),
    pytest.param(
        lambda: sample_verdicts("binary"),
        {"inferred.looks_like"},
        id="test_a_failed_draw_owes_only_the_verdicts_its_classification_allows",
    ),
    pytest.param(
        lambda: sample_verdicts("numeric"),
        set(),
        id="test_a_failed_draw_owes_only_the_verdicts_its_classification_allows",
    ),
]


@pytest.mark.parametrize(("call", "expected"), _EQUALS)
def test_each_value_reads_as_expected(call: Any, expected: Any) -> None:
    assert call() == expected
