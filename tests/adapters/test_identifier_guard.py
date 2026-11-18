"""Identifier folding, quoting and refusals, proved on the engines that can hold the spellings."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal, LiteralString, cast

import duckdb
import pytest
from hypothesis import given
from hypothesis import strategies as st

from dbprint.adapters import (
    ClickhouseAdapter,
    DuckdbAdapter,
    PostgresAdapter,
    RedshiftAdapter,
    SnowflakeAdapter,
    identifiers,
)
from dbprint.adapters.base import Adapter, materialized_name, seed_from_fqn
from dbprint.adapters.dialect import Dialect
from dbprint.adapters.identifiers import IdentifierRejected
from dbprint.cli.adapter_registry import ADAPTERS
from dbprint.config import TablesConfig
from dbprint.config.project import ConnectionConfig
from dbprint.engine import EXIT_PARTIAL, Engine
from tests.adapters.conftest import SnowflakeDialectShim
from tests.conftest import pg_connect


@given(st.text(), st.sampled_from(['"', "`"]))
def test_unquote_inverts_quote(name: str, mark: Literal['"', "`"]) -> None:
    dialect = Dialect(vendor="postgres", paramstyle="pyformat", quote_char=mark)

    assert identifiers.unquote(identifiers.quote(name, dialect), dialect) == name


@pytest.mark.parametrize("name", ["Code", "lot", "(lower(Code))", '"half'])
def test_unquote_leaves_a_name_without_the_quote_pair(name: str) -> None:
    dialect = Dialect(vendor="duckdb", paramstyle="qmark", quote_char='"')

    assert identifiers.unquote(name, dialect) == name


_SEED_PINS = [
    (
        "snowflake",
        ("GARDEN", "SEEDBANK", "Accession"),
        226508143,
        "dbprint_sample_1f3326310d803d6f",
    ),
    (
        "postgres",
        ("garden", "Seedbank", "Accession"),
        226508143,
        "dbprint_sample_1f3326310d803d6f",
    ),
    ("mysql", ("Seedbank", "Accession"), 991638664, "dbprint_sample_ed8a3f483b1b3488"),
    ("bigquery", ("Seedbank", "Accession"), 991638664, "dbprint_sample_ed8a3f483b1b3488"),
    ("clickhouse", ("Seedbank", "Accession"), 991638664, "dbprint_sample_ed8a3f483b1b3488"),
    (
        "redshift",
        ("garden", "Seedbank", "Accession"),
        226508143,
        "dbprint_sample_1f3326310d803d6f",
    ),
    (
        "duckdb",
        ("Garden", "Seedbank", "Accession"),
        226508143,
        "dbprint_sample_1f3326310d803d6f",
    ),
    (
        "databricks",
        ("Garden", "Seedbank", "Accession"),
        226508143,
        "dbprint_sample_1f3326310d803d6f",
    ),
    ("sqlite", ("main", "Accession"), 1262507218, "dbprint_sample_d02db5cf4b4054d2"),
]


@pytest.mark.parametrize(("vendor", "physical", "seed", "sample"), _SEED_PINS)
def test_seeds_and_sample_names_read_the_folded_path(
    vendor: str,
    physical: tuple[str, ...],
    seed: int,
    sample: str,
) -> None:
    module = __import__(ADAPTERS[vendor].__module__.rsplit(".", 1)[0], fromlist=["DIALECT"])
    identity = identifiers.Identity.of(physical, module.DIALECT)

    assert (seed_from_fqn(identity.fqn, 2**31), materialized_name(identity.fqn)) == (seed, sample)


def test_a_case_colliding_column_pair_refuses_its_table_on_a_case_sensitive_engine(
    clickhouse_native_connection: Any,
    tmp_path: Path,
) -> None:
    cursor = clickhouse_native_connection
    cursor.execute(
        "CREATE TABLE seedbank.plot (id Int32, `Status` String, `status` Nullable(String)) "
        "ENGINE = MergeTree ORDER BY id",
    )
    cursor.execute("INSERT INTO seedbank.plot VALUES (1, 'open', NULL), (2, 'open', 'kept')")
    adapter = ClickhouseAdapter(
        {"host": "chdb", "database": "seedbank"},
        cursor_factory=lambda _params: cursor,
    )
    conn = ConnectionConfig(name="garden", adapter="clickhouse", output=tmp_path / "prints")

    result = Engine(adapter, conn, tmp_path).generate()

    failure = next(t for t in result.tables if t.fqn == "seedbank.plot")
    assert failure.status == "failed"
    assert "Column identifier rejected: seedbank.plot.status" in (failure.error or "")
    assert any(t.status == "ok" for t in result.tables)
    assert result.exit_code == EXIT_PARTIAL


@pytest.mark.parametrize("vendor", ["postgres", "redshift"])
def test_a_case_colliding_column_pair_is_refused_through_the_real_adapter(
    vendor: str,
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> None:
    statements = [
        'CREATE TABLE seedbank.plot (id int, "Status" text, status text)',
        "INSERT INTO seedbank.plot VALUES (1, 'open', NULL), (2, 'open', 'kept')",
    ]

    adapter: Adapter

    if vendor == "postgres":
        creds = request.getfixturevalue("postgres_test_db")
        with pg_connect(creds) as conn:
            for statement in statements:
                conn.execute(cast(LiteralString, statement))

        adapter = PostgresAdapter(creds)
    else:
        shim = request.getfixturevalue("redshift_postgres_connection")
        for statement in statements:
            shim.execute(statement)

        adapter = RedshiftAdapter(
            {"host": "redshift", "database": "seedbank", "user": "test", "password": "test"},
            cursor_factory=lambda _p: shim,
        )

    conn = ConnectionConfig(
        name="garden",
        adapter=cast(Any, vendor),
        output=tmp_path / "prints",
        tables=TablesConfig(include=("*.seedbank.plot", "*.seedbank.herbarium")),
    )

    result = Engine(adapter, conn, tmp_path).generate()

    statuses = {t.fqn.rsplit(".", 1)[-1]: t for t in result.tables}
    assert statuses["plot"].status == "failed"
    assert "Column identifier rejected" in (statuses["plot"].error or "")
    assert statuses["herbarium"].status == "ok"
    assert result.exit_code == EXIT_PARTIAL


_ARITY = {
    "bigquery": 2,
    "clickhouse": 2,
    "databricks": 3,
    "duckdb": 3,
    "mysql": 2,
    "postgres": 3,
    "redshift": 3,
    "snowflake": 3,
    "sqlite": 2,
}


@pytest.mark.parametrize(
    ("vendor", "level"),
    [(vendor, level) for vendor, arity in sorted(_ARITY.items()) for level in range(arity)],
)
def test_a_period_in_any_segment_is_refused_by_its_own_reason(vendor: str, level: int) -> None:
    module = __import__(ADAPTERS[vendor].__module__.rsplit(".", 1)[0], fromlist=["DIALECT"])
    physical = ["garden", "seedbank", "beds"][-_ARITY[vendor] :]
    physical[level] = f"{physical[level]}.v2"
    identity = identifiers.Identity.of(tuple(physical), module.DIALECT)
    meta = identifiers.table_meta(tuple(physical), "table")

    with pytest.raises(IdentifierRejected) as rejected:
        identifiers.enforce_table_identifiers([(meta, identity.parts)])

    assert "Reason: contains-period" in str(rejected.value)
    assert f"Detail: '{physical[level]}'" in str(rejected.value)


@pytest.mark.parametrize("dotted", ['"beds.v2"', '"plots.old".rows'], ids=["table", "schema"])
def test_a_dotted_duckdb_name_refuses_the_run_before_anything_is_written(
    tmp_path: Path,
    dotted: str,
) -> None:
    database = tmp_path / "garden.duckdb"
    con = duckdb.connect(str(database))
    con.execute("CREATE TABLE beds (id INTEGER)")
    con.execute('CREATE SCHEMA "plots.old"')
    con.execute(f"CREATE TABLE {dotted} (id INTEGER)")
    con.close()
    conn = ConnectionConfig(name="garden", adapter="duckdb", output=tmp_path / "prints")

    result = Engine(DuckdbAdapter({"database": str(database)}), conn, tmp_path).generate()

    assert result.exit_code == 1
    assert "Reason: contains-period" in (result.error or "")
    assert not (tmp_path / "prints").exists() or not any((tmp_path / "prints").rglob("*.yaml"))


def test_a_dotted_clickhouse_table_is_refused_on_the_real_catalog(
    clickhouse_native_connection: Any,
) -> None:
    cursor = clickhouse_native_connection
    cursor.execute("CREATE TABLE seedbank.`beds.v2` (id Int32) ENGINE = MergeTree ORDER BY id")
    adapter = ClickhouseAdapter(
        {"host": "chdb", "database": "seedbank"},
        cursor_factory=lambda _params: cursor,
    )
    adapter.connect()

    with pytest.raises(IdentifierRejected, match=re.escape("Detail: 'beds.v2'")):
        adapter.list_tables(include=["*"], exclude=[])


@pytest.mark.parametrize(
    ("schema", "create", "fqn", "name_string"),
    [
        (
            "seedbank",
            "CREATE TABLE seedbank.accession (id INTEGER)",
            "memory.seedbank.accession",
            '''"memory"."seedbank"."accession"''',
        ),
        (
            "seedbank",
            'CREATE TABLE seedbank."Accession" (id INTEGER)',
            "memory.seedbank.accession",
            '''"memory"."seedbank"."Accession"''',
        ),
        (
            "seedbank",
            'CREATE TABLE seedbank."seed-lot" (id INTEGER)',
            "memory.seedbank.seed-lot",
            '''"memory"."seedbank"."seed-lot"''',
        ),
        (
            '"Seedbank"',
            'CREATE TABLE "Seedbank".accession (id INTEGER)',
            "memory.seedbank.accession",
            '''"memory"."Seedbank"."accession"''',
        ),
        (
            "seedbank",
            'CREATE VIEW seedbank."lot_view" AS SELECT 1 AS id',
            "memory.seedbank.lot_view",
            '''"memory"."seedbank"."lot_view"''',
        ),
    ],
    ids=["lowercase", "mixed-case-table", "hyphenated-table", "mixed-case-schema", "quoted-view"],
)
def test_snowflake_reads_ddl_by_a_quoted_name_string(
    schema: str,
    create: str,
    fqn: str,
    name_string: str,
) -> None:
    con = duckdb.connect(":memory:")
    con.execute(f"CREATE SCHEMA {schema}")
    con.execute(create)
    recorder = _Recorder(SnowflakeDialectShim(con))
    adapter = SnowflakeAdapter(
        {"account": "a", "user": "u", "password": "p", "warehouse": "w", "role": "r"},
        cursor_factory=lambda _params: recorder,
    )
    adapter.connect()
    adapter.list_tables(include=["*"], exclude=[])

    ddl = adapter.extract_ddl(fqn)

    assert ddl.startswith("CREATE")
    assert any(f"'{name_string}'" in sql for sql in recorder.statements)


class _Recorder:
    def __init__(self, real: Any) -> None:
        self._real = real
        self.statements: list[str] = []

    def execute(self, sql: object, params: object = None) -> _Recorder:
        self.statements.append(str(sql))
        self._real.execute(sql, params)

        return self

    def fetchall(self) -> Any:
        return self._real.fetchall()

    def fetchone(self) -> Any:
        return self._real.fetchone()

    def close(self) -> None:
        self._real.close()
