"""Engine progress-emission tests using MockAdapter.

The `on_progress` contract is additive across every phase: none of it alters GenerateResult.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from dbprint.adapters import (
    BaseStats,
    ColumnMeta,
    ColumnStats,
    Inferred,
    MockAdapter,
    MockTable,
    StatisticsConfig,
    TableCounts,
    TableScope,
    ValueCount,
)
from dbprint.adapters.base import ColumnProgress, PhaseB
from dbprint.config import RelationshipsProfile
from dbprint.config.project import ConnectionConfig
from dbprint.engine import DiffRequest, Engine, GenerateRequest, ProgressEvent
from dbprint.spec.sketch import SketchKind
from tests._prints import VAULT_COLUMNS, columns, connection_config, exact_stats, mock_table


def _conn_config(tmp_path: Path) -> ConnectionConfig:
    return connection_config(output=tmp_path)


def _table(schema: str, name: str) -> MockTable:
    return mock_table(
        f"{schema}.{name}",
        columns(("id", "uuid"), ("status", "text", True)),
        {
            "id": ColumnStats(
                sql_type="uuid",
                nullable=False,
                null_count=0,
                null_rate=0.0,
                cardinality=100,
                cardinality_ratio=1.0,
                cardinality_method="exact",
                inferred=Inferred(candidate_key=True),
            ),
            "status": ColumnStats(
                sql_type="text",
                nullable=True,
                null_count=0,
                null_rate=0.0,
                cardinality=3,
                cardinality_ratio=0.03,
                cardinality_method="exact",
                values=(
                    ValueCount(value="a", count=40),
                    ValueCount(value="b", count=35),
                    ValueCount(value="c", count=25),
                ),
                values_coverage=1.0,
                distribution="uniform",
            ),
        },
        ddl=f"CREATE TABLE {schema}.{name} (id uuid PRIMARY KEY, status text);\n",
        samples={"id": [f"00000000-0000-7000-8000-{i:012d}" for i in range(20)], "status": ["a"]},
        row_count=100,
    )


def _two_real_tables() -> dict[str, MockTable]:
    """Two genuinely-named seedbank objects, each with its own real column set."""

    return {
        "seedbank.taxon": mock_table(
            "seedbank.taxon",
            columns(("taxon_id", "integer"), ("scientific_name", "character varying(120)")),
            {
                "taxon_id": exact_stats("integer", 300, 1.0, inferred=Inferred(candidate_key=True)),
                "scientific_name": exact_stats(
                    "character varying(120)",
                    300,
                    1.0,
                    inferred=Inferred(candidate_key=True),
                ),
            },
            samples={
                "taxon_id": list(range(1, 21)),
                "scientific_name": ["Astro arenaria"],
            },
            row_count=300,
        ),
        "seedbank.vault": mock_table(
            "seedbank.vault",
            VAULT_COLUMNS[:2],
            {
                "vault_id": exact_stats("integer", 8, 0.166667),
                "shelf_code": exact_stats("character varying(8)", 6, 0.125),
            },
            samples={"vault_id": [1, 2, 3], "shelf_code": ["A", "B", "C"]},
            row_count=48,
        ),
    }


def _engine(tmp_path: Path, fixture: dict[str, MockTable]) -> Engine:
    return Engine(MockAdapter(fixture), _conn_config(tmp_path), tmp_path)


def _collect(tmp_path: Path, fixture: dict[str, MockTable]) -> list[ProgressEvent]:
    events: list[ProgressEvent] = []
    _engine(tmp_path, fixture).generate(GenerateRequest(force=True, on_progress=events.append))

    return events


class TestEventSequence:
    def test_a_run_over_two_tables_emits_this_sequence(self, tmp_path: Path) -> None:
        events = _collect(tmp_path, _two_real_tables())
        seen = [
            (e.phase, e.status, e.index, e.total, e.fqn, e.column, e.column_index, e.column_total)
            for e in events
        ]
        taxon, vault = "seedbank.taxon", "seedbank.vault"

        assert seen == [
            ("connecting", "start", 0, 0, None, None, None, None),
            ("connecting", "done", 0, 0, None, None, None, None),
            ("listing", "start", 0, 0, None, None, None, None),
            ("listing", "done", 0, 2, None, None, None, None),
            ("inventory", "start", 0, 2, None, None, None, None),
            ("inventory", "start", 1, 2, taxon, None, None, None),
            ("inventory", "start", 2, 2, vault, None, None, None),
            ("inventory", "done", 0, 2, None, None, None, None),
            ("extract", "start", 1, 2, taxon, None, None, None),
            ("statistics", "start", 1, 2, taxon, "taxon_id", 1, 2),
            ("statistics", "start", 1, 2, taxon, "scientific_name", 2, 2),
            ("write", "start", 1, 2, taxon, None, None, None),
            ("write", "done", 1, 2, taxon, None, None, None),
            ("extract", "start", 2, 2, vault, None, None, None),
            ("statistics", "start", 2, 2, vault, "vault_id", 1, 2),
            ("statistics", "start", 2, 2, vault, "shelf_code", 2, 2),
            ("write", "start", 2, 2, vault, None, None, None),
            ("write", "done", 2, 2, vault, None, None, None),
            ("finalizing", "start", 2, 2, None, None, None, None),
            ("sketch", "start", 0, 2, None, None, None, None),
            ("sketch", "start", 1, 2, taxon, None, None, None),
            ("sketch", "start", 1, 2, taxon, "scientific_name", 1, 2),
            ("sketch", "start", 1, 2, taxon, "taxon_id", 2, 2),
            ("sketch", "done", 1, 2, taxon, None, None, None),
            ("sketch", "start", 2, 2, vault, None, None, None),
            ("sketch", "start", 2, 2, vault, "shelf_code", 1, 2),
            ("sketch", "start", 2, 2, vault, "vault_id", 2, 2),
            ("sketch", "done", 2, 2, vault, None, None, None),
            ("sketch", "done", 2, 2, None, None, None, None),
            ("finalizing", "done", 2, 2, None, None, None, None),
        ]
        assert {e.row_count for e in events if e.phase == "write" and e.status == "done"} == {
            300,
            48,
        }

    def test_infer_relationships_off_emits_no_inventory_phase(self, tmp_path: Path) -> None:
        fixture = {"public.t": _table("public", "t")}
        conn_config = replace(
            _conn_config(tmp_path),
            profile=replace(
                _conn_config(tmp_path).profile,
                relationships=RelationshipsProfile(infer=False),
            ),
        )
        events: list[ProgressEvent] = []
        Engine(MockAdapter(fixture), conn_config, tmp_path).generate(
            GenerateRequest(force=True, on_progress=events.append),
        )

        assert not any(e.phase == "inventory" for e in events)
        assert any(e.phase == "connecting" for e in events)
        assert any(e.phase == "listing" for e in events)


class TestTerminalStatuses:
    def test_failed_table_emits_failed_event_and_continues(self, tmp_path: Path) -> None:
        fixture = {"public.good": _table("public", "good"), "public.bad": _table("public", "bad")}
        adapter = _RaisingAdapter(fixture, "public.bad")
        events: list[ProgressEvent] = []
        result = Engine(adapter, _conn_config(tmp_path), tmp_path).generate(
            GenerateRequest(force=True, on_progress=events.append),
        )

        failed = [e for e in events if e.status == "failed"]

        assert [e.fqn for e in failed] == ["public.bad"]
        assert "stats boom" in (failed[0].error or "")
        assert result.summary.ok == 1
        assert result.summary.failed == 1

    def test_all_skipped_still_advances_and_finalizes(self, tmp_path: Path) -> None:
        fixture = {"public.t": _table("public", "t")}
        engine = _engine(tmp_path, fixture)
        engine.generate(GenerateRequest(force=True))

        events: list[ProgressEvent] = []
        result = engine.generate(GenerateRequest(on_progress=events.append))

        terminal = [e.status for e in events if e.fqn == "public.t" and e.status != "start"]

        assert terminal == ["skipped"]
        assert result.summary.skipped == 1
        assert events[-1].phase == "finalizing"


class TestSketchPass:
    """`_write_key_sketches`'s own emission - `_two_real_tables()`'s candidate_key and
    low-cardinality columns are eligible under SPEC 2.2.14's MAY-set without any FK.
    """

    def test_no_eligible_column_emits_no_sketch_event(self, tmp_path: Path) -> None:
        """A high-cardinality, non-key, non-FK column is not sketch-eligible at all."""

        fixture = {
            "public.wide": mock_table(
                "public.wide",
                columns(("payload", "text", True)),
                {
                    "payload": ColumnStats(
                        sql_type="text",
                        nullable=True,
                        null_count=0,
                        null_rate=0.0,
                        cardinality=2000,
                        # Below 1.0 on purpose - a ratio of 1.0 is itself a candidate-key signal
                        # the engine infers independently, making this column eligible anyway.
                        cardinality_ratio=0.4,
                        cardinality_method="exact",
                    ),
                },
                ddl="CREATE TABLE public.wide (payload text);\n",
                samples={"payload": ["x"]},
                row_count=5000,
            ),
        }
        events = _collect(tmp_path, fixture)

        assert not any(e.phase == "sketch" for e in events)

    def test_a_failed_sketch_query_fails_only_its_own_table(self, tmp_path: Path) -> None:
        """Run-all-then-report: one column's query failure does not stop the other table."""

        fixture = _two_real_tables()
        adapter = _SketchRaisingAdapter(fixture, "seedbank.taxon", "taxon_id")
        events: list[ProgressEvent] = []
        Engine(adapter, _conn_config(tmp_path), tmp_path).generate(
            GenerateRequest(force=True, on_progress=events.append),
        )

        terminals = {
            e.fqn: e.status
            for e in events
            if e.phase == "sketch" and e.fqn is not None and e.status in ("done", "failed")
        }

        assert terminals.get("seedbank.taxon") == "failed"
        assert terminals.get("seedbank.vault") == "done"


class TestSafetyAndEdges:
    def test_throwing_callback_never_aborts_extraction(self, tmp_path: Path) -> None:
        def boom(_event: ProgressEvent) -> None:
            raise RuntimeError("renderer exploded")

        fixture = {"public.t": _table("public", "t")}
        result = _engine(tmp_path, fixture).generate(GenerateRequest(force=True, on_progress=boom))

        assert result.summary.ok == 1
        assert (tmp_path / "primary" / "manifest.yaml").is_file()

    def test_zero_tables_still_runs_the_prepass_then_finalizes(self, tmp_path: Path) -> None:
        events = _collect(tmp_path, {})

        assert [e.phase for e in events] == [
            "connecting",
            "connecting",
            "listing",
            "listing",
            "inventory",
            "inventory",
            "finalizing",
            "finalizing",
        ]
        assert [e.status for e in events] == ["start", "done"] * 4
        assert all(e.fqn is None for e in events)

    def test_none_callback_matches_collected_result(self, tmp_path: Path) -> None:
        fixture = {"public.t": _table("public", "t")}
        silent = _engine(tmp_path / "a", fixture).generate(GenerateRequest(force=True))
        observed = _engine(tmp_path / "b", fixture).generate(
            GenerateRequest(force=True, on_progress=lambda _e: None),
        )

        assert silent.summary == observed.summary
        assert silent.exit_code == observed.exit_code


class TestComputeDiffProgress:
    def test_diff_emits_per_table_events_and_finalizes(self, tmp_path: Path) -> None:
        fixture = {"public.t": _table("public", "t")}
        engine = _engine(tmp_path, fixture)
        engine.generate(GenerateRequest(force=True))  # seed the baseline manifest

        events: list[ProgressEvent] = []
        engine.compute_diff(DiffRequest(on_progress=events.append))

        assert any(e.phase == "connecting" and e.status == "done" for e in events)
        assert any(
            e.fqn == "public.t" and e.phase == "extract" and e.status == "start" for e in events
        )
        assert any(e.fqn == "public.t" and e.status == "done" for e in events)
        assert events[-1].phase == "finalizing"
        assert events[-1].status == "done"

    def test_none_callback_matches_observed(self, tmp_path: Path) -> None:
        fixture = {"public.t": _table("public", "t")}
        engine = _engine(tmp_path, fixture)
        engine.generate(GenerateRequest(force=True))

        silent = engine.compute_diff(DiffRequest())
        observed = engine.compute_diff(DiffRequest(on_progress=lambda _e: None))

        assert silent.exit_code == observed.exit_code
        assert silent.target_scanned_tables == observed.target_scanned_tables

    def test_diff_never_emits_a_sketch_event(self, tmp_path: Path) -> None:
        """`compute_diff` shares the catalogue pre-pass but never writes artifacts, so it must
        never reach the key-sketch pass - even on a fixture with eligible columns.
        """

        fixture = _two_real_tables()
        engine = _engine(tmp_path, fixture)
        engine.generate(GenerateRequest(force=True))  # seed the baseline manifest

        events: list[ProgressEvent] = []
        engine.compute_diff(DiffRequest(on_progress=events.append))

        assert not any(e.phase == "sketch" for e in events)


class _RaisingAdapter(MockAdapter):
    """MockAdapter that raises in compute_column_statistics (Phase B) for one FQN.

    Phase B runs after sampling and classification, so the fault lands past that work.
    """

    def __init__(self, fixture: dict[str, MockTable], bad_fqn: str) -> None:
        super().__init__(fixture)
        self._bad_fqn = bad_fqn

    def compute_column_statistics(
        self,
        fqn: str,
        columns: list[ColumnMeta],
        config: StatisticsConfig,
        counts: TableCounts,
        base: dict[str, BaseStats],
        fk_source_columns: frozenset[str],
        *,
        suppress_values: frozenset[str] = frozenset(),
        on_column: ColumnProgress | None = None,
        scope: TableScope | None = None,
    ) -> PhaseB:
        if fqn == self._bad_fqn:
            raise RuntimeError("stats boom")

        return super().compute_column_statistics(
            fqn,
            columns,
            config,
            counts,
            base,
            fk_source_columns,
            suppress_values=suppress_values,
            on_column=on_column,
            scope=scope,
        )


class _SketchRaisingAdapter(MockAdapter):
    """Raises for one table's one column."""

    def __init__(self, fixture: dict[str, MockTable], bad_fqn: str, bad_column: str) -> None:
        super().__init__(fixture)
        self._bad_fqn = bad_fqn
        self._bad_column = bad_column

    def compute_key_sketch(
        self,
        fqn: str,
        column: str,
        sql_type: str,
        kind: SketchKind,
        k: int,
    ) -> tuple[int, ...]:
        if fqn == self._bad_fqn and column == self._bad_column:
            raise RuntimeError("sketch boom")

        return super().compute_key_sketch(fqn, column, sql_type, kind, k)
