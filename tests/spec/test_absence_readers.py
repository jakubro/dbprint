"""Every reader of `statistics.yaml` asks `spec.absence` what an absent field means.

Agreement with the 2.2.3 matrix, and each surface's mapping of an absent field.
"""

from __future__ import annotations

from typing import Any

import pytest

from dbprint.assertions import statistic
from dbprint.assertions.parser import AssertionSet, TablePredicates
from dbprint.conformance.column_annotations import _check_claim
from dbprint.docs.view import column_view
from dbprint.engine import notes_synthesis
from dbprint.spec.absence import (
    Absence,
    read_column_field,
)
from tests.spec._spec_markdown import matrix, section, table_rows


def _forbidden_cells() -> list[tuple[str, str]]:
    classifications = [c.strip("`") for c in table_rows(section("#### 2.2.3", "#### 2.2.4"))[0][1:]]

    return [
        (classification, field)
        for field, verdicts in matrix().items()
        for classification, verdict in zip(classifications, verdicts, strict=True)
        if verdict.startswith("—")
    ]


@pytest.mark.parametrize(("classification", "field"), _forbidden_cells())
def test_every_forbidden_cell_reads_not_applicable(classification: str, field: str) -> None:
    column = {"sql_type": "VARCHAR", "classification": classification}

    if field != "cardinality_ratio":
        column["cardinality_ratio"] = 0.5

    assert read_column_field(column, field).state is Absence.NOT_APPLICABLE


_BROKEN_KEY = {
    "sql_type": "INTEGER",
    "classification": "categorical",
    "cardinality": 10,
    "cardinality_ratio": 0.0167,
}
_PROSE_COLUMN = {
    "sql_type": "VARCHAR",
    "classification": "text",
    "cardinality": 5,
    "cardinality_ratio": 0.01,
}
_LOST_VALUES = {
    "sql_type": "BOOLEAN",
    "classification": "boolean",
    "cardinality": 2,
    "cardinality_ratio": 0.0033,
    "unmeasured": ["values", "values_coverage"],
}
_LOST_CARDINALITY = {
    "sql_type": "VARCHAR",
    "classification": "categorical",
    "unmeasured": ["cardinality", "cardinality_ratio"],
}
_CATALOG_ONLY = {"sql_type": "INTEGER", "classification": "numeric"}


def _evaluate(
    columns: dict[str, dict[str, Any]],
    table: dict[str, Any] | None = None,
    **predicates: Any,
) -> dict[str, tuple[str, str]]:
    preds = TablePredicates(
        fqn="db.main.t",
        row_count=predicates.pop("row_count", None),
        columns={"c": predicates},
    )
    stats = {"db.main.t": {"columns": columns, **(table or {})}}
    issues = statistic.evaluate(AssertionSet(tables={"db.main.t": preds}), "wh", stats)

    return {i.path.rsplit(".", 1)[-1]: (i.code, i.detail) for i in issues}


@pytest.mark.parametrize(
    ("column", "stat", "expected", "code"),
    [
        (_PROSE_COLUMN, "looks_like", "email", "assertion.looks-like-mismatch"),
        (
            {**_BROKEN_KEY, "classification": "categorical"},
            "looks_like",
            "numeric_string",
            "assertion.inapplicable-stat",
        ),
    ],
    ids=["omitted-pattern", "withheld-verdict"],
)
def test_an_assertion_maps_each_reading(
    column: dict[str, Any],
    stat: str,
    expected: Any,
    code: str,
) -> None:
    assert _evaluate({"c": column}, **{stat: expected})[stat][0] == code


def test_a_non_key_asserted_as_non_key_passes() -> None:
    assert _evaluate({"c": _BROKEN_KEY}, candidate_key=False) == {}


def test_an_unmeasured_stat_says_so() -> None:
    _, detail = _evaluate({"c": _LOST_VALUES}, accepted_values=[True])["accepted_values"]

    assert "unmeasured" in detail


def test_row_count_on_a_catalog_only_file_is_inapplicable() -> None:
    issues = _evaluate({"c": _CATALOG_ONLY}, {"catalog_only": True}, row_count={"max": 10})

    assert issues["row_count"][0] == "assertion.inapplicable-stat"


def test_a_stale_claim_contradicts_rather_than_going_unassertable() -> None:
    [issue] = _check_claim("t/statistics.annotations.yaml", "c", "candidate_key", True, _BROKEN_KEY)

    assert issue.code == "annotations.claim-contradicts-statistic"
    assert "cardinality_ratio" in issue.detail


@pytest.mark.parametrize(
    ("column", "forbidden"),
    [(_LOST_VALUES, "true / "), (_LOST_CARDINALITY, "distinct")],
    ids=["lost-values", "lost-cardinality"],
)
def test_notes_render_no_number_for_a_lost_measurement(
    column: dict[str, Any],
    forbidden: str,
) -> None:
    note = notes_synthesis.synthesize(column).text

    assert forbidden not in note
    assert "unmeasured:" in note


_REDACTED_NUMBER = {
    "sql_type": "INTEGER",
    "classification": "numeric",
    "cardinality": 600,
    "cardinality_ratio": 1.0,
    "redacted": "mask",
}

# One probe per non-present state (SPEC 7): the column, and the field it lacks.
_STATES: dict[str, tuple[dict[str, Any], str]] = {
    "omitted": (_BROKEN_KEY, "inferred.candidate_key"),
    "not_applicable": (_CATALOG_ONLY, "inferred.candidate_key"),
    "unmeasured": (_LOST_VALUES, "values"),
    "withheld": (_REDACTED_NUMBER, "mean"),
}
_KEYED = {"cardinality": 600, "cardinality_ratio": 1.0, "inferred": {"candidate_key": True}}
# The same column with the field present - each row's control that the surface renders the claim.
_PRESENT: dict[str, dict[str, Any]] = {
    "omitted": {**_BROKEN_KEY, **_KEYED},
    "not_applicable": {**_CATALOG_ONLY, **_KEYED},
    "unmeasured": {
        **{k: v for k, v in _LOST_VALUES.items() if k != "unmeasured"},
        "values": [{"value": True, "count": 400}, {"value": False, "count": 200}],
        "values_coverage": 1.0,
    },
    "withheld": {
        **{k: v for k, v in _REDACTED_NUMBER.items() if k != "redacted"},
        "mean": 3.5,
        "range": {"min": 1, "max": 6},
    },
}
# What each surface says when the field is present; `hints_only` states keys, never values.
_CLAIMS: dict[tuple[str, str], str] = {
    ("notes", "omitted"): "candidate key",
    ("notes", "not_applicable"): "candidate key",
    ("notes", "unmeasured"): "true: ",
    ("notes", "withheld"): "mean: ",
    ("hints", "omitted"): "candidate key",
    ("hints", "not_applicable"): "candidate key",
    ("docs", "unmeasured"): "covered",
    ("docs", "withheld"): "'bounds'",
}


def _rendered(surface: str, column: dict[str, Any]) -> str:
    if surface == "notes":
        return notes_synthesis.synthesize(column).text

    if surface == "hints":
        return notes_synthesis.synthesize(column, hints_only=True).text

    view = column_view("c", column, 600, None, {})

    return " ".join(str(value) for value in view.values())


@pytest.mark.parametrize(("surface", "state"), sorted(_CLAIMS))
def test_no_rendering_claims_what_an_absent_field_would_have_said(surface: str, state: str) -> None:
    column, field = _STATES[state]
    claim = _CLAIMS[surface, state]

    assert read_column_field(column, field).state.value == state
    assert claim in _rendered(surface, _PRESENT[state])
    assert claim not in _rendered(surface, column)


def test_the_notes_and_the_docs_page_name_an_unmeasured_field() -> None:
    view = column_view("c", _LOST_VALUES, 600, None, {})

    assert "unmeasured" in notes_synthesis.synthesize(_LOST_VALUES).text
    assert "values" in (view["unmeasured"] or ())


@pytest.mark.parametrize(
    ("state", "stat", "expected", "code"),
    [
        ("omitted", "candidate_key", True, "assertion.candidate-key-mismatch"),
        ("not_applicable", "candidate_key", True, "assertion.inapplicable-stat"),
        ("unmeasured", "accepted_values", [True, False], "assertion.inapplicable-stat"),
        ("withheld", "range.min", {"max": 1}, "assertion.redacted-stat"),
    ],
)
def test_the_assertion_payload_maps_each_state(
    state: str,
    stat: str,
    expected: Any,
    code: str,
) -> None:
    column, _ = _STATES[state]

    assert _evaluate({"c": column}, **{stat: expected})[stat.rsplit(".", 1)[-1]][0] == code
