"""relationships.yaml invariants: observed arithmetic, per SPEC 2.3."""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

import pytest
import yaml

from dbprint.conformance import relationships as rs
from dbprint.conformance.issue import Issue
from dbprint.spec.sketch import pack_sketch


def _write_print(root: Path, tables: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Write each table's files under `s/<name>`; a None body declares the file but writes none."""

    manifest: dict[str, Any] = {}

    for name, files in tables.items():
        artifacts = {}
        table_dir = root / "s" / name
        table_dir.mkdir(parents=True, exist_ok=True)

        for kind, body in files.items():
            artifacts[kind] = f"{kind}.yaml"

            if body is not None:
                text = body if isinstance(body, str) else yaml.safe_dump(body, sort_keys=False)
                (table_dir / f"{kind}.yaml").write_text(text)

        manifest[f"s.{name}"] = {"path": f"s/{name}", "artifacts": artifacts}

    return {"tables": manifest}


def _edge(
    column: str = "a",
    target: str = "s.u",
    target_column: str = "id",
    **extra: Any,
) -> dict[str, Any]:
    return {"column": [column], "target_table": target, "target_column": [target_column], **extra}


_CHILD = pack_sketch([10, 20, 30, 40])
_PARENT = pack_sketch([20, 40, 60])


def _observed_print(
    tmp_path: Path,
    observed: dict[str, Any],
    *,
    source: dict[str, Any] | None = None,
    target: dict[str, Any] | None = None,
    edge: dict[str, Any] | None = None,
    target_files: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[Issue]]:
    source_column = (
        source
        if source is not None
        else {"cardinality": 4, "null_count": 0, "sketch": {"values": _CHILD}}
    )
    target_column = (
        target if target is not None else {"cardinality": 3, "sketch": {"values": _PARENT}}
    )
    manifest = _write_print(
        tmp_path,
        {
            "t": {
                "relationships": {"refers_to": ["x", {**(edge or _edge()), "observed": observed}]},
                "statistics": {"row_count": 8, "columns": {"a": source_column}},
            },
            "u": target_files
            if target_files is not None
            else {"statistics": {"columns": {"id": target_column}}},
        },
    )

    return manifest, rs.check_observed_arithmetic(tmp_path, manifest)


_WHERE = "s/t/relationships.yaml::refers_to[1].observed"
_EXACT = {
    "fanout_avg": 2.0,
    "target_coverage": 0.666667,
    "containment": 0.5,
    "answerable_count": 4,
    "coherent": False,
}


class TestObservedArithmeticAgainstAnExhaustiveChild:
    def test_an_observed_block_that_recomputes_passes(self, tmp_path: Path) -> None:
        assert _observed_print(tmp_path, dict(_EXACT))[1] == []

    def test_a_fanout_floored_at_one_row_per_key_recomputes(self, tmp_path: Path) -> None:
        source = {"cardinality": 4, "null_count": 6, "sketch": {"values": _CHILD}}

        assert _observed_print(tmp_path, {**_EXACT, "fanout_avg": 1.0}, source=source)[1] == []

    @pytest.mark.parametrize(
        ("field", "wrong", "code"),
        [
            ("fanout_avg", 2.5, "relationships.observed-fanout-mismatch"),
            ("target_coverage", 0.5, "relationships.observed-coverage-mismatch"),
            ("containment", 1.0, "relationships.observed-containment-mismatch"),
            ("answerable_count", 3, "relationships.observed-answerable-count-mismatch"),
            ("coherent", True, "relationships.observed-coherent-mismatch"),
        ],
    )
    def test_a_published_value_that_does_not_recompute(
        self,
        tmp_path: Path,
        field: str,
        wrong: Any,
        code: str,
    ) -> None:
        issues = _observed_print(tmp_path, {**_EXACT, field: wrong})[1]

        assert [(i.path, i.code, i.severity) for i in issues] == [(_WHERE, code, "error")]


class TestObservedArithmeticWithAnEmptyAnswerableSubset:
    """The child's hashes all sit above a truncated parent's threshold: no evidence either way."""

    _PARENT_1024 = pack_sketch(list(range(1, 1025)))

    def _run(self, tmp_path: Path, observed: dict[str, Any]) -> list[Issue]:
        return _observed_print(
            tmp_path,
            observed,
            source={"cardinality": 2, "sketch": {"values": pack_sketch([2000, 3000])}},
            target={"cardinality": 5000, "sketch": {"values": self._PARENT_1024}},
        )[1]

    def test_coverage_falls_back_to_the_cardinality_ratio_and_the_rest_stay_absent(
        self,
        tmp_path: Path,
    ) -> None:
        assert self._run(tmp_path, {"fanout_avg": 4.0, "target_coverage": 0.0004}) == []

    def test_a_containment_and_count_published_anyway(self, tmp_path: Path) -> None:
        observed = {
            "fanout_avg": 4.0,
            "target_coverage": 0.0004,
            "containment": 0.0,
            "answerable_count": 0,
        }

        assert [(i.path, i.code) for i in self._run(tmp_path, observed)] == [
            (_WHERE, "relationships.observed-containment-forbidden"),
            (_WHERE, "relationships.observed-answerable-count-mismatch"),
        ]


class TestObservedArithmeticAgainstATruncatedChild:
    """1,024 child hashes 1..1024 against 500 even parent hashes 2..1000, over a 2**64 domain."""

    def _run(self, tmp_path: Path, observed: dict[str, Any]) -> list[Issue]:
        return _observed_print(
            tmp_path,
            observed,
            source={"cardinality": 2**64, "sketch": {"values": pack_sketch(list(range(1, 1025)))}},
            target={
                "cardinality": 2**64,
                "sketch": {"values": pack_sketch(list(range(2, 1001, 2)))},
            },
        )[1]

    def test_the_rate_is_matched_over_the_hashes_below_the_shared_threshold(
        self,
        tmp_path: Path,
    ) -> None:
        observed = {
            "fanout_avg": 0.0,
            "target_coverage": 0.488759,
            "containment": 0.488759,
            "answerable_count": 1023,
        }

        assert self._run(tmp_path, observed) == []

    def test_a_published_value_off_the_matched_rate(self, tmp_path: Path) -> None:
        observed = {
            "fanout_avg": 0.0,
            "target_coverage": 0.5,
            "containment": 0.5,
            "answerable_count": 1024,
        }

        assert [i.code for i in self._run(tmp_path, observed)] == [
            "relationships.observed-coverage-mismatch",
            "relationships.observed-containment-mismatch",
            "relationships.observed-answerable-count-mismatch",
        ]


class TestObservedArithmeticWithoutSketches:
    @pytest.mark.parametrize("sketch", [None, {"values": 5}, {"values": "not base64!"}, "x"])
    def test_coverage_is_the_cardinality_ratio(self, tmp_path: Path, sketch: Any) -> None:
        source = {"cardinality": 2, "sketch": sketch}

        issues = _observed_print(
            tmp_path,
            {"fanout_avg": 4.0, "target_coverage": 0.9},
            source=source,
        )[1]

        assert [(i.path, i.code) for i in issues] == [
            (_WHERE, "relationships.observed-coverage-mismatch"),
        ]


class TestObservedArithmeticIsSkippedWithoutBothEndpoints:
    _WRONG: ClassVar[dict[str, float]] = {"fanout_avg": 99.0, "target_coverage": 99.0}

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"edge": _edge(column="missing")},
            {"edge": {**_edge(), "column": ["a", "b"]}},
            {"edge": {**_edge(), "target_column": ["id", "x"]}},
            {"edge": {**_edge(), "target_column": "id"}},
            {"edge": {**_edge(), "column": "a"}},
            {"edge": _edge(target="s.outside")},
            {"edge": _edge(target_column="missing")},
            {"target_files": {"relationships": {}}},
            {"target_files": {"statistics": "columns: [unclosed\n"}},
            {"target_files": {"statistics": ["not a mapping"]}},
            {"target_files": {"statistics": None}},
            {"source": {"cardinality": 0}},
            {"source": {"cardinality": "4"}},
            {"target": {"cardinality": 0}},
            {"target": {"cardinality": 3.0}},
        ],
    )
    def test_nothing_to_recompute_against(self, tmp_path: Path, kwargs: dict[str, Any]) -> None:
        assert _observed_print(tmp_path, dict(self._WRONG), **kwargs)[1] == []

    def test_a_scope_incompatible_pair_carries_no_ratio(self, tmp_path: Path) -> None:
        assert _observed_print(tmp_path, {**self._WRONG, "scope_compatible": False})[1] == []

    def test_a_source_without_a_row_count(self, tmp_path: Path) -> None:
        manifest, _ = _observed_print(tmp_path, dict(self._WRONG))
        stats_path = tmp_path / "s" / "t" / "statistics.yaml"
        stats_path.write_text(yaml.safe_dump({"columns": {"a": {"cardinality": 4}}}))

        assert rs.check_observed_arithmetic(tmp_path, manifest) == []

    def test_unreadable_tables_are_passed_over_and_the_rest_still_read(
        self,
        tmp_path: Path,
    ) -> None:
        seen: list[tuple[str, int, int]] = []
        manifest, _ = _observed_print(tmp_path, dict(self._WRONG))
        extra = _write_print(
            tmp_path,
            {
                "a": {"relationships": {}},
                "b": {"relationships": {"refers_to": []}, "statistics": None},
                "c": {"relationships": None, "statistics": {"columns": {}}},
                "d": {"relationships": "refers_to: [unclosed\n", "statistics": {"columns": {}}},
                "e": {"relationships": ["not a mapping"], "statistics": {"columns": {}}},
                "f": {
                    "relationships": {"refers_to": [{"observed": "x"}]},
                    "statistics": {"columns": {}},
                },
            },
        )
        manifest["tables"] = {**extra["tables"], **manifest["tables"]}

        issues = rs.check_observed_arithmetic(
            tmp_path,
            manifest,
            on_table=lambda *event: seen.append(event),
        )

        assert {i.path for i in issues} == {_WHERE}
        assert seen == [(f"s.{name}", i, 8) for i, name in enumerate("abcdeftu", 1)]


class TestMoreObservedArithmetic:
    @pytest.mark.parametrize(
        ("published", "codes"),
        [
            (0.999999, []),
            (1.0, ["relationships.observed-coverage-mismatch"]),
        ],
    )
    def test_a_sketch_measured_coverage_one_value_short_never_reads_one(
        self,
        tmp_path: Path,
        published: float,
        codes: list[str],
    ) -> None:
        source = {"cardinality": 2_999_999, "sketch": {"values": pack_sketch([10, 20, 30])}}
        target = {"cardinality": 3_000_000, "sketch": {"values": pack_sketch([10, 20, 30, 40])}}
        observed = {
            "fanout_avg": 2.666667,
            "target_coverage": published,
            "containment": 1.0,
            "answerable_count": 3,
        }

        issues = _observed_print(tmp_path, observed, source=source, target=target)[1]

        assert [i.code for i in issues] == codes

    @pytest.mark.parametrize(
        ("published", "codes"),
        [
            (0.999999, []),
            (1.0, ["relationships.observed-coverage-mismatch"]),
        ],
    )
    def test_a_cardinality_derived_coverage_one_value_short_never_reads_one(
        self,
        tmp_path: Path,
        published: float,
        codes: list[str],
    ) -> None:
        source = {"cardinality": 2_999_999}
        target = {"cardinality": 3_000_000}
        observed = {"fanout_avg": 2.666667, "target_coverage": published}

        issues = _observed_print(tmp_path, observed, source=source, target=target)[1]

        assert [i.code for i in issues] == codes

    @pytest.mark.parametrize(
        ("published", "codes"),
        [
            (1.0, []),
            (1.199, ["relationships.observed-coverage-mismatch"]),
        ],
    )
    def test_the_cardinality_fallback_is_capped_at_one(
        self,
        tmp_path: Path,
        published: float,
        codes: list[str],
    ) -> None:
        source = {"cardinality": 1199}
        target = {"cardinality": 1000}
        observed = {"fanout_avg": 2.666667, "target_coverage": published}

        issues = _observed_print(tmp_path, observed, source=source, target=target)[1]

        assert [i.code for i in issues] == codes

    def test_a_truncated_child_with_nothing_compared_carries_no_overlap(
        self,
        tmp_path: Path,
    ) -> None:
        child = {"cardinality": 2000, "sketch": {"values": pack_sketch(list(range(5000, 6024)))}}
        parent = {"cardinality": 5000, "sketch": {"values": pack_sketch(list(range(1, 1025)))}}
        observed = {
            "fanout_avg": 0.0,
            "target_coverage": 0.4,
            "containment": 0.0,
            "answerable_count": 0,
        }

        assert [
            i.code for i in _observed_print(tmp_path, observed, source=child, target=parent)[1]
        ] == [
            "relationships.observed-containment-forbidden",
            "relationships.observed-answerable-count-mismatch",
        ]

    def test_overlap_published_for_an_endpoint_with_no_sketch(self, tmp_path: Path) -> None:
        observed = {
            "fanout_avg": 2.666667,
            "target_coverage": 0.666667,
            "containment": 1.0,
            "answerable_count": 3,
        }
        source = {"cardinality": 2}

        assert [i.code for i in _observed_print(tmp_path, observed, source=source)[1]] == [
            "relationships.observed-containment-forbidden",
            "relationships.observed-answerable-count-mismatch",
        ]


_TRUNCATED = {"cardinality": 5000, "sketch": {"values": pack_sketch(list(range(1, 1025)))}}


class TestMeasuredEdgeFloor:
    """SPEC 2.3.11 rule 3, read from the measured edge's own `observed` block."""

    _CODE = "relationships.measured-edge-below-floor"

    def _codes(self, tmp_path: Path, observed: Any, **kwargs: Any) -> list[str]:
        edge = {**_edge(detection="measured"), "observed": observed}
        manifest = _write_print(
            tmp_path,
            {
                "t": {
                    "relationships": {"refers_to": [edge]},
                    "statistics": {
                        "row_count": 8,
                        "columns": {
                            "a": kwargs.get(
                                "source",
                                {"cardinality": 4, "null_count": 0, "sketch": {"values": _CHILD}},
                            ),
                        },
                    },
                },
                "u": {
                    "statistics": {
                        "columns": {
                            "id": kwargs.get(
                                "target",
                                {"cardinality": 5, "sketch": {"values": _PARENT}},
                            ),
                        },
                    },
                },
            },
        )

        return [
            i.code for i in rs.check_observed_arithmetic(tmp_path, manifest) if i.code == self._CODE
        ]

    @pytest.mark.parametrize(
        ("observed", "below"),
        [
            pytest.param(None, True, id="no_observed_block"),
            pytest.param({"scope_compatible": False}, True, id="scope_incompatible"),
            pytest.param({"containment": 0.9, "answerable_count": 1000}, True, id="below_0.95"),
            pytest.param({"containment": 1.0, "answerable_count": 399}, True, id="count_399"),
            pytest.param({"containment": 0.95, "answerable_count": 400}, False, id="at_the_floor"),
            pytest.param({"containment": 1.0, "answerable_count": 400}, False, id="count_400"),
        ],
    )
    def test_truncated_evidence_needs_400_compared_and_95_percent(
        self,
        tmp_path: Path,
        observed: Any,
        below: bool,
    ) -> None:
        codes = self._codes(
            tmp_path,
            observed,
            source=_TRUNCATED,
            target={"cardinality": 9000, "sketch": {"values": pack_sketch(list(range(1, 1025)))}},
        )

        assert bool(codes) is below

    def test_exhaustive_sketches_make_exactly_one_enough(self, tmp_path: Path) -> None:
        observed = {"containment": 1.0, "answerable_count": 4}

        assert self._codes(tmp_path, observed) == []

    def test_one_truncated_side_does_not(self, tmp_path: Path) -> None:
        observed = {"containment": 1.0, "answerable_count": 4}

        assert self._codes(tmp_path, observed, target=_TRUNCATED) == [self._CODE]

    def test_an_edge_that_is_not_measured_is_not_held_to_it(self, tmp_path: Path) -> None:
        edge = {**_edge(detection="inferred"), "observed": {"containment": 0.1}}
        manifest = _write_print(
            tmp_path,
            {
                "t": {
                    "relationships": {"refers_to": [edge]},
                    "statistics": {"row_count": 8, "columns": {}},
                },
            },
        )

        assert rs.check_observed_arithmetic(tmp_path, manifest) == []
