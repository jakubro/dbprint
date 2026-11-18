"""The `scope` block the engine writes for a narrowed read (SPEC 2.2.8) - the emission half."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from dbprint.adapters import (
    ColumnStats,
    MockAdapter,
    MockTable,
    TableScope,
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
from tests._prints import connection_config, quarter_scanned_table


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
