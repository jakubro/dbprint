"""statistics.annotations.yaml checked against the table's own statistics.yaml, per SPEC 2.7.1."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from dbprint.conformance import column_annotations as ca
from dbprint.conformance.issue import Issue


_ANN = "s/t/statistics.annotations.yaml"
_BOTH = {"statistics": "statistics.yaml", "statistics_annotations": "statistics.annotations.yaml"}
_COLOR = {
    "sql_type": "text",
    "nullable": False,
    "null_count": 0,
    "null_rate": 0.0,
    "classification": "categorical",
    "cardinality": 2,
    "cardinality_ratio": 0.2,
    "cardinality_method": "exact",
    "values": [{"value": "red", "count": 6}, {"value": "blue", "count": 4}],
    "values_coverage": 1.0,
    "distribution": "uniform",
}
_STATS = {"row_count": 10, "columns": {"color": _COLOR, "code": {**_COLOR, "redacted": "mask"}}}
_CHECKS = [ca.check_stale_keys, ca.check_grain_annotations, ca.check_claims, ca.check_value_notes]


def _print(
    root: Path,
    annotations: Any,
    statistics: Any = _STATS,
    *,
    path: str = "s/t",
) -> dict[str, Any]:
    table_dir = root / path
    table_dir.mkdir(parents=True, exist_ok=True)
    (table_dir / "statistics.yaml").write_text(yaml.safe_dump(statistics))
    (table_dir / "statistics.annotations.yaml").write_text(
        yaml.safe_dump(_admissible(annotations), sort_keys=False),
    )

    return {"tables": {"s.t": {"path": path, "artifacts": dict(_BOTH)}}}


def _admissible(annotations: Any) -> Any:
    """The fields the schema requires, around a body that names only what its test reads."""

    if not isinstance(annotations, dict):
        return annotations

    return {"format_version": 1, "columns": {}, **annotations}


class TestAClaimIsReadAgainstTheScopeAndTypeOfItsColumn:
    def test_a_value_list_exhaustive_over_a_scoped_read_cannot_settle_a_domain_claim(
        self,
        tmp_path: Path,
    ) -> None:
        statistics = {**_STATS, "scope": {"rows_scanned": 10, "sample": 0.5}}
        annotations = {"columns": {"color": {"claims": {"accepted_values": ["red", "blue"]}}}}

        [issue] = ca.check_claims(tmp_path, _print(tmp_path, annotations, statistics))

        assert (issue.code, issue.path) == (
            "annotations.claim-unassertable",
            f"{_ANN}::columns.color.claims.accepted_values",
        )
        assert "complete over the rows scanned only" in issue.detail

    def test_a_numeric_string_verdict_is_never_expected_on_a_numeric_type(
        self,
        tmp_path: Path,
    ) -> None:
        column = {**_COLOR, "sql_type": "integer", "inferred": {"looks_like": "phone"}}
        statistics = {"row_count": 10, "columns": {"color": column}}
        annotations = {"columns": {"color": {"claims": {"looks_like": "numeric_string"}}}}

        issues = ca.check_claims(tmp_path, _print(tmp_path, annotations, statistics))

        assert [(i.path, i.code, i.severity) for i in issues] == [
            (
                f"{_ANN}::columns.color.claims.looks_like",
                "annotations.claim-unassertable",
                "warning",
            ),
        ]


class TestDerivedFrom:
    """SPEC 2.7.1: a lineage source the print lacks is stale, at warning severity."""

    def _sources(self, tmp_path: Path, *sources: dict[str, str]) -> list[Issue]:
        manifest = _print(tmp_path, {"columns": {"color": {"derived_from": list(sources)}}})

        return ca.check_derived_from(tmp_path, manifest)

    def test_a_source_the_print_holds_is_quiet(self, tmp_path: Path) -> None:
        assert self._sources(tmp_path, {"table": "s.t", "column": "code"}) == []

    def test_an_unknown_table_and_an_unknown_column_are_each_named(self, tmp_path: Path) -> None:
        issues = self._sources(
            tmp_path,
            {"table": "s.t", "column": "shade"},
            {"table": "s.elsewhere", "column": "color"},
        )

        assert [(i.path, i.code, i.severity) for i in issues] == [
            (f"{_ANN}::columns.color.derived_from[0]", "annotations.unknown-source", "warning"),
            (f"{_ANN}::columns.color.derived_from[1]", "annotations.unknown-source", "warning"),
        ]
        assert "s.elsewhere.color" in issues[1].detail

    def test_a_malformed_source_is_left_to_the_schema(self, tmp_path: Path) -> None:
        manifest = _print(
            tmp_path,
            {"columns": {"color": {"derived_from": [{"table": {"a": 1}, "column": ["x"]}]}}},
        )

        assert ca.check_derived_from(tmp_path, manifest) == []


class TestATableThatScannedNothing:
    def _both(self, tmp_path: Path, rows_scanned: int) -> list[Issue]:
        statistics = {"row_count": 3, "scope": {"rows_scanned": rows_scanned}, "columns": {}}
        manifest = _print(
            tmp_path,
            {
                "columns": {"color": {"note": "x"}, "tone": {"derived_from": [_SOURCE]}},
                "grain": {"keys": [{"columns": ["color"]}]},
            },
            statistics,
        )

        return [
            *ca.check_stale_keys(tmp_path, manifest),
            *ca.check_grain_annotations(tmp_path, manifest),
            *ca.check_derived_from(tmp_path, manifest),
        ]

    def test_no_key_is_stale(self, tmp_path: Path) -> None:
        assert self._both(tmp_path, 0) == []

    def test_a_read_that_took_rows_still_reports_every_key(self, tmp_path: Path) -> None:
        assert sorted(i.code for i in self._both(tmp_path, 3)) == [
            "annotations.grain-unknown-column",
            "annotations.unknown-column",
            "annotations.unknown-column",
            "annotations.unknown-source",
        ]


_SOURCE = {"table": "s.t", "column": "color"}


_INFERRED = {
    **_COLOR,
    "cardinality_ratio": 1.0,
    "inferred": {
        "looks_like": "email",
        "sampled": 10,
        "matched": 10,
        "candidate_key": True,
        "sensitivity": "contact",
        "epoch_unit": "seconds",
    },
}
_NEAR_MISS = {
    **_COLOR,
    "inferred": {"looks_like_candidate": "email", "looks_like_candidate_share": 0.6},
}


class TestRejections:
    """SPEC 2.7.1: a rejection naming a field the column does not carry is stale, at warning."""

    def _rejections(
        self,
        tmp_path: Path,
        rejected: list[str],
        column: dict[str, Any] = _COLOR,
        **statistics: Any,
    ) -> list[Issue]:
        stats = {**_STATS, "columns": {"color": column}, **statistics}
        manifest = _print(tmp_path, {"columns": {"color": {"rejected": rejected}}}, stats)

        return ca.check_rejections(tmp_path, manifest)

    def test_a_field_the_column_carries_is_quiet(self, tmp_path: Path) -> None:
        rejected = ["candidate_key", "looks_like", "sensitivity", "epoch_unit"]

        assert self._rejections(tmp_path, rejected, _INFERRED) == []
        assert self._rejections(tmp_path, ["looks_like_candidate"], _NEAR_MISS) == []

    @pytest.mark.parametrize(
        "field",
        ["candidate_key", "looks_like", "looks_like_candidate", "sensitivity", "epoch_unit"],
    )
    def test_a_field_the_column_lacks_is_stale(self, tmp_path: Path, field: str) -> None:
        issues = self._rejections(tmp_path, [field])

        assert [(i.path, i.code, i.severity) for i in issues] == [
            (f"{_ANN}::columns.color.rejected", "annotations.unknown-inference", "warning"),
        ]
        assert field in issues[0].detail

    def test_every_stale_name_on_a_column_is_one_finding(self, tmp_path: Path) -> None:
        issues = self._rejections(tmp_path, ["epoch_unit", "candidate_key"])

        assert len(issues) == 1
        assert "['epoch_unit', 'candidate_key']" in issues[0].detail

    def test_a_field_unmeasured_on_the_column_is_quiet(self, tmp_path: Path) -> None:
        column = {**_COLOR, "unmeasured": ["inferred.looks_like"]}

        assert self._rejections(tmp_path, ["looks_like"], column) == []

    def test_a_field_switched_off_for_the_table_is_quiet(self, tmp_path: Path) -> None:
        assert self._rejections(tmp_path, ["looks_like"], disabled=["looks_like"]) == []

    def test_a_column_the_statistics_lack_is_only_a_stale_key(self, tmp_path: Path) -> None:
        manifest = _print(tmp_path, {"columns": {"shade": {"rejected": ["epoch_unit"]}}})

        assert ca.check_rejections(tmp_path, manifest) == []
        assert [i.code for i in ca.check_stale_keys(tmp_path, manifest)] == [
            "annotations.unknown-column",
        ]


_FINDING = {
    "color": {
        "claims": {"null_count": 3},
        "values": [{"value": "green", "note": "x"}],
        "rejected": ["epoch_unit"],
    },
    "shade": {"note": "a column the statistics lack"},
}


class TestAFileFailingAdmissionIsReadByNoPass:
    """SPEC 2.7: a body that fails its schema, or keys a mapping by a non-string, is withheld."""

    @pytest.mark.parametrize(
        "malformed",
        [
            {"columns": {**_FINDING, "first": "not an entry"}},
            {"columns": _FINDING, "grain": {"keys": [{"columns": [{"id": 1}]}]}},
            {"columns": {**_FINDING, "code": {"values": [{"value": ["red"], "note": "x"}]}}},
            {"columns": {**_FINDING, "code": {"claims": {1: 3}}}},
            {"columns": {**_FINDING, "code": {"note": 5}}},
        ],
    )
    @pytest.mark.parametrize("check", [*_CHECKS, ca.check_derived_from, ca.check_rejections])
    def test_no_annotations_finding_is_reported(
        self,
        tmp_path: Path,
        malformed: dict[str, Any],
        check: Any,
    ) -> None:
        assert check(tmp_path, _print(tmp_path, malformed)) == []

    def test_the_same_body_admitted_is_reported(self, tmp_path: Path) -> None:
        assert ca.check_stale_keys(tmp_path, _print(tmp_path, {"columns": _FINDING})) != []
