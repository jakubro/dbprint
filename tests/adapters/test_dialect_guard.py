"""An adapter's SQL is validated against its own engine's dialect.

An adapter exercised only against a foreign substrate can pass every test while emitting SQL
its own engine rejects. Every statement reaching the live cursor is checked against the syntax
fragments its vendor accepts. Neither this nor a substrate proves the target engine accepts the
statement; only running it against that engine does.
"""

from __future__ import annotations

import contextlib
import itertools
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from dbprint.adapters import Adapter, StatisticsConfig, identifiers
from dbprint.adapters import driver as adapter_driver
from dbprint.adapters.base import TableScope
from dbprint.adapters.databricks import DIALECT as DATABRICKS_DIALECT
from dbprint.adapters.dialect import Dialect
from dbprint.adapters.snowflake import DIALECT as SNOWFLAKE_DIALECT
from dbprint.spec.classification import is_string_like_type, is_temporal_type
from dbprint.spec.sketch import sketch_kind
from tests.adapters._dialects import (
    DIALECTS,
    Recorder,
    foreign_fragments,
    install_recorder,
)


SENTINEL_FILTER = "lower('x') = 'x'"

# The local Spark substrate runs only the `information_schema`-absent fallback, which binds nothing.
UNBOUND_SUBSTRATES = frozenset({"databricks"})


@pytest.fixture
def sweep(
    sql_adapter_factory: tuple[str, Callable[[], Adapter]],
) -> Iterator[Sweep]:
    """Drive one adapter over the whole contract fixture, capturing its SQL."""

    vendor, factory = sql_adapter_factory
    adapter = factory()

    try:
        yield Sweep(vendor=vendor, adapter=adapter)
    finally:
        adapter.close()


class Sweep:
    """One adapter plus the recorder and spies watching it."""

    def __init__(self, vendor: str, adapter: Adapter) -> None:
        self.vendor = vendor
        self.adapter = adapter
        self.recorder = install_recorder(adapter)

    @property
    def dialect(self) -> Dialect:
        return DIALECTS[self.vendor]

    def run(self, *, wide: bool = False) -> Recorder:
        """Call every SQL-emitting adapter method over the selected tables.

        `wide` adds the post-statistics methods, unscoped, sampled and filtered, so each source emits.
        """

        config = StatisticsConfig()

        if wide:
            self.adapter.default_collation()

            # The emulator has no view-usage view (measured).
            if self.vendor != "bigquery":
                self.adapter.introspect_view_dependencies()

        for table in self.adapter.list_tables(include=["*"], exclude=[]):
            # Both substrates lack a DDL statement entirely (measured) - a substrate limitation,
            # not a dialect difference, so real DDL extraction is left to the live tier.
            if self.vendor not in ("databricks", "bigquery"):
                self.adapter.extract_ddl(table.fqn)

            columns = self.adapter.introspect_columns(table.fqn)

            # The emulator has no `TABLE_CONSTRAINTS`/`KEY_COLUMN_USAGE` view (measured);
            # `TABLE_OPTIONS` degrades to empty there, so only these two need a skip.
            if self.vendor == "bigquery":
                relationships = []
            else:
                relationships = self.adapter.introspect_relationships(table.fqn)

            self.adapter.introspect_indexes(table.fqn)

            if self.vendor != "bigquery":
                self.adapter.introspect_unique_keys(table.fqn)

            self.adapter.introspect_physical_layout(table.fqn)
            self.adapter.extract_comments(table.fqn)

            if self.vendor == "bigquery":
                # The emulator has no `PARTITIONS` view either (measured), and the estimate no
                # longer swallows that - the statement reaches the recorder before it refuses.
                with contextlib.suppress(Exception):
                    self.adapter.estimate_row_count(table.fqn)
            else:
                self.adapter.estimate_row_count(table.fqn)

            if not columns:
                continue

            # Production passes a non-empty fk_source_columns; with an empty set the
            # foreign_key_candidate branch is unreachable.
            fk_columns = frozenset(c for fk in relationships for c in fk.column)
            self.adapter.compute_statistics(table.fqn, columns, config, fk_columns)

            for column in columns:
                self.adapter.sample_values(table.fqn, column.name, n=5)

            if wide:
                self._run_after_statistics(table.fqn, columns, config)

        return self.recorder

    def _run_after_statistics(self, fqn: str, columns: list[Any], config: StatisticsConfig) -> None:
        for scope in (None, TableScope(sample=0.5), TableScope(filter=SENTINEL_FILTER)):
            read = self._materialized(fqn, scope)

            if scope is not None and read is None:
                continue

            counts, phase_a = self.adapter.compute_base_statistics(fqn, columns, config, read)

            if read is not None:
                self.adapter.compute_column_statistics(
                    fqn,
                    columns,
                    config,
                    counts,
                    phase_a.stats,
                    frozenset(),
                    scope=read,
                )

            self.adapter.compute_null_patterns(fqn, columns, config, counts, phase_a.stats, read)
            pairs = tuple(
                (first.name, second.name) for first, second in itertools.pairwise(columns[:3])
            )
            self.adapter.probe_grain(fqn, columns, counts, pairs, read)
            self.adapter.probe_dependencies(fqn, columns, counts, phase_a.stats, pairs, read)
            temporal = [c for c in columns if is_temporal_type(c.classified_type)]

            if temporal:
                anchor = temporal[0].name
                self.adapter.probe_timeline(fqn, columns, counts, anchor, "day", read)
                subjects = tuple(c.name for c in columns if c.name != anchor)[:2]
                self.adapter.compute_populated_windows(fqn, columns, counts, anchor, subjects, read)

            for column in columns:
                if is_string_like_type(column.classified_type):
                    self.adapter.compute_normalized_cardinality(
                        fqn,
                        column.name,
                        column.classified_type,
                        read,
                    )

                self.adapter.sample_values(fqn, column.name, n=5, scope=read)

            if read is not None:
                self.adapter.release_scope(fqn, read)

        for column in columns:
            if (kind := sketch_kind(column.sql_type)) is not None:
                self.adapter.compute_key_sketch(fqn, column.name, column.sql_type, kind, 8)

    def _materialized(self, fqn: str, scope: TableScope | None) -> TableScope | None:
        """The scope a generate run would read, or None where the engine refuses the table."""

        if scope is None or scope.sample is None:
            return scope

        try:
            read = self.adapter.materialize_scope(fqn, scope)
        except Exception:  # noqa: BLE001 - a refused copy degrades to the unmaterialized draw
            read = scope

        return read if read.materialized or self.adapter.SAMPLE_FALLBACK_COHERENT else None


class TestDialectConformance:
    def test_no_statement_carries_foreign_vendor_syntax(self, sweep: Sweep) -> None:
        recorder = sweep.run(wide=True)
        offenders = [
            (statement, foreign_fragments(statement, sweep.dialect.vendor))
            for statement in recorder.statements
            if foreign_fragments(statement, sweep.dialect.vendor)
        ]

        assert not offenders, (
            f"{sweep.vendor} emitted SQL its own engine does not accept: "
            + "; ".join(f"{fragments} in {' '.join(sql.split())!r}" for sql, fragments in offenders)
        )

    def test_bound_statements_use_the_declared_placeholder_and_no_other(self, sweep: Sweep) -> None:
        recorder = sweep.run()
        placeholder = sweep.dialect.placeholder
        missing = [sql for sql, _ in recorder.bound if placeholder not in sql]
        foreign = {d.placeholder for d in DIALECTS.values()} - {placeholder}
        offenders = [sql for sql in recorder.statements if any(marker in sql for marker in foreign)]

        if sweep.vendor in UNBOUND_SUBSTRATES:
            assert not recorder.bound, f"{sweep.vendor} binds parameters; drop the exemption."
        else:
            assert recorder.bound, f"{sweep.vendor} bound no parameters; the check is vacuous."

        assert not missing, (
            f"{sweep.vendor} binds parameters without its declared {placeholder!r} placeholder: "
            + "; ".join(repr(" ".join(sql.split())) for sql in missing)
        )
        assert not offenders, (
            f"{sweep.vendor} emitted a placeholder its driver's paramstyle "
            f"({sweep.dialect.paramstyle}) does not bind: "
            + "; ".join(repr(" ".join(sql.split())) for sql in offenders)
        )

    def test_no_bound_statement_carries_a_column_or_the_filter(self, sweep: Sweep) -> None:
        recorder = sweep.run(wide=True)
        texts = {SENTINEL_FILTER} | {
            identifiers.quote(column.physical_name or column.name, sweep.dialect)
            for table in sweep.adapter.list_tables(include=["*"], exclude=[])
            for column in sweep.adapter.introspect_columns(table.fqn)
        }
        offenders = [
            next(line.strip() for line in sql.splitlines() if line.strip())
            for sql, _ in recorder.bound
            if any(text in sql for text in texts)
        ]

        if sweep.vendor in UNBOUND_SUBSTRATES:
            assert not recorder.bound, f"{sweep.vendor} binds parameters; drop the exemption."
        else:
            assert recorder.bound, f"{sweep.vendor} bound no parameters; the check is vacuous."

        assert not offenders, (
            f"{sweep.vendor} binds parameters on a statement carrying a column or the filter: "
            + "; ".join(offenders)
        )


class TestDeclaredParamstyleMatchesDriver:
    """A paramstyle the substrate never runs through its real driver is held by the declaration."""

    def test_snowflake_connector_is_opened_with_qmark(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from dbprint.adapters.snowflake import connection as snowflake_connection

        captured = _capture_connect_kwargs(monkeypatch, "snowflake.connector")
        snowflake_connection._default_cursor_factory(
            snowflake_connection.ConnectionParams(
                account="a",
                user="u",
                warehouse="w",
                database="d",
                role="r",
                password="p",
            ),
        )

        assert captured["paramstyle"] == SNOWFLAKE_DIALECT.paramstyle

    def test_databricks_native_mode_is_kept_and_binds_qmark(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """databricks-sql-connector defaults to native binding, which the adapter does not
        override, and native positional structure binds `?` - read from the connector's source,
        its `paramstyle` constant naming only the named-dict case.
        """

        from dbprint.adapters.databricks import connection as databricks_connection

        captured = _capture_connect_kwargs(monkeypatch, "databricks.sql")
        connection = databricks_connection.Connection(
            databricks_connection.ConnectionParams(
                server_hostname="h",
                http_path="p",
                access_token="t",
                catalog="c",
            ),
        )
        connection.open()

        assert captured, (
            "databricks.connection never reached the driver; the check would be vacuous."
        )
        assert "use_inline_params" not in captured, (
            "the adapter overrides use_inline_params; the declared placeholder is derived "
            "from the connector's native-mode default and would no longer describe what it binds."
        )
        assert DATABRICKS_DIALECT.paramstyle == "qmark"


def _capture_connect_kwargs(
    monkeypatch: pytest.MonkeyPatch,
    driver_name: str,
) -> dict[str, Any]:
    """Swap the lazily-imported driver for a stub that records `connect` kwargs."""

    captured: dict[str, Any] = {}

    class _StubError(Exception):
        pass

    class _StubCursor:
        def execute(self, sql: str, params: Any = None) -> None: ...

        def fetchone(self) -> tuple[str]:
            return ("on",)

        def close(self) -> None: ...

    class _StubConnection:
        def cursor(self, **kwargs: Any) -> _StubCursor:
            return _StubCursor()

        def execute(self, sql: str, params: Any = None) -> _StubCursor:
            return _StubCursor()

        def close(self) -> None: ...

        def is_connected(self) -> bool:
            return True

        server_info = "8.0.36"

    class _StubDriver:
        Error = _StubError

        @staticmethod
        def connect(**kwargs: Any) -> _StubConnection:
            captured.update(kwargs)

            return _StubConnection()

    def fake_import(name: str) -> Any:
        assert name == driver_name, f"unexpected lazy import of {name!r}"

        return _StubDriver

    monkeypatch.setattr(adapter_driver.importlib, "import_module", fake_import)

    return captured
