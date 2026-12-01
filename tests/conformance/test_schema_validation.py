"""JSON Schema violations mapped onto the SPEC 6.3 catalog, through the per-artifact checks."""

from __future__ import annotations

from typing import Any

import pytest

from dbprint.conformance import schema_validation as sv


@pytest.mark.parametrize(
    ("field", "code"),
    [
        ("looks_like", "schema.unknown-looks-like"),
        ("sensitivity", "schema.unknown-sensitivity"),
        ("epoch_unit", "schema.unknown-epoch-unit"),
    ],
)
def test_an_unknown_value_of_a_growing_vocabulary_warns(field: str, code: str) -> None:
    body = {"columns": {"c": {"inferred": {field: "novel"}}}}
    found = [(i.path, i.severity) for i in sv.check_statistics(body, "p.yaml") if i.code == code]

    assert found == [(f"p.yaml::columns.c.inferred.{field}", "warning")]


@pytest.mark.parametrize(
    ("check", "spec_ref"),
    [
        (sv.check_statistics, "§2.2"),
        (sv.check_relationships, "§2.3"),
        (sv.check_manifest, "§2.5"),
        (sv.check_diff, "§2.6"),
        (sv.check_statistics_annotations, "§2.7.1"),
        (sv.check_relationships_annotations, "§2.7.2"),
        (sv.check_manifest_annotations, "§2.7.3"),
    ],
)
def test_a_body_that_is_not_a_mapping_cites_its_artifacts_section(
    check: Any,
    spec_ref: str,
) -> None:
    [issue] = check(5, "p.yaml")

    assert (issue.path, issue.code, issue.severity, issue.spec_ref) == (
        "p.yaml",
        "schema.type-mismatch",
        "error",
        spec_ref,
    )
