"""The `scope` block the engine writes for a narrowed read (SPEC 2.2.8) - the emission half."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from dbprint.adapters import (
    ColumnMeta,
    ColumnStats,
    MockAdapter,
    MockTable,
    TableScope,
    UniqueKeyMeta,
    ValueCount,
)
from dbprint.adapters.base import RowCountMethod, TableCounts
from dbprint.config import (
    ConnectionConfig,
    RuleConfig,
    RuleMatch,
)
from dbprint.conformance.statistics import check
from dbprint.engine import Engine
from dbprint.engine.orchestrator import (
    _EnrichedColumnStats,
    _statistics_document,
    _table_scope,
)
from dbprint.engine.yaml_dumper import dump_yaml
from tests._engine_run import artifact
from tests._prints import connection_config, exact_stats, mock_table, quarter_scanned_table


def _enriched() -> dict[str, _EnrichedColumnStats]:
    stats = ColumnStats(
        sql_type="integer",
        nullable=False,
        null_count=0,
        null_rate=0.0,
        cardinality=10,
        cardinality_ratio=0.1,
        cardinality_method="exact",
        values=tuple(ValueCount(value=str(i), count=10) for i in range(10)),
        values_coverage=1.0,
        distribution="uniform",
    )

    return {
        "bucket": _EnrichedColumnStats(stats=stats, classification="categorical", inferred=None),
    }


def _emit(
    rows_scanned: int | None,
    scope: TableScope | None,
    row_count: int = 1000,
    method: RowCountMethod = "exact",
) -> dict:
    counts = TableCounts(
        row_count=row_count,
        rows_scanned=row_count if rows_scanned is None else rows_scanned,
        row_count_method=method,
    )

    return yaml.safe_load(
        dump_yaml(
            _statistics_document(
                "public.t",
                "table",
                "2026-07-31T13:00:00Z",
                counts,
                _enriched(),
                scope,
            ),
        ),
    )


class TestPopulationMarker:
    """SPEC 2.2.8: every column of a scoped file echoes `rows_scanned`."""

    @pytest.mark.parametrize(
        ("rows_scanned", "scope", "method", "block", "marker"),
        [
            pytest.param(1000, None, "exact", None, None, id="a full scan emits no block"),
            pytest.param(
                1000,
                TableScope(),
                "exact",
                None,
                None,
                id="a scope that narrows nothing emits nothing",
            ),
            pytest.param(
                100,
                TableScope(filter="bucket = 0"),
                "exact",
                {"rows_scanned": 100, "filter": "bucket = 0"},
                100,
                id="a filter is recorded verbatim and the marker is rows_scanned, not row_count",
            ),
            pytest.param(
                250,
                TableScope(sample=0.25),
                "exact",
                {"rows_scanned": 250, "sample": 0.25},
                250,
                id="a sample is recorded as a fraction; a narrowed read that counted says exact",
            ),
            pytest.param(
                250,
                TableScope(sample=0.25),
                "approximate",
                {"rows_scanned": 250, "sample": 0.25},
                250,
                id="a narrowed read on a catalog estimate says approximate",
            ),
            pytest.param(
                0,
                TableScope(filter="bucket = 99"),
                "exact",
                {"rows_scanned": 0, "filter": "bucket = 99"},
                0,
                id="an empty match is not an empty table",
            ),
        ],
    )
    def test_the_scope_block_the_method_and_the_marker_follow_the_read(
        self,
        rows_scanned: int,
        scope: TableScope | None,
        method: RowCountMethod,
        block: dict[str, Any] | None,
        marker: int | None,
    ) -> None:
        payload = _emit(rows_scanned, scope, method=method)
        codes = {i.code for i in check(payload, "statistics.yaml", "public.t")}

        assert payload.get("scope") == block
        assert payload["row_count"] == 1000
        assert payload["row_count_method"] == method
        assert payload["columns"]["bucket"].get("rows_scanned") == marker
        assert not {c for c in codes if c.startswith(("stats.scope-", "stats.population-"))}, codes


class TestTheEngineStampsWhatTheAdapterReported:
    """The same rule through a real `Engine`: the value survives the trip from the adapter."""

    @pytest.mark.parametrize("method", ["exact", "approximate"])
    def test_the_method_the_scope_and_the_marker_reach_the_artifact_through_a_real_run(
        self,
        tmp_path: Path,
        method: RowCountMethod,
    ) -> None:
        payload = _generate(tmp_path, rows_scanned=250, method=method)

        assert payload["row_count_method"] == method
        assert payload["row_count"] == 1000
        assert payload["scope"] == {"rows_scanned": 250, "sample": 0.25}
        assert payload["columns"]["bucket"]["rows_scanned"] == 250


def _generate(tmp_path: Path, rows_scanned: int, method: RowCountMethod) -> dict[str, Any]:
    conn = connection_config(
        output=tmp_path,
        auto=True,
        rules=(RuleConfig(profile={"read": {"tables": {"mode": "sample", "fraction": 0.25}}}),),
    )
    Engine(MockAdapter(_narrowed_fixture(rows_scanned, method)), conn, tmp_path).generate()

    return artifact(tmp_path / "primary", "public.t")


def _narrowed_fixture(rows_scanned: int, method: RowCountMethod) -> dict[str, MockTable]:
    return {"public.t": quarter_scanned_table(rows_scanned=rows_scanned, row_count_method=method)}


def _conn(*rules: RuleConfig) -> ConnectionConfig:
    return ConnectionConfig(name="w", adapter="postgres", rules=rules)


class TestResolution:
    @pytest.mark.parametrize(
        ("rules", "fqn", "filter_", "sample"),
        [
            pytest.param((), "public.t", None, None, id="no narrowing means no scope"),
            pytest.param(
                (
                    RuleConfig(
                        match=RuleMatch(tables=("public.*",)),
                        profile={"read": {"tables": {"mode": "filter", "filter": "a > 1"}}},
                    ),
                ),
                "public.t",
                "a > 1",
                None,
                id="a matching rule produces a scope",
            ),
            pytest.param(
                (
                    RuleConfig(
                        match=RuleMatch(tables=("other.*",)),
                        profile={"read": {"tables": {"mode": "filter", "filter": "a > 1"}}},
                    ),
                ),
                "public.t",
                None,
                None,
                id="a non-matching rule leaves the table unscoped",
            ),
            pytest.param(
                (RuleConfig(profile={"read": {"tables": {"mode": "sample", "fraction": 0.1}}}),),
                "anything.at.all",
                None,
                0.1,
                id="a rule matching everything samples every table",
            ),
            pytest.param(
                (
                    RuleConfig(
                        profile={"read": {"tables": {"mode": "filter", "filter": "everything"}}},
                    ),
                    RuleConfig(
                        match=RuleMatch(tables=("public.*",)),
                        profile={"read": {"tables": {"mode": "filter", "filter": "narrow"}}},
                    ),
                ),
                "public.t",
                "narrow",
                None,
                id="a later rule replaces an earlier predicate",
            ),
        ],
    )
    def test_the_rules_matching_a_table_decide_its_scope(
        self,
        rules: tuple[RuleConfig, ...],
        fqn: str,
        filter_: str | None,
        sample: float | None,
    ) -> None:
        scope = _table_scope(_conn(*rules).settings_for(fqn, "table"))

        assert (
            (scope.filter, scope.sample) == (filter_, sample)
            if scope
            else (filter_, sample) == (None, None)
        )


_NO_ROW_FILTER = RuleConfig(
    profile={"read": {"tables": {"mode": "filter", "filter": "bucket = 99"}}},
)


def _spelled_table(*, scanned: bool, extra_column: bool = False) -> dict[str, MockTable]:
    table_columns = [
        ColumnMeta(name="bucket", sql_type="integer", nullable=False, default=None, ordinal=1),
        ColumnMeta(
            name="cohort",
            sql_type="text",
            nullable=False,
            default=None,
            ordinal=2,
            physical_name="Cohort",
            collation="und-x-icu",
        ),
    ]

    if extra_column:
        table_columns.append(
            ColumnMeta(name="plot", sql_type="integer", nullable=True, default=None, ordinal=3),
        )

    measured = {
        name: exact_stats(
            sql_type,
            10,
            0.01,
            values=tuple(ValueCount(value=str(i), count=100) for i in range(10)),
            values_coverage=1.0,
            distribution="uniform",
        )
        for name, sql_type in (("bucket", "integer"), ("cohort", "text"))
    }

    return {
        "public.t": mock_table(
            "public.t",
            tuple(table_columns),
            measured if scanned else {},
            unique_keys=[UniqueKeyMeta(columns=("bucket",), primary=True)],
            row_count=1000,
            rows_scanned=1000 if scanned else 0,
        ),
    }


def _diff_after(
    tmp_path: Path,
    *,
    baseline_scanned: bool,
    live_scanned: bool,
    extra_column: bool = False,
) -> dict[str, Any]:
    def engine(scanned: bool, extra: bool) -> Engine:
        conn = connection_config(
            output=tmp_path,
            auto=True,
            rules=() if scanned else (_NO_ROW_FILTER,),
        )

        return Engine(
            MockAdapter(_spelled_table(scanned=scanned, extra_column=extra)),
            conn,
            tmp_path,
        )

    engine(baseline_scanned, False).generate()

    return engine(live_scanned, extra_column).compute_diff().diff


def _column_or_statistic_events(diff: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        c
        for c in diff["changes"]
        if c["kind"].startswith("column_") or c["kind"] == "statistic_changed"
    ]


class TestAScanThatReadNoRowIsNotATableWithoutColumns:
    @pytest.mark.parametrize(
        ("baseline_scanned", "live_scanned"),
        [
            pytest.param(False, False, id="empty baseline, empty read"),
            pytest.param(False, True, id="empty baseline, full read"),
            pytest.param(True, False, id="full baseline, empty read"),
        ],
    )
    def test_no_column_or_statistic_event_comes_from_the_side_that_read_nothing(
        self,
        tmp_path: Path,
        baseline_scanned: bool,
        live_scanned: bool,
    ) -> None:
        diff = _diff_after(tmp_path, baseline_scanned=baseline_scanned, live_scanned=live_scanned)

        assert _column_or_statistic_events(diff) == []

    def test_an_empty_baseline_and_an_empty_read_leave_the_table_unevaluated(
        self,
        tmp_path: Path,
    ) -> None:
        diff = _diff_after(tmp_path, baseline_scanned=False, live_scanned=False)

        assert diff["changes"] == []
        assert (diff["summary"]["unevaluated_tables"], diff["summary"]["tables_modified"]) == (1, 0)

    def test_a_column_added_while_the_live_read_matches_nothing_is_still_reported(
        self,
        tmp_path: Path,
    ) -> None:
        diff = _diff_after(
            tmp_path,
            baseline_scanned=True,
            live_scanned=False,
            extra_column=True,
        )

        assert [(c["kind"], c["column"]) for c in _column_or_statistic_events(diff)] == [
            ("column_added", "plot"),
        ]
