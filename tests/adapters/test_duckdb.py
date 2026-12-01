"""DuckdbAdapter-specific tests - behavior the generic contract suite does not cover."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import time
from pathlib import Path
from typing import Any
from unittest.mock import patch

import duckdb
import pytest
import yaml
from hypothesis import given

from dbprint.adapters import DuckdbAdapter, StatisticsConfig, TableScope
from dbprint.adapters import base as adapters_base
from dbprint.adapters.duckdb.rendering import render_temporal
from dbprint.config.project import ConnectionConfig
from dbprint.engine import Engine
from tests._engine_run import assert_conformant
from tests.adapters._zoned_clocks import ZONED_CLOCKS, literals_and_spellings


@pytest.fixture
def con() -> Iterator[duckdb.DuckDBPyConnection]:
    connection = duckdb.connect(":memory:")
    connection.execute("CREATE SCHEMA seedbank")
    connection.execute(
        """
        CREATE TABLE seedbank.herbarium (
            id UUID PRIMARY KEY,
            name VARCHAR NOT NULL,
            code VARCHAR
        )
        """,
    )
    connection.execute("CREATE UNIQUE INDEX herbarium_code_ux ON seedbank.herbarium (code)")
    connection.execute("CREATE INDEX herbarium_name_idx ON seedbank.herbarium (name)")
    connection.execute("COMMENT ON TABLE seedbank.herbarium IS 'a herbarium'")
    connection.execute(
        "CREATE TABLE seedbank.curator (id UUID PRIMARY KEY, "
        "herbarium_id UUID REFERENCES seedbank.herbarium(id))",
    )
    connection.execute("CREATE VIEW seedbank.active_curators_v AS SELECT id FROM seedbank.curator")

    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture
def adapter(con: duckdb.DuckDBPyConnection) -> Iterator[DuckdbAdapter]:
    a = DuckdbAdapter({"database": ":memory:"}, cursor_factory=lambda _params: con)
    a.connect()
    a.list_tables(include=["*"], exclude=[])

    try:
        yield a
    finally:
        a.close()


class TestKeysAndIndexesReadTheCatalogsMembers:
    """Constraint columns are folded, and an index's members come from the catalog, not its SQL."""

    @pytest.fixture
    def keyed(self) -> Iterator[DuckdbAdapter]:
        connection = duckdb.connect(":memory:")

        for statement in (
            "CREATE SCHEMA seedbank",
            (
                'CREATE TABLE seedbank.field_site ("Id" INTEGER PRIMARY KEY, '
                '"Cohort" VARCHAR UNIQUE, lot INTEGER, "Lot, Code" VARCHAR)'
            ),
            (
                'CREATE TABLE seedbank.field_log (id INTEGER, "Mentor_Id" INTEGER '
                'REFERENCES seedbank.field_site ("Id"))'
            ),
            "CREATE UNIQUE INDEX site_expr_ux ON seedbank.field_site ((\"Cohort\" || 'x'))",
            'CREATE UNIQUE INDEX site_mixed_ux ON seedbank.field_site (lot, lower("Cohort"))',
            'CREATE UNIQUE INDEX site_comma_ux ON seedbank.field_site ("Lot, Code")',
            "CREATE INDEX log_expr_ix ON seedbank.field_log ((id + 1))",
            'CREATE INDEX log_mixed_ix ON seedbank.field_log ("Mentor_Id", (id + 1))',
        ):
            connection.execute(statement)

        a = DuckdbAdapter({"database": ":memory:"}, cursor_factory=lambda _params: connection)
        a.connect()
        a.list_tables(include=["*"], exclude=[])

        try:
            yield a
        finally:
            a.close()
            connection.close()

    def test_an_expression_index_is_written_as_the_catalog_stores_it(
        self,
        keyed: DuckdbAdapter,
    ) -> None:
        ddl = keyed.extract_ddl("memory.seedbank.field_log")

        assert "\n\nCREATE INDEX log_expr_ix ON seedbank.field_log(((id + 1)));\n" in ddl

    def test_a_quoted_foreign_key_folds_both_sides(self, keyed: DuckdbAdapter) -> None:
        [edge] = keyed.introspect_relationships("memory.seedbank.field_log")

        assert (edge.column, edge.target_column) == (("mentor_id",), ("id",))

    def test_only_an_all_column_unique_index_declares_a_key(self, keyed: DuckdbAdapter) -> None:
        keys = [
            (k.columns, k.primary)
            for k in keyed.introspect_unique_keys("memory.seedbank.field_site")
        ]

        assert keys == [(("id",), True), (("cohort",), False), (("lot, code",), False)]

    def test_a_secondary_index_lists_its_column_members(self, keyed: DuckdbAdapter) -> None:
        indexes = {i.name: i.columns for i in keyed.introspect_indexes("memory.seedbank.field_log")}

        assert indexes == {"log_mixed_ix": ("mentor_id",)}


class TestFoldedAddressingReachesAMixedCaseObject:
    """SPEC 1.3: duckdb keeps a quoted-created name's case in its catalog, and the format folds it.

    Resolution is ASCII-case-insensitive, quoted included, so no spelling carrier is needed.
    """

    @pytest.fixture
    def mixed_case_adapter(self) -> Iterator[DuckdbAdapter]:
        connection = duckdb.connect(":memory:")
        connection.execute('CREATE SCHEMA "Seedbank"')
        connection.execute('CREATE TABLE "Seedbank"."Accession" (id INTEGER, label VARCHAR)')
        connection.execute(
            'INSERT INTO "Seedbank"."Accession" '
            "SELECT i, 'label-' || (i % 7) FROM range(120) t(i)",
        )
        connection.execute('COMMENT ON TABLE "Seedbank"."Accession" IS \'the accession register\'')
        a = DuckdbAdapter({"database": ":memory:"}, cursor_factory=lambda _params: connection)
        a.connect()

        try:
            yield a
        finally:
            a.close()
            connection.close()

    def test_both_segments_fold_into_the_path(self, mixed_case_adapter: DuckdbAdapter) -> None:
        listed = mixed_case_adapter.list_tables(include=["*"], exclude=[])
        entry = next(t for t in listed if t.fqn.endswith("seedbank.accession"))

        assert entry.namespace_path[-2:] == ("seedbank", "accession")

    def test_the_catalog_reads_find_it(self, mixed_case_adapter: DuckdbAdapter) -> None:
        fqn = next(
            t.fqn
            for t in mixed_case_adapter.list_tables(include=["*"], exclude=[])
            if t.fqn.endswith("seedbank.accession")
        )
        cols = mixed_case_adapter.introspect_columns(fqn)
        comments = mixed_case_adapter.extract_comments(fqn)
        ddl = mixed_case_adapter.extract_ddl(fqn)

        assert [c.name for c in cols] == ["id", "label"]
        assert comments.table == "the accession register"
        assert "Accession" in ddl

    def test_the_data_statements_reach_it(self, mixed_case_adapter: DuckdbAdapter) -> None:
        from dbprint.adapters import StatisticsConfig

        fqn = next(
            t.fqn
            for t in mixed_case_adapter.list_tables(include=["*"], exclude=[])
            if t.fqn.endswith("seedbank.accession")
        )
        cols = mixed_case_adapter.introspect_columns(fqn)
        counts, stats = mixed_case_adapter.compute_statistics(
            fqn,
            cols,
            StatisticsConfig(),
            frozenset(),
        )
        samples = mixed_case_adapter.sample_values(fqn, "label", n=10)

        assert counts.row_count == 120
        assert stats["id"].cardinality == 120
        assert samples, "sample_values addressed no rows on the quoted object"


class TestDdlFromCatalog:
    """duckdb carries its own `CREATE` statement in the catalog - no shell-out, no GET_DDL."""

    def test_a_view_ddl_is_its_own_create_statement_and_carries_no_index(
        self,
        adapter: DuckdbAdapter,
    ) -> None:
        ddl = adapter.extract_ddl("memory.seedbank.active_curators_v")

        assert ddl.startswith("CREATE VIEW")
        assert "CREATE INDEX" not in ddl

    def test_a_table_ddl_carries_its_indexes_after_its_create_table(
        self,
        adapter: DuckdbAdapter,
    ) -> None:
        assert adapter.extract_ddl("memory.seedbank.herbarium") == (
            'CREATE TABLE seedbank.herbarium(id UUID PRIMARY KEY, "name" VARCHAR NOT NULL, '
            "code VARCHAR);\n"
            "\n"
            "CREATE UNIQUE INDEX herbarium_code_ux ON seedbank.herbarium(code);\n"
            "\n"
            'CREATE INDEX herbarium_name_idx ON seedbank.herbarium("name");\n'
        )

    def test_a_unique_constraint_adds_no_statement(self) -> None:
        connection = duckdb.connect(":memory:")
        connection.execute(
            "CREATE TABLE plot (a INTEGER UNIQUE, b INTEGER, c INTEGER, UNIQUE (b, c))",
        )
        a = DuckdbAdapter({"database": ":memory:"}, cursor_factory=lambda _params: connection)
        a.connect()
        a.list_tables(include=["*"], exclude=[])

        try:
            ddl = a.extract_ddl("memory.main.plot")
        finally:
            a.close()
            connection.close()

        assert ddl.count("CREATE") == 1

    def test_indexes_follow_in_code_point_order_of_their_names(self) -> None:
        connection = duckdb.connect(":memory:")

        for statement in (
            "CREATE TABLE plot (a INTEGER, b INTEGER)",
            "CREATE INDEX Ix_b ON plot (b)",
            "CREATE INDEX aa_ix ON plot (a)",
            "SET default_collation = 'nocase'",
        ):
            connection.execute(statement)

        a = DuckdbAdapter({"database": ":memory:"}, cursor_factory=lambda _params: connection)
        a.connect()
        a.list_tables(include=["*"], exclude=[])

        try:
            ddl = a.extract_ddl("memory.main.plot")
        finally:
            a.close()
            connection.close()

        assert ddl.index("CREATE INDEX Ix_b") < ddl.index("CREATE INDEX aa_ix")


class TestBareUniqueIndexPlacement:
    """A bare `CREATE UNIQUE INDEX` is declared-unique (SPEC 2.6.7), not a secondary index."""

    def test_the_plain_index_stays_a_secondary_index(self, adapter: DuckdbAdapter) -> None:
        indexes = adapter.introspect_indexes("memory.seedbank.herbarium")

        assert any(i.columns == ("name",) and not i.unique for i in indexes)

    def test_the_primary_key_is_a_unique_key_marked_primary(self, adapter: DuckdbAdapter) -> None:
        unique_keys = adapter.introspect_unique_keys("memory.seedbank.herbarium")

        assert any(k.columns == ("id",) and k.primary for k in unique_keys)


class TestForeignKeyActionsAreAlwaysNoAction:
    """duckdb's parser rejects CASCADE/SET NULL/SET DEFAULT on a foreign key outright."""

    def test_a_declared_fk_reports_no_action_both_ways(self, adapter: DuckdbAdapter) -> None:
        fks = adapter.introspect_relationships("memory.seedbank.curator")
        fk = next(f for f in fks if f.column == ("herbarium_id",))

        assert fk.on_delete == "NO ACTION"
        assert fk.on_update == "NO ACTION"
        assert fk.target_table == "memory.seedbank.herbarium"


class TestCommentsFromCatalog:
    def test_table_comment_reaches_the_artifact(self, adapter: DuckdbAdapter) -> None:
        comments = adapter.extract_comments("memory.seedbank.herbarium")

        assert comments.table == "a herbarium"


class TestRowCountAfterDeletes:
    """A table rows were deleted from is sized, and published, by the rows it still holds."""

    FQN = "garden.main.field_log"

    @pytest.fixture
    def thinned(self, tmp_path: Path) -> Iterator[DuckdbAdapter]:
        con = duckdb.connect(str(tmp_path / "garden.duckdb"))
        con.execute("CREATE TABLE field_log AS SELECT i AS id FROM range(100000) r(i)")
        con.execute("DELETE FROM field_log WHERE id >= 1000")
        con.execute("CHECKPOINT")
        con.close()
        adapter = DuckdbAdapter({"database": str(tmp_path / "garden.duckdb")})
        adapter.connect()
        adapter.list_tables(include=["*"], exclude=[])

        try:
            yield adapter
        finally:
            adapter.close()

    def test_the_size_is_the_live_count(self, thinned: DuckdbAdapter) -> None:
        assert thinned.estimate_row_count(self.FQN) == 1000

    def test_a_sampled_read_publishes_the_live_count_as_exact(self, thinned: DuckdbAdapter) -> None:
        counts, _ = thinned.compute_base_statistics(
            self.FQN,
            thinned.introspect_columns(self.FQN),
            StatisticsConfig(),
            TableScope(sample=0.5),
        )

        assert (counts.row_count, counts.row_count_method) == (1000, "exact")


class TestSeededDrawReproduces:
    """A seeded fixed-size draw that reproduces exactly - the capability Snowflake's substrate
    cannot offer, measured against this adapter rather than assumed from the engine.
    """

    def test_a_fraction_scope_draws_the_same_values_across_two_calls(
        self,
        con: duckdb.DuckDBPyConnection,
    ) -> None:
        con.execute("CREATE TABLE seedbank.wide AS SELECT range AS id FROM range(2000)")
        adapter = DuckdbAdapter({"database": ":memory:"}, cursor_factory=lambda _p: con)
        adapter.connect()
        adapter.list_tables(include=["*"], exclude=[])
        scope = TableScope(sample=0.1)

        first = adapter.sample_values("memory.seedbank.wide", "id", 10, scope)
        second = adapter.sample_values("memory.seedbank.wide", "id", 10, scope)
        adapter.close()

        assert first == second

    def test_a_fixed_size_scope_draws_the_same_values_across_two_calls(
        self,
        con: duckdb.DuckDBPyConnection,
    ) -> None:
        """The oversample step itself is seeded here, unlike Snowflake's own unseedable draw."""

        con.execute("CREATE TABLE seedbank.wide AS SELECT range AS id FROM range(2000)")
        adapter = DuckdbAdapter({"database": ":memory:"}, cursor_factory=lambda _p: con)
        adapter.connect()
        adapter.list_tables(include=["*"], exclude=[])

        first = adapter.sample_values("memory.seedbank.wide", "id", 10)
        second = adapter.sample_values("memory.seedbank.wide", "id", 10)
        adapter.close()

        assert first == second


class TestNoSessionSettingIsForced:
    """The seeded draw's reproducibility costs the user nothing - unlike the substrate's own
    `SET threads = 1`, the adapter changes no session setting they did not ask for.
    """

    def test_a_sampled_run_issues_no_set_statement(
        self,
        con: duckdb.DuckDBPyConnection,
    ) -> None:
        from tests.adapters._dialects import install_recorder

        con.execute("CREATE TABLE seedbank.wide AS SELECT range AS id FROM range(2000)")
        adapter = DuckdbAdapter({"database": ":memory:"}, cursor_factory=lambda _p: con)
        adapter.connect()
        adapter.list_tables(include=["*"], exclude=[])
        recorder = install_recorder(adapter)

        adapter.sample_values("memory.seedbank.wide", "id", 10, TableScope(sample=0.1))
        adapter.close()

        assert not any(s.strip().lower().startswith("set ") for s in recorder.statements)


class TestDistinctCountsAreExactAtAnySize:
    def test_a_table_past_the_estimate_threshold_counts_exactly(self) -> None:
        con = duckdb.connect(":memory:")
        con.execute("CREATE SCHEMA seedbank")
        con.execute(
            "CREATE TABLE seedbank.viability_check AS "
            "SELECT i AS id, (i * i) % 405 AS rank FROM range(20000) t(i)",
        )
        adapter = DuckdbAdapter({"database": ":memory:"}, cursor_factory=lambda _params: con)
        adapter.connect()

        try:
            adapter.list_tables(include=["*"], exclude=[])
            fqn = "memory.seedbank.viability_check"
            columns = adapter.introspect_columns(fqn)

            with patch.object(adapters_base, "APPROXIMATE_THRESHOLD", 0):
                stats = adapter.compute_statistics(
                    fqn,
                    columns,
                    StatisticsConfig(),
                    frozenset(),
                    None,
                    None,
                )[1]
        finally:
            adapter.close()

        assert (stats["rank"].cardinality, stats["rank"].cardinality_method) == (93, "exact")


def _statistics(tmp_path: Path, database: Path, *tables: str) -> dict[str, dict[str, Any]]:
    adapter = DuckdbAdapter({"database": str(database)})
    conn = ConnectionConfig(name="garden", adapter="duckdb", output=tmp_path / "prints")
    result = Engine(adapter, conn, tmp_path).generate()

    assert [t.error for t in result.tables if t.status != "ok"] == []
    assert_conformant(tmp_path / "prints" / "garden")

    return {
        table: yaml.safe_load(
            next((tmp_path / "prints").rglob(f"{table}/statistics.yaml")).read_text(
                encoding="utf-8",
            ),
        )["columns"]
        for table in tables
    }


def _listed(column: dict[str, Any]) -> list[tuple[str, int]]:
    return sorted((e["value"], e["count"]) for e in column["values"])


class TestADayCountBesideABoundNamingNoInstant:
    """`range.span_days` exists only between two instants, at any year (SPEC 2.2.4)."""

    def test_a_span_is_absent_beside_infinity_and_exact_at_any_year(self, tmp_path: Path) -> None:
        database = tmp_path / "garden.duckdb"
        con = duckdb.connect(str(database))
        con.execute(
            "CREATE TABLE seed_lot AS SELECT CASE WHEN i < 100 THEN DATE '2016-01-01' + i "
            "ELSE 'infinity'::DATE END AS expires_on, "
            "CASE WHEN i < 100 THEN TIMESTAMP '2016-01-01 10:00:00' + to_days(i) "
            "ELSE 'infinity'::TIMESTAMP END AS lapses_at, "
            "[CASE WHEN i < 100 THEN DATE '2016-01-01' + i ELSE 'infinity'::DATE END] AS stops "
            "FROM (SELECT CAST(j AS INTEGER) AS i FROM range(110) r(j)) gen",
        )
        con.close()

        printed = _statistics(tmp_path, database, "seed_lot")
        expires, lapses_at = printed["seed_lot"]["expires_on"], printed["seed_lot"]["lapses_at"]

        assert "span_days" not in expires["range"]
        assert "span_days" not in lapses_at["range"]
        assert "span_days" not in printed["seed_lot"]["stops"]["parts"]["[*]"]["range"]
        assert expires["freshness"] == {"max_age_days": 0, "classification": "live"}

    def test_a_bound_outside_the_calendar_is_counted_exactly(self, tmp_path: Path) -> None:
        database = tmp_path / "garden.duckdb"
        con = duckdb.connect(str(database))
        con.execute(
            "CREATE TABLE far AS SELECT CASE WHEN i < 100 THEN DATE '2020-01-01' + i "
            "ELSE DATE '12000-01-01' END AS d FROM (SELECT CAST(j AS INTEGER) AS i FROM range(101) r(j)) gen",
        )
        con.execute(
            "CREATE TABLE bc AS SELECT make_date(-98 - i, 3, 15) AS d FROM (SELECT CAST(j AS INTEGER) AS i FROM range(100) r(j)) gen",
        )
        con.close()
        conn = ConnectionConfig(name="garden", adapter="duckdb", output=tmp_path / "prints")
        Engine(DuckdbAdapter({"database": str(database)}), conn, tmp_path).generate()
        printed = {
            table: yaml.safe_load(
                next((tmp_path / "prints").rglob(f"{table}/statistics.yaml")).read_text(
                    encoding="utf-8",
                ),
            )["columns"]["d"]
            for table in ("far", "bc")
        }

        assert printed["far"]["range"]["span_days"] == 3645120
        assert printed["bc"]["range"]["span_days"] == 36159
        assert printed["bc"]["freshness"]["classification"] == "dormant"

    def test_such_an_anchor_buckets_by_month_with_a_bucket_of_its_own(self, tmp_path: Path) -> None:
        database = tmp_path / "garden.duckdb"
        con = duckdb.connect(str(database))
        con.execute(
            "CREATE TABLE seed_lot AS SELECT i AS id, CASE WHEN i < 100 THEN DATE '2016-01-01' + i "
            "ELSE 'infinity'::DATE END AS expires_on FROM (SELECT CAST(j AS INTEGER) AS i FROM range(110) r(j)) gen",
        )
        con.close()
        _statistics(tmp_path, database, "seed_lot")

        timeline = yaml.safe_load(
            next((tmp_path / "prints").rglob("seed_lot/statistics.yaml")).read_text(
                encoding="utf-8",
            ),
        )["timeline"]

        assert timeline["unit"] == "month"
        assert timeline["buckets"][-1] == {"start": "infinity", "count": 10}


class TestAListedTemporalValueIsWrittenAsRangeWritesIt:
    """A value the driver cannot build is listed as the engine stores it, so a literal selects its rows."""

    def test_sentinels_the_calendar_edges_and_a_time_zone_offset(self, tmp_path: Path) -> None:
        database = tmp_path / "garden.duckdb"
        con = duckdb.connect(str(database))
        con.execute(
            """
            CREATE TABLE gauge AS SELECT
              CASE WHEN i % 3 <> 0 THEN 'infinity'::DATE ELSE DATE '2025-06-01' + i END AS sown,
              CASE WHEN i % 3 <> 0 THEN '-infinity'::TIMESTAMP_S
                ELSE CAST(TIMESTAMP '2025-06-01' + to_days(i) AS TIMESTAMP_S) END AS cut_at,
              CASE WHEN i % 2 = 0 THEN '-infinity'::DATE ELSE DATE '0001-01-01' END AS early,
              CASE WHEN i % 2 = 0 THEN 'infinity'::DATE ELSE DATE '9999-12-31' END AS late,
              CASE WHEN i % 2 = 0 THEN '0044-03-15 (BC)'::DATE ELSE '12000-01-01'::DATE END AS era,
              CASE WHEN i % 2 = 0 THEN '12000-01-01 00:00:00'::TIMESTAMP
                ELSE TIMESTAMP '2025-06-01 10:00:00' END AS era_at,
              CASE i % 3 WHEN 0 THEN '24:00:00+00'::TIMETZ WHEN 1 THEN '08:00:00+02'::TIMETZ
                ELSE '06:00:00+00'::TIMETZ END AS opens_tz,
              DATE '2025-06-01' + i % 2 AS plain
            FROM (SELECT CAST(j AS INTEGER) AS i FROM range(30) r(j)) gen
            """,
        )
        con.execute(
            "CREATE TABLE tally AS SELECT CASE WHEN i = 0 THEN '0044-03-15 (BC)'::DATE "
            "ELSE DATE '2025-01-01' + CAST(i AS INTEGER) END AS era FROM range(60) r(i)",
        )
        con.close()

        printed = _statistics(tmp_path, database, "gauge", "tally")
        columns = printed["gauge"]
        bc = printed["tally"]["era"]["range"]["min"]

        assert _listed(columns["sown"]) == sorted(
            [("infinity", 20), *((f"2025-06-{1 + i:02d}", 1) for i in range(0, 30, 3))],
        )
        assert _listed(columns["cut_at"]) == sorted(
            [("-infinity", 20), *((f"2025-06-{1 + i:02d}T00:00:00", 1) for i in range(0, 30, 3))],
        )
        assert _listed(columns["early"]) == [("-infinity", 15), ("0001-01-01", 15)]
        assert _listed(columns["late"]) == [("9999-12-31", 15), ("infinity", 15)]
        assert not any("spelling_of" in e for e in columns["late"]["values"])
        assert bc == "-43-03-15"
        assert _listed(columns["era"]) == [("-43-03-15", 15), ("12000-01-01", 15)]
        assert _listed(columns["era_at"]) == [
            ("12000-01-01T00:00:00", 15),
            ("2025-06-01T10:00:00", 15),
        ]
        assert _listed(columns["opens_tz"]) == [
            ("06:00:00Z", 10),
            ("08:00:00+02:00", 10),
            ("24:00:00Z", 10),
        ]
        assert _listed(columns["plain"]) == [("2025-06-01", 15), ("2025-06-02", 15)]
        assert "looks_like" not in columns["sown"].get("inferred", {})

        con = duckdb.connect(str(database), read_only=True)

        for name, sql_type in (("sown", "DATE"), ("cut_at", "TIMESTAMP_S"), ("late", "DATE")):
            for value, count in _listed(columns[name]):
                found = con.execute(
                    f"SELECT COUNT(*) FROM gauge WHERE {name} = CAST(? AS {sql_type})",
                    [value],
                ).fetchone()

                assert found == (count,), (name, value)

        con.close()

    def test_a_struct_field_and_an_array_element(self, tmp_path: Path) -> None:
        database = tmp_path / "garden.duckdb"
        con = duckdb.connect(str(database))
        con.execute(
            "CREATE TABLE orchard AS SELECT {'ends_on': CASE WHEN i % 3 <> 0 THEN 'infinity'::DATE "
            "ELSE DATE '2025-06-01' + CAST(i AS INTEGER) END} AS lease, "
            "[CASE WHEN i % 2 = 0 THEN 'infinity'::DATE ELSE DATE '2025-06-01' END] AS stops "
            "FROM range(30) r(i)",
        )
        con.close()

        columns = _statistics(tmp_path, database, "orchard")["orchard"]

        assert ("infinity", 20) in _listed(columns["lease"]["parts"][".ends_on"])
        assert ("infinity", 15) in _listed(columns["stops"]["parts"]["[*]"])


class TestTheStoredOffsetClock:
    """`TIME WITH TIME ZONE` keeps its stored offset and `24:00:00` survives (SPEC 2.2.4)."""

    @staticmethod
    def _rendered(literals: list[str]) -> list[str]:
        values = ", ".join(f"(TIMETZ '{v}')" for v in literals)
        sql = render_temporal("t.v", "TIME WITH TIME ZONE")
        rows = duckdb.connect().execute(f"SELECT {sql} FROM (VALUES {values}) t (v)").fetchall()

        return [row[0] for row in rows]

    def test_edge_values(self) -> None:
        assert self._rendered(
            [
                "24:00:00+00",
                "08:00:00+02",
                "12:00:00.5+05:30",
                "12:00:00+05:30:15",
                "00:00:00-00:30",
                "23:59:59.999999-15:59",
            ],
        ) == [
            "24:00:00Z",
            "08:00:00+02:00",
            "12:00:00.500000+05:30",
            "12:00:00+05:30:15",
            "00:00:00-00:30",
            "23:59:59.999999-15:59",
        ]

    @given(ZONED_CLOCKS)
    def test_it_spells_what_the_driver_spells(self, drawn: list[tuple[time, int]]) -> None:
        literals, expected = literals_and_spellings(drawn)

        assert self._rendered(literals) == expected
