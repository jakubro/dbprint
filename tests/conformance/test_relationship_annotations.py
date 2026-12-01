"""relationships.annotations.yaml checked against the table's own relationships.yaml, per SPEC 2.7.2."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from dbprint.conformance import relationship_annotations as ra
from dbprint.conformance.issue import Issue


_ANN = "s/t/relationships.annotations.yaml"
_EDGE = {"column": ["a"], "target_table": "s.u", "target_column": ["id"]}
_BOTH = {
    "relationships": "relationships.yaml",
    "relationships_annotations": "relationships.annotations.yaml",
}


def _print(
    root: Path,
    refers_to: list[Any],
    annotations: Any,
    *,
    path: str = "s/t",
) -> dict[str, Any]:
    table_dir = root / path
    table_dir.mkdir(parents=True, exist_ok=True)
    (table_dir / "relationships.yaml").write_text(yaml.safe_dump({"refers_to": refers_to}))
    (table_dir / "relationships.annotations.yaml").write_text(
        yaml.safe_dump(_admissible(annotations)),
    )

    return {"tables": {"s.t": {"path": path, "artifacts": dict(_BOTH)}}}


def _admissible(annotations: Any) -> Any:
    """The `format_version` the schema requires, around a body naming only what its test reads."""

    return {"format_version": 1, **annotations} if isinstance(annotations, dict) else annotations


def _unknown(index: int = 0, rel: str = _ANN) -> tuple[str, str, str]:
    return (f"{rel}::refers_to[{index}]", "annotations.unknown-edge", "warning")


def _shape(issues: list[Issue]) -> list[tuple[str, str, str]]:
    return [(i.path, i.code, i.severity) for i in issues]


class TestVerdicts:
    def test_a_verdict_on_an_edge_the_table_does_not_emit(self, tmp_path: Path) -> None:
        manifest = _print(tmp_path, [], {"refers_to": [{**_EDGE, "verdict": "rejected"}]})

        assert _shape(ra.check_verdicts(tmp_path, manifest)) == [_unknown()]

    def test_a_verdict_on_a_declared_edge(self, tmp_path: Path) -> None:
        emitted = [{**_EDGE, "detection": "declared"}]
        manifest = _print(tmp_path, emitted, {"refers_to": [{**_EDGE, "verdict": "rejected"}]})

        assert _shape(ra.check_verdicts(tmp_path, manifest)) == [
            (f"{_ANN}::refers_to[0]", "annotations.verdict-on-declared-edge", "warning"),
        ]

    def test_a_verdict_on_an_edge_stating_no_detection_reads_inferred(self, tmp_path: Path) -> None:
        manifest = _print(tmp_path, [_EDGE], {"refers_to": [{**_EDGE, "verdict": "rejected"}]})

        assert ra.check_verdicts(tmp_path, manifest) == []


class TestEveryTableIsVisited:
    """A table that cannot be checked is passed over; the tables after it are still read."""

    def _manifest(self, tmp_path: Path) -> dict[str, Any]:
        stale = {
            "refers_to": [
                {**_EDGE, "verdict": "rejected", "claims": {"observed.containment": 0.5}},
            ],
        }
        tables: dict[str, Any] = {}

        for name, relationships, annotated in (
            ("a", None, None),
            ("b", "missing", None),
            ("c", "refers_to: [unclosed\n", stale),
            ("d", {"refers_to": []}, ["not a mapping"]),
            ("e", {"refers_to": []}, {"refers_to": "not a list"}),
            ("f", {"refers_to": []}, stale),
        ):
            artifacts: dict[str, str] = {}

            if relationships is not None:
                artifacts = dict(_BOTH)
                table_dir = tmp_path / "s" / name
                table_dir.mkdir(parents=True)

                if relationships != "missing":
                    text = (
                        relationships
                        if isinstance(relationships, str)
                        else yaml.safe_dump(relationships)
                    )
                    (table_dir / "relationships.yaml").write_text(text)
                    (table_dir / "relationships.annotations.yaml").write_text(
                        yaml.safe_dump(_admissible(annotated)),
                    )

            tables[f"s.{name}"] = {"path": f"s/{name}", "artifacts": artifacts}

        return {"tables": tables}

    def test_verdicts(self, tmp_path: Path) -> None:
        issues = ra.check_verdicts(tmp_path, self._manifest(tmp_path))

        assert _shape(issues) == [_unknown(rel="s/f/relationships.annotations.yaml")]


def _claim(tmp_path: Path, stat: Any, raw: Any, observed: dict[str, Any] | None) -> list[Issue]:
    edge = dict(_EDGE) if observed is None else {**_EDGE, "observed": observed}
    manifest = _print(tmp_path, [edge], {"refers_to": [{**_EDGE, "claims": {stat: raw}}]})

    return ra.check_claims(tmp_path, manifest)


@pytest.mark.parametrize(
    ("stat", "raw", "observed", "code"),
    [
        ("observed.containment", {"min": 0.9}, {"containment": 0.95}, None),
        (
            "observed.containment",
            {"min": 0.9},
            {"containment": 0.5},
            "annotations.claim-contradicts-statistic",
        ),
        ("observed.fanout", 1, {"fanout_avg": 1}, "annotations.claim-unassertable"),
        ("observed.fanout_max", {"above": 1}, {"fanout_max": 1}, "annotations.claim-unassertable"),
        ("observed.fanout_max", 1, None, "annotations.claim-unassertable"),
        ("observed.fanout_max", [1], {"fanout_max": 1}, "annotations.claim-unassertable"),
    ],
)
def test_a_claim_is_met_contradicted_or_unassertable(
    tmp_path: Path,
    stat: str,
    raw: Any,
    observed: dict[str, Any] | None,
    code: str | None,
) -> None:
    issues = _claim(tmp_path, stat, raw, observed)

    assert _shape(issues) == (
        [] if code is None else [(f"{_ANN}::refers_to[0].claims.{stat}", code, "warning")]
    )


class TestTheAnnotationFileItself:
    def test_a_path_endpoint_in_refers_to_is_checked(self) -> None:
        body = {"refers_to": ["x", {**_EDGE, "column": ["a", "b"], "path": ["k"]}]}

        assert [(i.path, i.code) for i in ra.check_entry(body, "r.yaml", "s.t")] == [
            ("r.yaml::refers_to[1]", "relationships.path-on-composite-endpoint"),
        ]


@pytest.mark.parametrize(
    "malformed",
    [
        {**_EDGE, "target_table": ["s.u"], "verdict": "rejected"},
        {**_EDGE, "claims": "none"},
        "not an entry",
    ],
)
@pytest.mark.parametrize("check", [ra.check_verdicts, ra.check_claims])
def test_a_file_failing_admission_is_read_by_no_pass(
    tmp_path: Path,
    malformed: Any,
    check: Any,
) -> None:
    emitted = [{**_EDGE, "detection": "declared", "observed": {"containment": 0.5}}]
    stale = {**_EDGE, "verdict": "rejected", "claims": {"observed.containment": 1.0}}

    assert check(tmp_path, _print(tmp_path, emitted, {"refers_to": [stale]})) != []
    assert check(tmp_path, _print(tmp_path, emitted, {"refers_to": [stale, malformed]})) == []
