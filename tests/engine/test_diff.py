"""Diff computation tests - every v1 change kind."""

from __future__ import annotations

import dataclasses
import json
from typing import Any

import pytest

from dbprint.engine import diff as diff_module
from dbprint.engine.diff import (
    ColumnState,
    DiffSelectors,
    FkState,
    GrainKeyState,
    IndexState,
    PhysicalLayoutKeyState,
    PhysicalLayoutState,
    TableGrainState,
    TableState,
    comparable_columns,
    compute,
    has_schema_changes,
    merging_from_block,
)
from dbprint.spec import drift
from tests._secrets import FORMATS


SELECTORS = DiffSelectors(include=("*",), exclude=())
SCAN_TS = "2026-06-08T00:00:00Z"
GEN_TS = "2026-06-08T00:00:01Z"


def _table(fqn: str = "public.t", **kwargs: Any) -> TableState:
    """Build a fully-known TableState; the diff-tests probe diff logic, not baseline hydration."""

    state = TableState(
        fqn=fqn,
        type="table",
        columns={},
        relationships=[],
        indexes={},
        column_comments={},
        statistics={},
        table_comment_known=True,
    )

    for k, v in kwargs.items():
        setattr(state, k, v)

    return state


def _compute(baseline, current, **overrides) -> dict[str, Any]:
    return compute(
        baseline,
        current,
        connection_name=overrides.get("connection_name", "primary"),
        adapter_kind=overrides.get("adapter_kind", "postgres"),
        baseline_path=overrides.get("baseline_path", "prints/primary"),
        baseline_generated_at=overrides.get("baseline_generated_at"),
        baseline_dbprint_version=overrides.get("baseline_dbprint_version"),
        scanned_at=overrides.get("scanned_at", SCAN_TS),
        selectors=overrides.get("selectors", SELECTORS),
        generated_at=overrides.get("generated_at", GEN_TS),
        carried=overrides.get("carried", frozenset()),
    )


def _kinds(diff: dict[str, Any]) -> list[str]:
    return [c["kind"] for c in diff["changes"]]


_ABSENT = "absent"


def _fk(on_delete: str | None = "CASCADE", **extra: Any) -> FkState:
    return FkState(
        source_columns=("a",),
        target_table="public.other",
        target_columns=("id",),
        on_delete=on_delete,
        on_update="NO ACTION" if on_delete else None,
        **extra,
    )


def _guess() -> FkState:
    return FkState(
        source_columns=("collector_id",),
        target_table="public.collector",
        target_columns=("collector_id",),
        on_delete=None,
        on_update=None,
        detection="inferred",
    )


def _typed(
    name: str,
    sql_type: str,
    nullable: bool = True,
    default: str | None = None,
    **kw: Any,
) -> ColumnState:
    return ColumnState(name, sql_type, nullable, default, **kw)


@pytest.mark.parametrize(
    ("baseline", "current", "present", "absent", "detail", "summary"),
    [
        pytest.param(
            {},
            {"public.t": {}},
            ["table_added"],
            [],
            {},
            {"tables_added": 1},
            id="a table added",
        ),
        pytest.param(
            {"public.t": {}},
            {},
            ["table_removed"],
            [],
            {},
            {"tables_removed": 1},
            id="a table removed",
        ),
        pytest.param(
            {},
            {},
            [],
            ["table_added"],
            {},
            {"tables_added": 0, "unchanged_tables": 0},
            id="nothing either side",
        ),
        pytest.param(
            None,
            {"public.t": {}},
            ["table_added"],
            [],
            {},
            {},
            id="a first run has no baseline",
        ),
        pytest.param(
            {"public.t": {"columns": {"a": _typed("a", "int")}}},
            {"public.t": {"columns": {"a": _typed("a", "int"), "b": _typed("b", "text")}}},
            ["column_added"],
            [],
            {},
            {"tables_modified": 1},
            id="a modified table counts once",
        ),
        pytest.param(
            {"public.t": {"columns": {"a": _typed("a", "int")}}},
            {"public.t": {"columns": {"b": _typed("b", "text")}}},
            ["column_added", "column_removed"],
            [],
            {},
            {},
            id="a column added and another removed",
        ),
        pytest.param(
            {"public.t": {"columns": {"a": _typed("a", "int")}}},
            {"public.t": {"columns": {"a": _typed("a", "bigint")}}},
            ["column_type_changed"],
            [],
            {"column_type_changed": {"before": "int", "after": "bigint"}},
            {},
            id="a column retyped",
        ),
        pytest.param(
            {"public.t": {"columns": {"a": _typed("a", "int")}}},
            {"public.t": {"columns": {"a": _typed("a", "int", nullable=False)}}},
            ["column_nullable_changed"],
            [],
            {},
            {},
            id="a nullability change",
        ),
        pytest.param(
            {"public.t": {"columns": {"a": _typed("a", "int", default="0")}}},
            {"public.t": {"columns": {"a": _typed("a", "int", default="42")}}},
            ["column_default_changed"],
            [],
            {},
            {},
            id="a default changed",
        ),
        pytest.param(
            {"public.t": {"columns": {"a": _typed("a", "int", default_known=False)}}},
            {"public.t": {"columns": {"a": _typed("a", "int", default="0")}}},
            [],
            ["column_default_changed"],
            {},
            {},
            id="an unknown baseline default suppresses the event",
        ),
        pytest.param(
            {"public.t": {"indexes": {}}},
            {"public.t": {"indexes": {"i": IndexState("i", ("a",), False, "btree")}}},
            ["index_added"],
            [],
            {},
            {},
            id="an index added",
        ),
        pytest.param(
            {"public.t": {"indexes": {"i": IndexState("i", ("a",), False, "btree")}}},
            {"public.t": {"indexes": {}}},
            ["index_removed"],
            [],
            {},
            {},
            id="an index removed",
        ),
        pytest.param(
            {"public.t": {"indexes": {"i": IndexState("i", ("a",), False, "btree")}}},
            {"public.t": {"indexes": {"i": IndexState("i", ("a", "b"), False, "btree")}}},
            ["index_modified"],
            [],
            {"index_modified": {"before.columns": ["a"], "after.columns": ["a", "b"]}},
            {},
            id="an index whose columns changed",
        ),
        pytest.param(
            {"public.t": {"relationships": []}},
            {"public.t": {"relationships": [_fk()]}},
            ["relationship_added"],
            [],
            {"relationship_added": {"on_delete": "CASCADE", "detection": "declared"}},
            {},
            id="a declared relationship added carries its actions",
        ),
        pytest.param(
            {"public.t": {"relationships": [_fk()]}},
            {"public.t": {"relationships": []}},
            ["relationship_removed"],
            [],
            {},
            {},
            id="a relationship removed",
        ),
        pytest.param(
            {"public.t": {"relationships": [_fk("CASCADE")]}},
            {"public.t": {"relationships": [_fk("SET NULL")]}},
            ["relationship_modified"],
            [],
            {"relationship_modified": {"on_delete": {"before": "CASCADE", "after": "SET NULL"}}},
            {},
            id="a relationship whose action changed",
        ),
        pytest.param(
            {"public.t": {"relationships": []}},
            {"public.t": {"relationships": [_guess()]}},
            ["relationship_added"],
            [],
            {
                "relationship_added": {
                    "detection": "inferred",
                    "~on_delete": None,
                    "~on_update": None,
                },
            },
            {},
            id="an inferred edge omits the actions it never had",
        ),
        pytest.param(
            {"public.t": {"relationships": [_guess()]}},
            {
                "public.t": {
                    "relationships": [
                        FkState(
                            source_columns=("collector_id",),
                            target_table="public.collector",
                            target_columns=("collector_id",),
                            on_delete="NO ACTION",
                            on_update="NO ACTION",
                            detection="declared",
                        ),
                    ],
                },
            },
            ["relationship_modified"],
            ["relationship_added"],
            {"relationship_modified": {"on_delete": {"before": None, "after": "NO ACTION"}}},
            {},
            id="an inferred edge becoming declared is one event",
        ),
        pytest.param(
            {"public.t": {"table_comment": "old"}},
            {"public.t": {"table_comment": "new"}},
            ["comment_changed"],
            [],
            {"comment_changed": {"target": "table", "~column": None}},
            {},
            id="a table comment changed",
        ),
        pytest.param(
            {"public.t": {"column_comments": {}}},
            {"public.t": {"column_comments": {"a": "new"}}},
            ["comment_changed"],
            [],
            {"comment_changed": {"target": "column", "column": "a", "before": None}},
            {},
            id="a column comment added",
        ),
    ],
)
def test_a_change_is_reported_as_its_own_kind_with_what_moved(
    baseline: dict[str, dict[str, Any]] | None,
    current: dict[str, dict[str, Any]],
    present: list[str],
    absent: list[str],
    detail: dict[str, dict[str, Any]],
    summary: dict[str, int],
) -> None:
    def states(side: dict[str, dict[str, Any]]) -> dict[str, TableState]:
        return {fqn: _table(fqn, **kwargs) for fqn, kwargs in side.items()}

    diff = _compute(None if baseline is None else states(baseline), states(current))
    kinds = _kinds(diff)

    assert all(kind in kinds for kind in present)
    assert not [kind for kind in absent if kind in kinds]
    assert {k: diff["summary"][k] for k in summary} == summary

    for kind, expected in detail.items():
        change = next(c for c in diff["changes"] if c["kind"] == kind)

        for path, value in expected.items():
            if path.startswith("~"):
                assert path[1:] not in change
            else:
                node: Any = change
                for part in path.split("."):
                    node = node[part]
                assert node == value


@pytest.mark.parametrize(
    ("sql_type", "before", "after", "detail", "omitted"),
    [
        pytest.param(
            "int",
            {"cardinality": 10},
            {"cardinality": 15},
            {"stat": "cardinality", "before": 10, "after": 15, "delta": 5, "delta_pct": 0.5},
            (),
            id="a numeric statistic reports its delta and its share",
        ),
        pytest.param(
            "text",
            {"distribution": "uniform"},
            {"distribution": "imbalanced"},
            {},
            ("delta",),
            id="a non-numeric statistic carries no delta",
        ),
        pytest.param(
            "double",
            {"mean": float("nan")},
            {"mean": 199.0},
            {"stat": "mean", "after": 199.0},
            ("delta", "delta_pct"),
            id="a NaN side omits the delta",
        ),
        pytest.param(
            "double",
            {"mean": float("inf")},
            {"mean": 199.0},
            {"stat": "mean", "after": 199.0},
            ("delta", "delta_pct"),
            id="an infinite side omits the delta",
        ),
        pytest.param(
            "int",
            {"cardinality": 0},
            {"cardinality": 5},
            {"delta": 5},
            ("delta_pct",),
            id="a zero before omits the share",
        ),
        pytest.param(
            "int",
            {"range": {"min": -100}},
            {"range": {"min": -110}},
            {"delta": -10, "delta_pct": -0.1},
            (),
            id="a negative before that fell reports a negative share",
        ),
        pytest.param(
            "int",
            {"range": {"min": -100}},
            {"range": {"min": -90}},
            {"delta": 10, "delta_pct": 0.1},
            (),
            id="a negative before that rose reports a positive share",
        ),
        pytest.param(
            "int",
            {"range": {"min": -50}},
            {"range": {"min": 50}},
            {"delta": 100, "delta_pct": 2.0},
            (),
            id="crossing zero is not clamped",
        ),
    ],
)
def test_a_statistic_change_reports_its_delta_only_where_the_arithmetic_holds(
    sql_type: str,
    before: dict[str, Any],
    after: dict[str, Any],
    detail: dict[str, Any],
    omitted: tuple[str, ...],
) -> None:
    column = ColumnState("a", sql_type, True, None)
    diff = _compute(
        {"public.t": _table(columns={"a": column}, statistics={"a": before})},
        {"public.t": _table(columns={"a": column}, statistics={"a": after})},
    )
    change = next(c for c in diff["changes"] if c["kind"] == "statistic_changed")

    assert {key: change[key] for key in detail} == detail
    assert not [key for key in omitted if key in change]


class TestTheComparedScopeIsTheConfiguredOne:
    """A CLI narrowing filters the baseline; it can never widen what the config covers."""

    @pytest.mark.parametrize(
        ("scope", "kinds"),
        [
            pytest.param(
                DiffSelectors(include=("public.curator",), exclude=(), cli_include=("*",)),
                [],
                id="a-cli-include-cannot-widen-the-config",
            ),
            pytest.param(
                DiffSelectors(include=("*",), exclude=(), cli_include=("public.curator",)),
                [],
                id="a-cli-include-narrows-within-the-config",
            ),
            pytest.param(
                DiffSelectors(include=("*",), exclude=(), cli_exclude=("PUBLIC.HERBARIUM",)),
                [],
                id="an-uppercase-cli-exclude-takes-it-out-of-scope",
            ),
            pytest.param(
                DiffSelectors(include=("*",), exclude=(), cli_include=("PUBLIC.CURATOR",)),
                [],
                id="an-uppercase-cli-include-still-narrows",
            ),
            pytest.param(
                DiffSelectors(include=("*",), exclude=(), cli_include=("*",)),
                ["table_removed"],
                id="a-table-inside-both-scopes-is-still-removed",
            ),
        ],
    )
    def test_a_table_the_scope_leaves_out_is_not_removed(
        self,
        scope: DiffSelectors,
        kinds: list[str],
    ) -> None:
        diff = _compute({"public.herbarium": _table("public.herbarium")}, {}, selectors=scope)

        assert _kinds(diff) == kinds

    def test_the_recorded_scope_is_the_configured_one(self) -> None:
        scope = DiffSelectors(
            include=("public.curator",),
            exclude=("public.batch",),
            cli_include=("*",),
            cli_exclude=("public.other",),
        )
        diff = _compute({}, {}, selectors=scope)

        assert diff["target"]["selectors"] == {
            "include": ["public.curator"],
            "exclude": ["public.batch"],
        }


class TestBaselineProvenance:
    @pytest.mark.parametrize("recorded", [None, "0.1.0"])
    def test_the_baseline_version_is_what_the_print_recorded_never_this_runs_own(
        self,
        recorded: str | None,
    ) -> None:
        """A print recording `generated_at` but no `dbprint_version` must not have this run's own
        version substituted in - that misattributes the baseline to a process that never wrote it.
        """

        diff = _compute({}, {}, baseline_generated_at=GEN_TS, baseline_dbprint_version=recorded)

        assert diff["baseline"]["dbprint_version"] == recorded


_REPLACING = {
    "engine": "ReplacingMergeTree",
    "key": [{"expression": "id", "column": "id"}],
    "one_row_per_key": True,
    "rows": "stored",
}


_A = ColumnState("a", "int", True, None)
_B = ColumnState("b", "int", True, None)
_JOIN_KEY = GrainKeyState(("a", "b"), "measured")
_TRIAL = ("seedbank.germination_trial",)
_READING = ("seedbank.germination_reading",)


@pytest.mark.parametrize(
    ("kind", "before", "after", "detail", "schema_change"),
    [
        pytest.param(
            "table_row_count_changed",
            {"row_count": 100, "row_count_method": "exact"},
            {"row_count": 120, "row_count_method": "exact"},
            {
                "before": 100,
                "after": 120,
                "delta": 20,
                "before_method": "exact",
                "after_method": "exact",
            },
            False,
            id="a row count that grew reports its delta and is no schema change",
        ),
        pytest.param(
            "table_row_count_changed",
            {"row_count": 1_000_000, "row_count_method": "approximate"},
            {"row_count": 1_050_000, "row_count_method": "approximate"},
            {"delta": 50_000, "before_method": "approximate", "after_method": "approximate"},
            False,
            id="two estimates still report their difference, naming the method",
        ),
        pytest.param(
            "table_row_count_changed",
            {"row_count": 100, "row_count_method": "exact", "columns": {"a": _A}},
            {"row_count": 120, "row_count_method": "exact", "columns": {"a": _A, "b": _B}},
            {"delta": 20},
            True,
            id="a row count beside a schema change still reports the schema change",
        ),
        pytest.param(
            "table_row_count_changed",
            {"row_count": 100, "row_count_method": "exact"},
            {"row_count": 100, "row_count_method": "approximate"},
            None,
            False,
            id="an unchanged row count emits nothing whatever the method",
        ),
        pytest.param(
            "table_row_count_changed",
            {"row_count": None, "row_count_method": None},
            {"row_count": 120, "row_count_method": "exact"},
            None,
            False,
            id="an unknown side emits nothing",
        ),
        pytest.param(
            "grain_changed",
            {"grain": TableGrainState(keys=(GrainKeyState(("id",), "declared"),))},
            {
                "grain": TableGrainState(
                    keys=(
                        GrainKeyState(("id",), "declared"),
                        GrainKeyState(("id", "herbarium_id"), "declared"),
                    ),
                ),
            },
            {
                "before": {"keys": [{"columns": ["id"], "detection": "declared"}]},
                "after": {
                    "keys": [
                        {"columns": ["id"], "detection": "declared"},
                        {"columns": ["id", "herbarium_id"], "detection": "declared"},
                    ],
                },
            },
            True,
            id="a declared key change reports both lists",
        ),
        pytest.param(
            "grain_changed",
            {"grain": TableGrainState(keys=(), search_exhausted=True)},
            {"grain": TableGrainState(keys=(_JOIN_KEY,), search_exhausted=True)},
            {},
            True,
            id="a measured entry appearing is reportable",
        ),
        pytest.param(
            "grain_changed",
            {"grain": TableGrainState(keys=(), search_exhausted=False)},
            {"grain": TableGrainState(keys=(), search_exhausted=True)},
            {"after": {"keys": [], "search": {"exhausted": True}}},
            True,
            id="search_exhausted flipping alone is reportable",
        ),
        pytest.param(
            "grain_changed",
            {"grain": TableGrainState(keys=(_JOIN_KEY,))},
            {"grain": TableGrainState(keys=(GrainKeyState(("a", "b"), "declared"),))},
            {
                "before": {"keys": [{"columns": ["a", "b"], "detection": "measured"}]},
                "after": {"keys": [{"columns": ["a", "b"], "detection": "declared"}]},
            },
            True,
            id="a detection change is one event, not a remove then an add",
        ),
        pytest.param(
            "grain_changed",
            {"grain": TableGrainState(keys=(GrainKeyState(("id",), "declared"),))},
            {"grain": TableGrainState(keys=(GrainKeyState(("id",), "declared"),))},
            None,
            False,
            id="an unchanged grain emits nothing",
        ),
        pytest.param(
            "grain_changed",
            {"grain": None},
            {"grain": TableGrainState(keys=(GrainKeyState(("id",), "declared"),))},
            None,
            False,
            id="a baseline predating grain does not read as every key newly added",
        ),
        pytest.param(
            "merging_changed",
            {"merging": merging_from_block(None)},
            {"merging": merging_from_block(_REPLACING)},
            {"before": None, "after": _REPLACING},
            True,
            id="a table recreated on a merging engine reports once",
        ),
        pytest.param(
            "merging_changed",
            {"merging": None},
            {"merging": merging_from_block(_REPLACING)},
            None,
            False,
            id="an unknown merging side emits nothing",
        ),
        pytest.param(
            "physical_layout_changed",
            {"physical_layout": PhysicalLayoutState(mechanism="", keys=())},
            {
                "physical_layout": PhysicalLayoutState(
                    mechanism="cluster",
                    keys=(
                        PhysicalLayoutKeyState(expression="logged_at::date", column="logged_at"),
                    ),
                ),
            },
            {
                "before": None,
                "after": {
                    "mechanism": "cluster",
                    "keys": [{"expression": "logged_at::date", "column": "logged_at"}],
                },
            },
            True,
            id="a genuine gain of a layout is reportable",
        ),
        pytest.param(
            "physical_layout_changed",
            {"physical_layout": PhysicalLayoutState(mechanism="", keys=())},
            {"physical_layout": PhysicalLayoutState(mechanism="", keys=())},
            None,
            False,
            id="an unchanged layout emits nothing",
        ),
        pytest.param(
            "physical_layout_changed",
            {"physical_layout": None},
            {"physical_layout": PhysicalLayoutState(mechanism="", keys=())},
            None,
            False,
            id="an unknown layout side emits nothing",
        ),
        pytest.param(
            "depends_on_changed",
            {"type": "view", "depends_on": _TRIAL},
            {"type": "view", "depends_on": _READING},
            {"before": list(_TRIAL), "after": list(_READING)},
            True,
            id="a redefined view is reportable",
        ),
        pytest.param(
            "depends_on_changed",
            {"type": "view", "depends_on": _TRIAL},
            {"type": "view", "depends_on": _TRIAL},
            None,
            False,
            id="an unchanged dependency list emits nothing",
        ),
        pytest.param(
            "depends_on_changed",
            {"type": "view", "depends_on": None},
            {"type": "view", "depends_on": _TRIAL},
            None,
            False,
            id="a side the catalog could not answer for never reads as a removal",
        ),
        pytest.param(
            "depends_on_changed",
            {"type": "view", "depends_on": None},
            {"type": "view", "depends_on": None},
            None,
            False,
            id="absent on both sides emits nothing",
        ),
    ],
)
def test_a_table_level_block_reports_one_event_counts_the_table_modified_and_is_a_schema_change_only_when_it_moved(
    kind: str,
    before: dict[str, Any],
    after: dict[str, Any],
    detail: dict[str, Any] | None,
    schema_change: bool,
) -> None:
    diff = _compute({"public.t": _table(**before)}, {"public.t": _table(**after)})
    reported = detail is not None

    assert _kinds(diff).count(kind) == int(reported)
    assert diff["summary"]["tables_modified"] == int(reported)
    assert has_schema_changes(diff) is schema_change

    if detail:
        change = next(c for c in diff["changes"] if c["kind"] == kind)

        assert {key: change[key] for key in detail} == detail


class TestValuesRestored:
    """SPEC 2.6.6/2.6.10: `values` is diffable, carries the full list, no `delta`."""

    def test_a_grown_enum_reports_both_full_lists(self) -> None:
        before = _table(
            columns={"a": ColumnState("a", "text", True, None)},
            statistics={"a": {"values": [{"value": "active", "count": 5}]}},
        )
        after = _table(
            columns={"a": ColumnState("a", "text", True, None)},
            statistics={
                "a": {
                    "values": [
                        {"value": "active", "count": 5},
                        {"value": "enterprize", "count": 1},
                    ],
                },
            },
        )
        diff = _compute({"public.t": before}, {"public.t": after})
        change = next(c for c in diff["changes"] if c["kind"] == "statistic_changed")

        assert change["stat"] == "values"
        assert change["before"] == [{"value": "active", "count": 5}]
        assert change["after"] == [
            {"value": "active", "count": 5},
            {"value": "enterprize", "count": 1},
        ]
        assert "delta" not in change
        assert "delta_pct" not in change

    def test_counts_moving_alone_still_reports(self) -> None:
        """Same members, different counts - the SPEC draws no distinction (SPEC 2.6.6)."""

        before = _table(
            columns={"a": ColumnState("a", "text", True, None)},
            statistics={"a": {"values": [{"value": "active", "count": 5}]}},
        )
        after = _table(
            columns={"a": ColumnState("a", "text", True, None)},
            statistics={"a": {"values": [{"value": "active", "count": 9}]}},
        )
        diff = _compute({"public.t": before}, {"public.t": after})

        assert any(
            c["kind"] == "statistic_changed" and c["stat"] == "values" for c in diff["changes"]
        )

    @pytest.mark.parametrize(
        "payload",
        [
            {"values": [{"value": "active", "count": 5}]},
            {"values": [{"value": "[redacted]", "count": 5}], "redacted": "mask"},
        ],
        ids=["plain", "a-stable-redaction-marker"],
    )
    def test_an_unchanged_list_reports_nothing(self, payload: dict[str, Any]) -> None:
        before = _table(
            columns={"a": ColumnState("a", "text", True, None)},
            statistics={"a": dict(payload)},
        )
        after = _table(
            columns={"a": ColumnState("a", "text", True, None)},
            statistics={"a": dict(payload)},
        )
        diff = _compute({"public.t": before}, {"public.t": after})

        assert diff["changes"] == []

    def test_freshness_still_reports_nothing(self) -> None:
        """`values` is compared, `freshness` is not.

        The raw payload is routed through `comparable_columns` - what strips `freshness` in
        production - rather than assigned to `statistics` directly.
        """

        raw_before = {"a": {"freshness": {"classification": "live", "max_age_days": 1}}}
        raw_after = {"a": {"freshness": {"classification": "dormant", "max_age_days": 400}}}
        before = _table(
            columns={"a": ColumnState("a", "temporal", True, None)},
            statistics=comparable_columns(raw_before),
        )
        after = _table(
            columns={"a": ColumnState("a", "temporal", True, None)},
            statistics=comparable_columns(raw_after),
        )
        diff = _compute({"public.t": before}, {"public.t": after})

        assert diff["changes"] == []


class TestLooksLikeEvidenceExclusion:
    """A redrawn sample moves `inferred.sampled`/`inferred.matched` on every run - not drift."""

    def test_a_changed_sample_size_reports_nothing(self) -> None:
        before = _table(
            columns={"a": ColumnState("a", "text", True, None)},
            statistics={"a": {"inferred": {"looks_like": "email", "sampled": 100, "matched": 96}}},
        )
        after = _table(
            columns={"a": ColumnState("a", "text", True, None)},
            statistics={"a": {"inferred": {"looks_like": "email", "sampled": 140, "matched": 133}}},
        )
        diff = _compute({"public.t": before}, {"public.t": after})

        assert [c for c in diff["changes"] if c["kind"] == "statistic_changed"] == []

    def test_the_verdict_itself_still_reports(self) -> None:
        """The control: `inferred.looks_like` is not swept up by the same exclusion."""

        before = _table(
            columns={"a": ColumnState("a", "text", True, None)},
            statistics={"a": {"inferred": {"looks_like": "email", "sampled": 100, "matched": 96}}},
        )
        after = _table(
            columns={"a": ColumnState("a", "text", True, None)},
            statistics={"a": {"inferred": {"looks_like": "url", "sampled": 100, "matched": 97}}},
        )
        diff = _compute({"public.t": before}, {"public.t": after})
        changed = [c for c in diff["changes"] if c["kind"] == "statistic_changed"]

        assert {c["stat"] for c in changed} == {"inferred.looks_like"}

    def test_a_near_miss_share_that_moved_with_the_redraw_reports_nothing(self) -> None:
        """`looks_like_candidate`/`_share` are drawn from the same sample as `sampled`/
        `matched` and move for the identical reason - excluded on the same terms.
        """

        before = _table(
            columns={"a": ColumnState("a", "text", True, None)},
            statistics={
                "a": {
                    "inferred": {
                        "looks_like_candidate": "email",
                        "looks_like_candidate_share": 0.62,
                    },
                },
            },
        )
        after = _table(
            columns={"a": ColumnState("a", "text", True, None)},
            statistics={
                "a": {
                    "inferred": {
                        "looks_like_candidate": "email",
                        "looks_like_candidate_share": 0.58,
                    },
                },
            },
        )
        diff = _compute({"public.t": before}, {"public.t": after})

        assert [c for c in diff["changes"] if c["kind"] == "statistic_changed"] == []


class TestNormalizedCardinalityPresenceGate:
    """A presence gate, not a blanket exclusion: `normalized_cardinality` has no current side
    on a diff-only run (no sketch pass), but both sides are populated on `generate`.
    """

    def test_a_genuine_change_reports_when_both_sides_carry_it(self) -> None:
        before = _table(
            columns={"a": ColumnState("a", "text", True, None)},
            statistics={"a": {"normalized_cardinality": 2}},
        )
        after = _table(
            columns={"a": ColumnState("a", "text", True, None)},
            statistics={"a": {"normalized_cardinality": 1}},
        )
        diff = _compute({"public.t": before}, {"public.t": after})
        change = next(c for c in diff["changes"] if c["kind"] == "statistic_changed")

        assert change["stat"] == "normalized_cardinality"
        assert change["before"] == 2
        assert change["after"] == 1

    @pytest.mark.parametrize(
        ("baseline", "current"),
        [({"normalized_cardinality": 2}, {}), ({}, {})],
        ids=["absent-on-the-current-side", "absent-on-both"],
    )
    def test_absence_on_the_current_side_reports_nothing(
        self,
        baseline: dict[str, Any],
        current: dict[str, Any],
    ) -> None:
        """A diff-only run: the baseline (a prior `generate`) carries it, the live side never
        computes it - absence must not read as the field dropping to nothing.
        """

        before = _table(
            columns={"a": ColumnState("a", "text", True, None)},
            statistics={"a": baseline},
        )
        after = _table(
            columns={"a": ColumnState("a", "text", True, None)},
            statistics={"a": current},
        )
        diff = _compute({"public.t": before}, {"public.t": after})

        assert [c for c in diff["changes"] if c["kind"] == "statistic_changed"] == []


class TestApproximateCardinalityExclusion:
    """A cardinality read from the planner, not counted, must not report false drift."""

    @pytest.mark.parametrize(
        "baseline",
        [
            {"cardinality": 10, "cardinality_method": "exact"},
            {"cardinality": 10},
        ],
        ids=["exact", "a-baseline-predating-the-method"],
    )
    def test_exact_on_both_sides_still_compares(self, baseline: dict[str, Any]) -> None:
        """The exclusion is conditional, not a blanket suppression of the two fields."""

        before = _table(
            columns={"a": ColumnState("a", "int", True, None)},
            statistics={"a": baseline},
        )
        after = _table(
            columns={"a": ColumnState("a", "int", True, None)},
            statistics={"a": {"cardinality": 15, "cardinality_method": "exact"}},
        )
        diff = _compute({"public.t": before}, {"public.t": after})
        stats_changed = {c["stat"] for c in diff["changes"] if c["kind"] == "statistic_changed"}

        assert "cardinality" in stats_changed

    def test_a_gate_flip_reports_exactly_one_event_with_no_phantom(self) -> None:
        """A method flip is real; the value swing it carries with it must not also fire."""

        before = _table(
            columns={"a": ColumnState("a", "int", True, None)},
            statistics={
                "a": {"cardinality": 100, "cardinality_ratio": 0.1, "cardinality_method": "exact"},
            },
        )
        after = _table(
            columns={"a": ColumnState("a", "int", True, None)},
            statistics={
                "a": {
                    "cardinality": 105,
                    "cardinality_ratio": 0.105,
                    "cardinality_method": "approximate",
                },
            },
        )
        diff = _compute({"public.t": before}, {"public.t": after})
        changes = [c for c in diff["changes"] if c["kind"] == "statistic_changed"]

        assert len(changes) == 1
        assert changes[0]["stat"] == "cardinality_method"
        assert changes[0]["before"] == "exact"
        assert changes[0]["after"] == "approximate"
        assert not any(c.get("before") is None or c.get("after") is None for c in changes)

    def test_approximate_suppresses_cardinality_and_ratio_and_no_other_stat(self) -> None:
        before = _table(
            columns={"a": ColumnState("a", "int", True, None)},
            statistics={
                "a": {
                    "cardinality": 900_000,
                    "cardinality_ratio": 0.9,
                    "cardinality_method": "approximate",
                    "null_rate": 0.01,
                },
            },
        )
        after = _table(
            columns={"a": ColumnState("a", "int", True, None)},
            statistics={
                "a": {
                    "cardinality": 905_000,
                    "cardinality_ratio": 0.905,
                    "cardinality_method": "approximate",
                    "null_rate": 0.5,
                },
            },
        )
        diff = _compute({"public.t": before}, {"public.t": after})
        stats_changed = {c["stat"] for c in diff["changes"] if c["kind"] == "statistic_changed"}

        assert stats_changed == {"null_rate"}


class TestPopulationSuppression:
    """A re-scanned table's absolute counts are scan-scale, not data drift (SPEC 2.2.8)."""

    def test_absolute_counts_suppressed_ratios_still_compared(self) -> None:
        before = _table(
            columns={"a": ColumnState("a", "int", True, None)},
            statistics={
                "a": {
                    "cardinality": 100,
                    "null_count": 5,
                    "null_rate": 0.05,
                    "cardinality_ratio": 0.1,
                },
            },
            scoped=True,
        )
        after = _table(
            columns={"a": ColumnState("a", "int", True, None)},
            statistics={
                "a": {
                    "cardinality": 900,
                    "null_count": 40,
                    "null_rate": 0.3,
                    "cardinality_ratio": 0.5,
                },
            },
            scoped=True,
        )
        diff = _compute({"public.t": before}, {"public.t": after})
        stats_changed = {c["stat"] for c in diff["changes"] if c["kind"] == "statistic_changed"}

        assert stats_changed == {"null_rate", "cardinality_ratio"}

    @pytest.mark.parametrize(
        ("sql_type", "before_stats", "after_stats"),
        [
            pytest.param(
                "text",
                {"values": [{"value": "x", "count": 5}]},
                {"values": [{"value": "y", "count": 900}]},
                id="values",
            ),
            pytest.param(
                "json",
                {"parts": {".k": {"occurrences": 10, "null_rate": 0.0}}},
                {"parts": {".k": {"occurrences": 900, "null_rate": 0.0}}},
                id="a-parts-occurrences",
            ),
            pytest.param(
                "int",
                {
                    "sum": 1000,
                    "zero_count": 10,
                    "negative_count": 5,
                    "empty_count": 2,
                    "quantized_count": 900,
                    "normalized_cardinality": 800,
                },
                {
                    "sum": 1100,
                    "zero_count": 11,
                    "negative_count": 6,
                    "empty_count": 3,
                    "quantized_count": 990,
                    "normalized_cardinality": 880,
                },
                id="the-six-scale-dependent-counts",
            ),
            pytest.param(
                "int",
                {"rows_scanned": 10_000, "null_rate": 0.1},
                {"rows_scanned": 12_500, "null_rate": 0.1},
                id="the-scanned-set-marker-describes-the-read-not-the-data",
            ),
        ],
    )
    def test_a_scale_dependent_field_is_suppressed_under_scope(
        self,
        sql_type: str,
        before_stats: dict[str, Any],
        after_stats: dict[str, Any],
    ) -> None:
        """A re-scanned table's own growth must not read as drift: `values` is compared, and the
        count fields scale with `rows_scanned` exactly as `null_count` does (SPEC 2.2.8).
        """

        before = _table(
            columns={"a": ColumnState("a", sql_type, True, None)},
            statistics={"a": before_stats},
            scoped=True,
        )
        after = _table(
            columns={"a": ColumnState("a", sql_type, True, None)},
            statistics={"a": after_stats},
            scoped=True,
        )
        diff = _compute({"public.t": before}, {"public.t": after})

        assert diff["changes"] == []

    @pytest.mark.parametrize(
        ("field", "before_value", "after_value"),
        [("cardinality", 100, 900), ("zero_count", 10, 900)],
    )
    def test_unscoped_both_sides_is_unaffected(
        self,
        field: str,
        before_value: int,
        after_value: int,
    ) -> None:
        before = _table(
            columns={"a": ColumnState("a", "int", True, None)},
            statistics={"a": {field: before_value}},
        )
        after = _table(
            columns={"a": ColumnState("a", "int", True, None)},
            statistics={"a": {field: after_value}},
        )
        diff = _compute({"public.t": before}, {"public.t": after})
        stats_changed = {c["stat"] for c in diff["changes"] if c["kind"] == "statistic_changed"}

        assert stats_changed == {field}

    def test_either_side_scoped_suppresses(self) -> None:
        """A table becoming scoped, or ceasing to be, is still a population change either way."""

        scoped = _table(
            columns={"a": ColumnState("a", "int", True, None)},
            statistics={"a": {"cardinality": 100}},
            scoped=True,
        )
        unscoped = _table(
            columns={"a": ColumnState("a", "int", True, None)},
            statistics={"a": {"cardinality": 900}},
        )
        became_scoped = _compute({"public.t": unscoped}, {"public.t": scoped})
        stopped_scoped = _compute({"public.t": scoped}, {"public.t": unscoped})

        assert became_scoped["changes"] == []
        assert stopped_scoped["changes"] == []

    def test_a_scoped_table_with_no_events_is_unevaluated_not_unchanged(self) -> None:
        """Suppressed absolute counts mean the diff does not know, not that nothing moved."""

        state = _table(
            columns={"a": ColumnState("a", "int", True, None)},
            statistics={"a": {"cardinality": 100, "cardinality_ratio": 0.1}},
            scoped=True,
        )
        diff = _compute({"public.t": state}, {"public.t": state})

        assert diff["changes"] == []
        assert diff["summary"]["unevaluated_tables"] == 1
        assert diff["summary"]["unchanged_tables"] == 0

    def test_statistics_drifted_counts_emitted_events_only(self) -> None:
        before = _table(
            fqn="a.scoped",
            columns={"a": ColumnState("a", "int", True, None)},
            statistics={"a": {"cardinality": 100, "null_rate": 0.1}},
            scoped=True,
        )
        after = _table(
            fqn="a.scoped",
            columns={"a": ColumnState("a", "int", True, None)},
            statistics={"a": {"cardinality": 900, "null_rate": 0.4}},
            scoped=True,
        )
        diff = _compute({"a.scoped": before}, {"a.scoped": after})

        assert diff["summary"]["statistics_drifted"] == 1

    @pytest.mark.parametrize(
        ("baseline", "current"),
        [
            pytest.param(
                {"cardinality": 900, "null_count": 4},
                {"null_count": 4, "unmeasured": ["cardinality"]},
                id="a-field-the-current-side-names-unmeasured",
            ),
            pytest.param(
                {"cardinality_ratio": 1.0, "inferred": {"candidate_key": True}},
                {"unmeasured": ["cardinality_ratio"]},
                id="a-verdict-whose-input-went-unmeasured",
            ),
            pytest.param(
                {"null_count": 4, "unmeasured": ["cardinality"]},
                {"cardinality": 900, "null_count": 4},
                id="the-marker-lifted-between-two-runs",
            ),
        ],
    )
    def test_an_unmeasured_field_is_never_compared_nor_is_its_marker(
        self,
        baseline: dict[str, Any],
        current: dict[str, Any],
    ) -> None:
        """SPEC 2.2.4: the baseline is hydrated from an artifact, so only its own marker tells a
        failed read from a value that really moved - and a marker lifted between runs is not
        drift about the column (SPEC 7.2 for a verdict read without its input).
        """

        before = _table(
            columns={"a": ColumnState("a", "int", True, None)},
            statistics=comparable_columns({"a": baseline}),
        )
        after = _table(
            columns={"a": ColumnState("a", "int", True, None)},
            statistics=comparable_columns({"a": current}),
        )
        diff = _compute({"public.t": before}, {"public.t": after})

        assert diff["changes"] == []

    def test_mean_and_length_are_not_swept_up_by_the_same_suppression(self) -> None:
        """The control: `mean` is normalised (like `null_rate`) and `length` is scale-free
        (SPEC 2.2.4) - neither belongs in the scale-dependent set, and both keep comparing.
        """

        before = _table(
            columns={"a": ColumnState("a", "int", True, None)},
            statistics={"a": {"mean": 42.5, "length": {"min": 1, "max": 10}}},
            scoped=True,
        )
        after = _table(
            columns={"a": ColumnState("a", "int", True, None)},
            statistics={"a": {"mean": 50.1, "length": {"min": 1, "max": 12}}},
            scoped=True,
        )
        diff = _compute({"public.t": before}, {"public.t": after})
        stats_changed = {c["stat"] for c in diff["changes"] if c["kind"] == "statistic_changed"}

        assert stats_changed == {"mean", "length.max"}


class TestASecretLiteralIsNeverCompared:
    @staticmethod
    def _changes(before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, Any]]:
        sides = [
            _table(
                columns={"ref": ColumnState("ref", "text", True, None)},
                statistics={"ref": payload},
            )
            for payload in (before, after)
        ]

        return _compute({"public.t": sides[0]}, {"public.t": sides[1]})["changes"]

    @pytest.mark.parametrize("secret_side", ["before", "after"])
    @pytest.mark.parametrize(
        ("field", "plain", "secret"),
        [
            ("values", [{"value": "acct-1", "count": 5}], [{"value": "{key}", "count": 5}]),
            ("range", {"min": "aaa", "max": "zzz"}, {"min": "aaa", "max": "{key}"}),
            ("percentiles", {"p50": "aaa"}, {"p50": "{key}"}),
        ],
    )
    def test_no_literal_event_is_emitted_where_either_side_holds_a_secret(
        self,
        secret_side: str,
        field: str,
        plain: Any,
        secret: Any,
    ) -> None:
        key = FORMATS["sk_live"]()
        keyed = json.loads(json.dumps(secret).replace("{key}", key))
        sides = {
            "before": {field: plain, "null_count": 1},
            "after": {field: plain, "null_count": 2},
        }
        sides[secret_side][field] = keyed
        changes = self._changes(sides["before"], sides["after"])

        assert {c["stat"].split(".")[0] for c in changes} == {"null_count"}
        assert key not in repr(changes)

    def test_ordinary_literals_still_compare(self) -> None:
        changes = self._changes(
            {"values": [{"value": "acct-1", "count": 5}]},
            {"values": [{"value": "acct-2", "count": 5}]},
        )

        assert {c["stat"] for c in changes} == {"values"}

    def test_a_part_holding_a_secret_is_held_to_the_same_rule(self) -> None:
        key = FORMATS["ghp"]()
        changes = self._changes(
            {"parts": {".ref": {"values": [{"value": key, "count": 5}], "null_count": 1}}},
            {"parts": {".ref": {"values": [{"value": "acct-2", "count": 5}], "null_count": 2}}},
        )

        assert {(c["part"], c["stat"]) for c in changes} == {(".ref", "null_count")}
        assert key not in repr(changes)


class TestRedactedValueSuppression:
    """A `redacted` marker on either side withholds that column's cell values (SPEC 2.6.6)."""

    @staticmethod
    def _sides(before_payload: dict[str, Any], after_payload: dict[str, Any]) -> dict[str, Any]:
        before = _table(
            columns={"email": ColumnState("email", "text", True, None)},
            statistics={"email": before_payload},
        )
        after = _table(
            columns={"email": ColumnState("email", "text", True, None)},
            statistics={"email": after_payload},
        )

        return _compute({"public.t": before}, {"public.t": after})

    def test_the_literal_a_marker_withholds_never_reaches_an_event(self) -> None:
        """The leak this gate exists for: a baseline written unredacted still holds the literal."""

        diff = self._sides(
            {
                "values": [{"value": "collector@example.invalid", "count": 5}],
                "range": {"min": "aaa", "max": "zzz"},
                "percentiles": {"p50": "mmm"},
                "mean": 12.0,
                "sum": 60.0,
                "length": {"min": 3, "max": 3, "avg": 3.0, "p95": 3.0},
            },
            {
                "values": [{"value": "[redacted]", "count": 5}],
                "range": {"min": "[redacted]", "max": "[redacted]"},
                "percentiles": {"p50": "[redacted]"},
                "redacted": "mask",
            },
        )
        stats_changed = {c["stat"] for c in diff["changes"] if c["kind"] == "statistic_changed"}

        assert stats_changed == {"redacted"}
        assert "collector@example.invalid" not in repr(diff)

    def test_a_baseline_count_the_marker_now_withholds_does_not_report(self) -> None:
        """An older print carries `zero_count` beside a marker; comparing it republishes it."""

        diff = self._sides(
            {"zero_count": 50, "empty_count": 3, "normalized_cardinality": 40, "redacted": "mask"},
            {"zero_count": 10, "redacted": "mask"},
        )
        stats_changed = {c["stat"] for c in diff["changes"] if c["kind"] == "statistic_changed"}

        assert stats_changed == set()

    def test_the_marker_change_itself_still_reports(self) -> None:
        """It names a primitive, not a value - and it is why the rest of the column went quiet."""

        diff = self._sides(
            {"values": [{"value": "collector@example.invalid", "count": 5}]},
            {"values": [{"value": "[redacted]", "count": 5}], "redacted": "mask"},
        )
        marker = [c for c in diff["changes"] if c["stat"] == "redacted"]

        assert [(c["before"], c["after"]) for c in marker] == [(None, "mask")]

    def test_counts_and_ratios_still_compare(self) -> None:
        """SPEC 2.2.9 leaves every measurement unaffected; only the literals are withheld."""

        diff = self._sides(
            {"null_count": 5, "cardinality": 100, "redacted": "mask", "mean": 12.0},
            {"null_count": 9, "cardinality": 140, "redacted": "mask", "mean": 30.0},
        )
        stats_changed = {c["stat"] for c in diff["changes"] if c["kind"] == "statistic_changed"}

        assert stats_changed == {"null_count", "cardinality"}

    def test_a_marker_on_the_baseline_alone_holds_the_gate(self) -> None:
        """Removing the rule points the same leak the other way."""

        diff = self._sides(
            {"values": [{"value": "[redacted]", "count": 5}], "redacted": "mask"},
            {"values": [{"value": "collector@example.invalid", "count": 5}]},
        )
        stats_changed = {c["stat"] for c in diff["changes"] if c["kind"] == "statistic_changed"}

        assert stats_changed == {"redacted"}
        assert "collector@example.invalid" not in repr(diff)

    def test_an_unmarked_column_compares_as_before(self) -> None:
        """The control: the gate is marker-conditional, not blanket."""

        diff = self._sides(
            {"values": [{"value": "one", "count": 5}], "mean": 12.0},
            {"values": [{"value": "two", "count": 5}], "mean": 30.0},
        )
        stats_changed = {c["stat"] for c in diff["changes"] if c["kind"] == "statistic_changed"}

        assert stats_changed == {"values", "mean"}


class TestCatalogOnlySuppression:
    """A table nothing was queried for has no measurement to compare (SPEC 2.2.15)."""

    def test_either_side_catalog_only_suppresses_every_event_including_the_row_count(self) -> None:
        """`row_count` is absent under catalog_only (SPEC 2.2.15) - a stated fact, not a delta."""

        queried = _table(
            columns={"a": ColumnState("a", "int", True, None)},
            statistics={"a": {"cardinality": 100}},
            row_count=1000,
            row_count_method="exact",
        )
        marked = _table(
            columns={"a": ColumnState("a", "int", True, None)},
            statistics={},
            catalog_only=True,
        )
        became_catalog_only = _compute({"public.t": queried}, {"public.t": marked})
        stopped_being_catalog_only = _compute({"public.t": marked}, {"public.t": queried})

        assert became_catalog_only["changes"] == []
        assert stopped_being_catalog_only["changes"] == []

    def test_a_catalog_only_table_with_no_events_is_unevaluated_not_unchanged(self) -> None:
        """Suppressed statistics mean the diff does not know, not that nothing moved."""

        state = _table(
            columns={"a": ColumnState("a", "int", True, None)},
            statistics={},
            catalog_only=True,
        )
        diff = _compute({"public.t": state}, {"public.t": state})

        assert diff["changes"] == []
        assert diff["summary"]["unevaluated_tables"] == 1
        assert diff["summary"]["unchanged_tables"] == 0


class TestComparableColumns:
    """The projection both sides pass through decides which fields can fire an event."""

    @pytest.mark.parametrize(
        ("raw", "projected"),
        [
            pytest.param(
                {"a": {"cardinality": 3, "values": [{"value": "x", "count": 1}]}},
                {"a": {"cardinality": 3, "values": [{"value": "x", "count": 1}]}},
                id="a-value-list-is-compared",
            ),
            pytest.param(
                {
                    "a": {
                        "cardinality": 3,
                        "freshness": {"classification": "live", "max_age_days": 1},
                    },
                },
                {"a": {"cardinality": 3}},
                id="freshness-is-not-compared",
            ),
            pytest.param(
                {"a": {"inferred": {"looks_like": "email"}, "redacted": "hash"}},
                {"a": {"inferred": {"looks_like": "email"}, "redacted": "hash"}},
                id="a-shape-claim-and-a-redaction-marker-are-compared",
            ),
            pytest.param(
                {"a": "corrupted", "b": {"cardinality": 1}},
                {"b": {"cardinality": 1}},
                id="a-column-that-is-not-a-mapping-is-dropped",
            ),
            pytest.param(
                {"a": {"cardinality": 3, "unmeasured": ["distribution"]}},
                {"a": {"cardinality": 3, "unmeasured": ["distribution"]}},
                id="the-unmeasured-marker-survives-for-the-gate-that-reads-it",
            ),
        ],
    )
    def test_the_projection_keeps_what_can_fire_an_event(
        self,
        raw: dict[str, Any],
        projected: dict[str, Any],
    ) -> None:
        """statistics.yaml is a file a hand can edit, and a bad column must not diff."""

        assert comparable_columns(raw) == projected


class TestUnchangedTablesCount:
    def test_two_tables_one_unchanged_one_modified(self) -> None:
        before = {
            "a.b": _table(fqn="a.b", columns={"x": ColumnState("x", "int", True, None)}),
            "a.c": _table(fqn="a.c", columns={"y": ColumnState("y", "int", True, None)}),
        }
        after = {
            "a.b": _table(fqn="a.b", columns={"x": ColumnState("x", "int", True, None)}),
            "a.c": _table(fqn="a.c", columns={"y": ColumnState("y", "bigint", True, None)}),
        }
        diff = _compute(before, after)
        assert diff["summary"]["unchanged_tables"] == 1
        assert diff["summary"]["tables_modified"] == 1


def _view_baseline(fqn: str) -> TableState:
    """A plain view as `baseline.py` hydrates one: no `statistics.yaml` to read (SPEC 1.4)."""

    return TableState(fqn=fqn, type="view", relationships=[])


def _view_current(fqn: str, relationships: list[FkState] | None = None) -> TableState:
    """A plain view as the orchestrator builds one: columns, but an empty statistics payload."""

    return TableState(
        fqn=fqn,
        type="view",
        columns={"x": ColumnState("x", "int", True, None)},
        relationships=relationships if relationships is not None else [],
        indexes={},
        column_comments={},
        statistics={},
        table_comment_known=True,
    )


class TestUnevaluatedTables:
    """An object the diff had no basis to compare is counted apart from one it compared."""

    def test_a_view_is_counted_unevaluated_with_no_change_events(self) -> None:
        """v1 defines no DDL comparison, so a view lands in that counter whatever its body."""

        diff = _compute({"a.v": _view_baseline("a.v")}, {"a.v": _view_current("a.v")})

        assert diff["changes"] == []
        assert diff["summary"]["unevaluated_tables"] == 1
        assert diff["summary"]["unchanged_tables"] == 0

    def test_a_materialized_view_is_compared_like_a_table(self) -> None:
        """It carries `statistics.yaml`, so the gate is the artifact and never `type`."""

        matview = _table(fqn="a.mv")
        matview.type = "matview"
        diff = _compute({"a.mv": matview}, {"a.mv": matview})

        assert diff["summary"]["unchanged_tables"] == 1
        assert diff["summary"]["unevaluated_tables"] == 0

    def test_a_view_that_emitted_an_event_is_modified_rather_than_unevaluated(self) -> None:
        """Something was compared and it moved; only silence means no basis to compare."""

        edge = FkState(("x",), "a.t", ("id",), "NO ACTION", "NO ACTION")
        diff = _compute(
            {"a.v": _view_baseline("a.v")},
            {"a.v": _view_current("a.v", relationships=[edge])},
        )

        assert diff["summary"]["tables_modified"] == 1
        assert diff["summary"]["unevaluated_tables"] == 0

    def test_a_view_queried_on_both_sides_is_compared_like_a_table(self) -> None:
        """Comparability follows the artifact, so a view read through counts as a table does."""

        before = _table(
            fqn="a.v",
            columns={"x": ColumnState("x", "int", True, None)},
            statistics={"x": {"cardinality": 10}},
        )
        after = _table(
            fqn="a.v",
            columns={"x": ColumnState("x", "int", True, None)},
            statistics={"x": {"cardinality": 15}},
        )
        before.type = after.type = "view"
        diff = _compute({"a.v": before}, {"a.v": after})

        assert "statistic_changed" in _kinds(diff)
        assert diff["summary"]["tables_modified"] == 1
        assert diff["summary"]["unevaluated_tables"] == 0

    @pytest.mark.parametrize(
        ("carried", "unevaluated", "unchanged"),
        [(frozenset({"a.t"}), 1, 0), (frozenset(), 0, 1)],
        ids=["carried-forward", "re-read"],
    )
    def test_equality_is_evidence_only_when_the_run_actually_looked(
        self,
        carried: frozenset[str],
        unevaluated: int,
        unchanged: int,
    ) -> None:
        """A carried table's current state IS its baseline state, so equality is arithmetic."""

        state = _table(fqn="a.t")
        diff = _compute({"a.t": state}, {"a.t": state}, carried=carried)

        assert diff["summary"]["unevaluated_tables"] == unevaluated
        assert diff["summary"]["unchanged_tables"] == unchanged

    def test_the_four_counters_partition_the_scanned_set(self) -> None:
        """SPEC 2.6.4's identity, over one of each population plus an addition."""

        column = {"c": ColumnState("c", "int", True, None)}
        drifted = _table(fqn="a.drift", columns=column, statistics={"c": {"cardinality": 2}})
        before = {
            "a.same": _table(fqn="a.same"),
            "a.drift": _table(fqn="a.drift", columns=column, statistics={"c": {"cardinality": 1}}),
            "a.v": _view_baseline("a.v"),
            "a.carried": _table(fqn="a.carried"),
        }
        after = {
            "a.same": _table(fqn="a.same"),
            "a.drift": drifted,
            "a.v": _view_current("a.v"),
            "a.carried": before["a.carried"],
            "a.new": _table(fqn="a.new"),
        }
        diff = _compute(before, after, carried=frozenset({"a.carried"}))
        summary = diff["summary"]
        total = (
            summary["tables_modified"]
            + summary["unchanged_tables"]
            + summary["unevaluated_tables"]
            + summary["tables_added"]
        )

        assert (summary["tables_modified"], summary["unchanged_tables"]) == (1, 1)
        assert (summary["unevaluated_tables"], summary["tables_added"]) == (2, 1)
        assert total == diff["target"]["tables_scanned"]


class TestSelectorScoping:
    """The caller pre-narrows `current` to the selector scope, so `compute` must apply the
    same scope to the baseline or out-of-scope tables surface as table_removed (SPEC 2.6.8).
    """

    def test_out_of_scope_baseline_not_removed(self) -> None:
        baseline = {fqn: _table(fqn=fqn) for fqn in ("a.a", "a.b", "a.c")}
        current = {"a.a": _table(fqn="a.a")}  # caller narrowed to a.a
        diff = _compute(baseline, current, selectors=DiffSelectors(include=("a.a",), exclude=()))
        assert diff["changes"] == []
        assert "table_removed" not in _kinds(diff)

    def test_in_scope_addition_only(self) -> None:
        baseline = {"a.a": _table(fqn="a.a")}
        current = {"a.b": _table(fqn="a.b")}  # caller narrowed to a.b; a.a out of scope
        diff = _compute(baseline, current, selectors=DiffSelectors(include=("a.b",), exclude=()))
        kinds = _kinds(diff)
        assert "table_added" in kinds
        assert "table_removed" not in kinds  # a.a out of scope -> baseline filtered

    def test_genuine_removal_in_scope(self) -> None:
        baseline = {"a.a": _table(fqn="a.a"), "a.b": _table(fqn="a.b")}
        current: dict[str, TableState] = {}  # a.a gone from live; --include a.b narrows it out too
        diff = _compute(baseline, current, selectors=DiffSelectors(include=("a.b",), exclude=()))
        removed = [c["table"] for c in diff["changes"] if c["kind"] == "table_removed"]
        assert removed == ["a.b"]
        assert "table_added" not in _kinds(diff)

    def test_exclude_unions_to_filter_baseline(self) -> None:
        baseline = {"a.a": _table(fqn="a.a"), "a.b": _table(fqn="a.b")}
        current = {"a.a": _table(fqn="a.a")}  # caller narrowed via --exclude a.b
        diff = _compute(
            baseline,
            current,
            selectors=DiffSelectors(include=("*",), exclude=("a.b",)),
        )
        assert diff["changes"] == []
        assert "table_removed" not in _kinds(diff)


_COLUMN_SAMPLES: dict[str, tuple[Any, Any]] = {
    "sql_type": ("integer", "bigint"),
    "nullable": (False, True),
    "physical_name": (None, "C"),
    "collation": ("en_US", "C"),
    "physical_layout_key": (True, False),
    "derived_from": (
        [{"table": "public.a", "column": "x"}],
        [{"table": "public.b", "column": "x"}],
    ),
    "classification": ("numeric", "categorical"),
    "null_count": (1, 2),
    "null_rate": (0.1, 0.2),
    "cardinality": (10, 11),
    "cardinality_ratio": (0.5, 0.6),
    "cardinality_method": ("exact", "exact_fallback"),
    "values": ([{"value": "a", "count": 1}], [{"value": "b", "count": 1}]),
    "values_coverage": (0.5, 0.6),
    "values_coverage_method": ("measured", "bounded"),
    "distribution": ("uniform", "long_tail"),
    "frequencies": ({"top": 3}, {"top": 4}),
    "range": ({"min": 1}, {"min": 2}),
    "percentiles": ({"p50": 1}, {"p50": 2}),
    "mean": (1.5, 2.5),
    "sum": (3, 4),
    "zero_count": (0, 1),
    "negative_count": (0, 1),
    "non_finite_count": (0, 1),
    "empty_count": (0, 1),
    "quantized_count": (0, 1),
    "length": ({"max": 3}, {"max": 4}),
    "populated": ({"from": "2024-01-01"}, {"from": "2024-02-01"}),
    "normalized_cardinality": (5, 6),
    "unrepresentable": (["min"], ["max"]),
    "redacted": (None, "mask"),
    "inferred": ({"looks_like": "email"}, {"looks_like": "phone"}),
    "inferred.sampled": ({"sampled": 10}, {"sampled": 20}),
    "inferred.matched": ({"matched": 10}, {"matched": 20}),
    "inferred.looks_like_candidate": ({"looks_like_candidate": "a"}, {"looks_like_candidate": "b"}),
    "inferred.looks_like_candidate_share": (
        {"looks_like_candidate_share": 0.5},
        {"looks_like_candidate_share": 0.6},
    ),
    "rows_scanned": (10, 20),
    "unmeasured": ([], ["mean"]),
    "freshness": ({"max_age_days": 1}, {"max_age_days": 2}),
    "sketch": ({"values": "a"}, {"values": "b"}),
    "geometry": ({"empty_count": 0}, {"empty_count": 1}),
    "extent": ({"min_x": 1.0}, {"min_x": 2.0}),
    "dimension": ({"min": 768, "max": 768}, {"min": 1024, "max": 1024}),
    "norm": ({"min": 0.99, "max": 1.01}, {"min": 0.5, "max": 2.0}),
    "parts": (
        {".status": {"classification": "categorical"}},
        {".status": {"classification": "text"}},
    ),
    "parts_found": (3, 4),
    "size": ({"max": 3}, {"max": 4}),
    "occurrences": (10, 11),
    "types": ({"OBJECT": 3}, {"OBJECT": 2, "ARRAY": 1}),
}
_SHAPE_COLUMN_FIELDS = {"sql_type", "nullable", "physical_name", "collation"}


def _column_pair(field: str) -> tuple[TableState, TableState]:
    before_value, after_value = _COLUMN_SAMPLES[field]
    key = field.split(".", maxsplit=1)[0]
    sides = []

    for value in (before_value, after_value):
        column = ColumnState(name="c", sql_type="integer", nullable=False, default=None)
        payload: dict[str, Any] = {}

        if field in _SHAPE_COLUMN_FIELDS:
            column = dataclasses.replace(column, **{field: value})
        elif value is not None:
            payload[key] = value

        sides.append(
            _table(
                columns={"c": column},
                statistics=diff_module.comparable_columns({"c": payload}),
            ),
        )

    return sides[0], sides[1]


# A column field is a shape change, a data change, or not compared at all (SPEC 2.6.1).
_SHAPE_KIND = {
    "collation": "column_collation_changed",
    "nullable": "column_nullable_changed",
    "physical_name": "column_physical_name_changed",
    "sql_type": "column_type_changed",
}
_NOT_COMPARED = frozenset(
    {
        "derived_from",
        "freshness",
        "inferred.looks_like_candidate",
        "inferred.looks_like_candidate_share",
        "inferred.matched",
        "inferred.sampled",
        "physical_layout_key",
        "rows_scanned",
        "sketch",
        "unmeasured",
    },
)


class TestEveryColumnFieldReportsInItsDeclaredFamily:
    """A field differing alone reports its mapped kind, and nothing when it is not compared."""

    def test_the_samples_cover_every_column_rule(self) -> None:
        mapped = {
            path.removeprefix("columns.*.")
            for artifact, path in drift.FIELD_RULES
            if artifact == "statistics" and path.startswith("columns.*.")
        }

        assert set(_COLUMN_SAMPLES) == mapped

    @pytest.mark.parametrize("field", sorted(_COLUMN_SAMPLES))
    def test_one_field_differing(self, field: str) -> None:
        before, after = _column_pair(field)
        diff = _compute({"public.t": before}, {"public.t": after})

        if field in _SHAPE_KIND:
            assert _kinds(diff) == [_SHAPE_KIND[field]]
            assert diff_module.has_schema_changes(diff)
        elif field in _NOT_COMPARED:
            assert _kinds(diff) == []
        else:
            assert set(_kinds(diff)) == {"statistic_changed"}
            assert not diff_module.has_schema_changes(diff)


class TestTableTypeAndCollation:
    def test_a_type_change_is_a_shape_change_counted_as_modified(self) -> None:
        diff = _compute({"public.t": _table(type="table")}, {"public.t": _table(type="view")})

        assert diff["changes"] == [
            {"kind": "table_type_changed", "table": "public.t", "before": "table", "after": "view"},
        ]
        assert diff["summary"]["tables_modified"] == 1
        assert diff_module.has_schema_changes(diff)

    def test_rows_moving_to_another_system_is_a_shape_change_counted_as_modified(self) -> None:
        diff = _compute({"public.t": _table(external=False)}, {"public.t": _table(external=True)})

        assert diff["changes"] == [
            {"kind": "external_changed", "table": "public.t", "before": False, "after": True},
        ]
        assert diff["summary"]["tables_modified"] == 1
        assert diff_module.has_schema_changes(diff)

    def test_a_side_without_statistics_compares_no_external(self) -> None:
        diff = _compute({"public.t": _table(external=None)}, {"public.t": _table(external=True)})

        assert _kinds(diff) == []

    def test_an_unknown_baseline_type_compares_nothing(self) -> None:
        diff = _compute({"public.t": _table(type=None)}, {"public.t": _table(type="view")})

        assert _kinds(diff) == []

    def test_a_default_collation_move_alone_reports_nothing(self) -> None:
        implicit = ColumnState(name="c", sql_type="text", nullable=True, default=None)
        explicit = dataclasses.replace(implicit, collation="X")
        before = _table(columns={"c": implicit}, default_collation="X")
        after = _table(columns={"c": explicit}, default_collation="Y")

        assert _kinds(_compute({"public.t": before}, {"public.t": after})) == []

    def test_catalog_facts_compare_on_a_catalog_only_side(self) -> None:
        before = _table(
            columns={"c": ColumnState(name="c", sql_type="text", nullable=True, default=None)},
            catalog_only=True,
        )
        after = _table(
            columns={
                "c": ColumnState(
                    name="c",
                    sql_type="text",
                    nullable=True,
                    default=None,
                    physical_name="C",
                ),
            },
            catalog_only=True,
        )

        assert _kinds(_compute({"public.t": before}, {"public.t": after})) == [
            "column_physical_name_changed",
        ]


_INTEGER_KEY = {
    "classification": "foreign_key_candidate",
    "null_count": 0,
    "cardinality": 400,
    "values": [{"value": 7, "count": 5}],
    "values_coverage": 0.0025,
}
_INTEGER_NUMERIC = {
    "classification": "numeric",
    "null_count": 0,
    "cardinality": 400,
    "range": {"min": 1, "max": 400},
    "percentiles": {"p25": 100, "p50": 200, "p75": 300},
    "mean": 200.5,
    "sum": 401000,
    "zero_count": 0,
    "negative_count": 0,
    "quantized_count": 2000,
}


class TestASwitchFlipIsNotDrift:
    """SPEC 2.6.10: a field either side's `disabled` covers, or that the switch re-derived,
    produces no event.
    """

    def _events(self, before: dict, after: dict, disabled: frozenset[str]) -> list[dict]:
        off = frozenset(f for name in disabled for f in diff_module.COLUMN_FIELDS_OF.get(name, ()))

        return diff_module._diff_one_column_stats("t", "c", before, after, scoped=False, off=off)

    def test_looks_like_off_hides_the_name_only_sensitivity_and_a_prose_columns_values(
        self,
    ) -> None:
        before = {
            "classification": "text",
            "inferred": {"looks_like": "prose", "sensitivity": "contact"},
            "null_count": 0,
        }
        after = {
            "classification": "text",
            "inferred": {"sensitivity": "personal_name"},
            "values": [{"value": "a", "count": 2}],
            "values_coverage": 0.5,
            "null_count": 0,
        }

        assert self._events(before, after, frozenset({"looks_like"})) == []
        assert self._events(before, after, frozenset())

    def test_parts_off_hides_a_column_it_reclassified(self) -> None:
        before = {"classification": "composite", "cardinality": 4, "null_count": 0}
        after = {"classification": "unsupported", "null_count": 1}

        assert self._events(before, after, frozenset({"parts"})) == []
        assert self._events(before, after, frozenset())

    def _flipped(self, before: dict, after: dict, flipped: frozenset[str]) -> list[dict]:
        cols = {"c": ColumnState("c", "integer", True, None)}

        return diff_module._diff_statistics(
            "t",
            {"c": before},
            {"c": after},
            cols,
            cols,
            scoped=False,
            disabled=flipped,
            flipped=flipped,
        )

    def test_an_inference_flip_reclassifying_an_integer_key_reports_nothing(self) -> None:
        flip = frozenset({"relationships.infer"})

        assert self._flipped(_INTEGER_KEY, _INTEGER_NUMERIC, flip) == []
        assert self._flipped(_INTEGER_NUMERIC, _INTEGER_KEY, flip) == []

    def test_an_inference_flip_reclassifying_a_string_key_reports_nothing(self) -> None:
        before = {"classification": "foreign_key_candidate", "null_count": 0, "cardinality": 400}
        after = {**before, "classification": "text", "empty_count": 0}

        assert self._flipped(before, after, frozenset({"relationships.infer"})) == []

    def test_a_real_change_in_the_flip_run_still_reports(self) -> None:
        after = {**_INTEGER_NUMERIC, "null_count": 200}
        events = self._flipped(_INTEGER_KEY, after, frozenset({"relationships.infer"}))

        assert [(e["stat"], e["before"], e["after"]) for e in events] == [("null_count", 0, 200)]

    def test_with_no_flip_a_reclassification_reports_in_full(self) -> None:
        events = self._flipped(_INTEGER_KEY, _INTEGER_NUMERIC, frozenset())

        assert {e["stat"] for e in events} >= {
            "classification",
            "range.min",
            "range.max",
            "mean",
            "sum",
            "zero_count",
            "values",
            "values_coverage",
        }

    def test_a_flip_drops_the_sensitivity_only_one_sampled_side_read(self) -> None:
        before = {**_INTEGER_KEY, "inferred": {"sensitivity": "contact"}}
        after = {**_INTEGER_NUMERIC, "inferred": {"sensitivity": "personal_name"}}

        assert self._flipped(before, after, frozenset({"relationships.infer"})) == []

    def test_a_flip_keeps_a_sensitivity_change_when_both_sides_sampled(self) -> None:
        before = {"classification": "text", "inferred": {"sensitivity": "contact"}}
        after = {"classification": "text", "inferred": {"sensitivity": "personal_name"}}
        events = self._flipped(before, after, frozenset({"relationships.infer"}))

        assert [e["stat"] for e in events] == ["inferred.sensitivity"]
