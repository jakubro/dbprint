"""One partition decides what a `redacted` marker withholds, and every reader takes it from there."""

from __future__ import annotations

from dbprint.spec.redaction import (
    FIELD_ROLES,
    apply_redaction_rule,
)


def test_apply_redaction_rule_keeps_the_count_profile_and_drops_the_rest() -> None:
    column = dict.fromkeys(FIELD_ROLES, 1) | {"redacted": "mask"}

    apply_redaction_rule(column)

    assert set(column) == {
        "cardinality",
        "cardinality_method",
        "cardinality_ratio",
        "classification",
        "collation",
        "derived_from",
        "distribution",
        "frequencies",
        "freshness",
        "geometry",
        "inferred",
        "null_count",
        "null_rate",
        "nullable",
        "occurrences",
        "parts",
        "parts_found",
        "percentiles",
        "physical_layout_key",
        "physical_name",
        "populated",
        "range",
        "redacted",
        "rows_scanned",
        "size",
        "sql_type",
        "types",
        "unmeasured",
        "values",
        "values_coverage",
        "values_coverage_method",
    }


def test_apply_redaction_rule_leaves_an_unmarked_column_alone() -> None:
    column = {field: 1 for field in FIELD_ROLES if field != "redacted"}

    apply_redaction_rule(column)

    assert set(column) == set(FIELD_ROLES) - {"redacted"}
