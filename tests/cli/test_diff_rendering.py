"""Unit tests for the dbprint diff renderers (text + structured)."""

from __future__ import annotations

import json
from io import StringIO
from typing import Any

import pytest
import yaml

from dbprint.cli.rendering.diff_data import (
    DiffRenderOptions,
    render_data,
    render_human_text,
)
from dbprint.spec.drift import DATA_CHANGE_KINDS, SHAPE_CHANGE_KINDS
from tests.fixtures import diff_golden


def _options(threshold_override: float | None = None) -> DiffRenderOptions:
    return DiffRenderOptions(
        thresholds={
            "cardinality_ratio": 0.02,
            "percentile_pct": 0.05,
            "values_coverage": 0.05,
            "default": 0.01,
        },
        threshold_override=threshold_override,
    )


def _empty_diff() -> dict[str, Any]:
    return {
        "format_version": 1,
        "connection": "primary",
        "adapter": "postgres",
        "changes": [],
        "summary": {},
    }


def _diff_with(changes: list[dict[str, Any]]) -> dict[str, Any]:
    base = _empty_diff()
    base["changes"] = changes

    return base


class TestEmptyDiff:
    def test_a_clean_diff_states_so_and_shows_none_in_every_section(self) -> None:
        clean = {
            **_empty_diff(),
            "summary": {"unchanged_tables": 0},
            "target": {"selectors": {"include": [], "exclude": []}},
        }
        text = render_human_text(clean, _options())

        for label in (
            "Modified (DDL)",
            "Modified (row count)",
            "Modified (grain)",
            "Modified (physical layout)",
            "Modified (depends_on)",
            "Modified (external)",
            "Modified (statistics)",
            "Modified (relationships)",
            "Added",
            "Removed",
        ):
            assert label in text

        # Every rendered section shows the (none) marker; no v1 diff compares indexes.
        assert "Modified (indexes)" not in text
        assert text.count("(none)") == 11
        assert "Summary: no changes" in text
        assert "selectors" not in text


class TestEveryEventKind:
    def test_a_diff_holding_every_event_kind_renders_as_the_golden(self) -> None:
        held = {change["kind"] for change in diff_golden.DIFF["changes"]}

        assert held == SHAPE_CHANGE_KINDS | DATA_CHANGE_KINDS
        assert diff_golden.render() == diff_golden.GOLDEN.read_text(encoding="utf-8")


_STATISTIC = {
    "kind": "statistic_changed",
    "table": "public.curator",
    "column": "id",
    "stat": "cardinality_ratio",
    "before": 1.0,
}


class TestStatisticsThreshold:
    @pytest.mark.parametrize(
        ("change", "options", "shown", "elided"),
        [
            pytest.param(
                {"after": 1.005, "delta": 0.005, "delta_pct": 0.005},
                _options(),
                False,
                True,
                id="below-the-threshold",
            ),
            pytest.param(
                {"after": 0.95, "delta": -0.05, "delta_pct": -0.05},
                _options(),
                True,
                False,
                id="above-the-threshold",
            ),
            pytest.param(
                {"after": 0.9, "delta": -0.1, "delta_pct": -0.1},
                DiffRenderOptions(thresholds={"cardinality_ratio": 0.5, "default": 0.01}),
                False,
                True,
                id="a-coarse-configured-threshold",
            ),
            pytest.param(
                {"after": 0.9, "delta": -0.1, "delta_pct": -0.1},
                DiffRenderOptions(thresholds={"cardinality_ratio": 0.05, "default": 0.01}),
                True,
                False,
                id="a-fine-configured-threshold",
            ),
            pytest.param(
                {"after": 1.0001, "delta": 0.0001, "delta_pct": 0.0001},
                _options(threshold_override=0.0),
                True,
                False,
                id="override-zero",
            ),
            pytest.param(
                {
                    "column": "status",
                    "stat": "classification",
                    "before": "categorical",
                    "after": "text",
                },
                _options(),
                True,
                False,
                id="no-delta-pct",
            ),
        ],
    )
    def test_the_renderer_judges_by_the_thresholds_it_is_handed(
        self,
        change: dict[str, Any],
        options: DiffRenderOptions,
        shown: bool,
        elided: bool,
    ) -> None:
        event = {**_STATISTIC, **change}
        text = render_human_text(_diff_with([event]), options)

        assert (f"{event['column']} {event['stat']}" in text) == shown
        assert ("Modified (statistics):\n  (none)" in text) == (not shown)
        assert ("1 change elided below threshold" in text) == elided


class TestHeadline:
    """SPEC 2.6.4: what was compared, and the artifact's own totals, before the sections."""

    def test_the_summary_is_read_from_the_artifact_not_recomputed_from_rendered_events(
        self,
    ) -> None:
        """A threshold-elided event still counts in the headline (SPEC 2.6.9's own split)."""

        diff = {
            **_diff_with(
                [
                    {
                        "kind": "statistic_changed",
                        "table": "t",
                        "column": "x",
                        "stat": "cardinality_ratio",
                        "before": 1.0,
                        "after": 1.0001,
                        "delta": 0.0001,
                        "delta_pct": 0.0001,
                    },
                ],
            ),
            "summary": {"statistics_drifted": 5},
        }
        text = render_human_text(diff, _options())
        assert "statistics_drifted=5" in text
        assert "(1 change elided below threshold)" in text


class TestRelationshipsDualDirection:
    def test_self_referencing_edge_renders_exactly_one_line(self) -> None:
        """`relationships_changed` counts a self-referencing FK as one event - the rendered text
        must agree, not print the outgoing and incoming halves as two lines.
        """

        diff = _diff_with(
            [
                {
                    "kind": "relationship_added",
                    "source_table": "public.botanist",
                    "source_column": ["mentor_id"],
                    "target_table": "public.botanist",
                    "target_column": ["id"],
                    "detection": "declared",
                },
            ],
        )
        text = render_human_text(diff, _options())
        section = text.split("Modified (relationships):")[1].split("Added:")[0]
        edge_lines = [line for line in section.splitlines() if "->" in line or "<-" in line]

        assert len(edge_lines) == 1


class TestStructuredOutput:
    def test_yaml_is_multidoc(self) -> None:
        diffs = [_empty_diff(), {**_empty_diff(), "connection": "secondary"}]
        buf = StringIO()
        render_data(diffs, "yaml", buf)
        docs = list(yaml.safe_load_all(buf.getvalue()))
        assert len(docs) == 2
        assert docs[0]["connection"] == "primary"
        assert docs[1]["connection"] == "secondary"

    def test_json_is_array(self) -> None:
        diffs = [_empty_diff(), {**_empty_diff(), "connection": "secondary"}]
        buf = StringIO()
        render_data(diffs, "json", buf)
        data = json.loads(buf.getvalue())
        assert isinstance(data, list)
        assert {d["connection"] for d in data} == {"primary", "secondary"}

    def test_structured_output_ignores_threshold(self) -> None:
        # Even a tiny sub-threshold drift survives in machine output.
        diff = _diff_with(
            [
                {
                    "kind": "statistic_changed",
                    "table": "t",
                    "column": "x",
                    "stat": "cardinality_ratio",
                    "before": 1.0,
                    "after": 1.0001,
                    "delta": 0.0001,
                    "delta_pct": 0.0001,
                },
            ],
        )
        buf = StringIO()
        render_data([diff], "json", buf)
        data = json.loads(buf.getvalue())
        assert data[0]["changes"][0]["kind"] == "statistic_changed"


# The kinds whose operands are not scalars, each with the shape its own section reads.
_STRUCTURED_OPERANDS: dict[str, dict[str, Any]] = {
    "depends_on_changed": {"before": ["s.a"], "after": ["s.b"]},
    "grain_changed": {"before": {"keys": []}, "after": {"keys": [{"columns": ["id"]}]}},
    "index_modified": {
        "index_name": "t_b_idx",
        "before": {"columns": ["b"], "unique": True, "type": "btree"},
        "after": {"columns": ["b"], "unique": False, "type": "btree"},
    },
    "physical_layout_changed": {
        "before": None,
        "after": {"mechanism": "cluster", "keys": [{"expression": "b"}]},
    },
    "merging_changed": {
        "before": None,
        "after": {
            "engine": "ReplacingMergeTree",
            "key": [{"expression": "b"}],
            "one_row_per_key": True,
            "rows": "stored",
        },
    },
}


class TestEveryKindRenders:
    """A kind the drift mapping declares but no section lists would render nowhere."""

    @pytest.mark.parametrize("kind", sorted(SHAPE_CHANGE_KINDS | DATA_CHANGE_KINDS))
    def test_every_declared_kind_lands_in_a_section(self, kind: str) -> None:
        event = {
            "kind": kind,
            "table": "s.t",
            "column": "b",
            "stat": "cardinality_ratio",
            "before": 1,
            "after": 2,
            "delta": 1,
            "delta_pct": 1.0,
            **_STRUCTURED_OPERANDS.get(kind, {}),
        }

        text = render_human_text(_diff_with([event]), _options(threshold_override=0.0))

        # The indexes section appears only when it has an event to show.
        expected = 11 if kind.startswith("index_") else 10

        assert text.count("(none)") == expected, f"{kind} rendered in no section"
