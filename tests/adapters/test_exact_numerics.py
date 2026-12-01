"""An exact number is published exactly by every adapter: one cell rule, one rounding rule.

Exact decimals past binary64, read back from every substrate.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any, LiteralString, cast

import duckdb
import pytest
import yaml

from dbprint.adapters import DuckdbAdapter, StatisticsConfig
from dbprint.config import ProfileConfig, SketchesProfile
from dbprint.config.project import ConnectionConfig
from dbprint.engine import Engine, GenerateRequest
from dbprint.engine.yaml_dumper import dump_yaml
from tests.adapters.conftest import SQL_PARAMS, _adapter_factory_for, _mysql_exec_many
from tests.conftest import pg_connect


_ROWS = 60
_ID_BASE = 2**64
_STOCK_BASE = Decimal("12345678901234.567891")
_MASS_STEP = Decimal("1E-18")


@pytest.mark.parametrize("vendor", SQL_PARAMS)
def test_exact_decimals_survive_every_substrate(
    vendor: str,
    request: pytest.FixtureRequest,
) -> None:
    _SEEDERS[vendor](request, _TYPES[vendor])
    adapter = _adapter_factory_for(request, vendor)()
    fqn = next(
        t.fqn for t in adapter.list_tables(include=["*"], exclude=[]) if t.fqn.endswith(".lot")
    )
    columns = adapter.introspect_columns(fqn)
    _, stats = adapter.compute_statistics(fqn, columns, StatisticsConfig(), frozenset())
    adapter.close()

    ids = {_ID_BASE + i for i in range(_ROWS)}
    grades = {Decimal(-20) + Decimal("0.5") * (i % 10) for i in range(_ROWS)}
    listed = {name: [v.value for v in stats[name].values or ()] for name in stats}

    assert {type(v) for v in listed["n"]} == {int}
    assert all(not isinstance(v, str) for v in listed["grade"])

    if vendor == "bigquery":
        return  # the emulator decodes NUMERIC and BIGNUMERIC as float (measured)

    if vendor == "sqlite":
        return  # SQLite stores a decimal past 15 significant digits as a binary64 REAL

    masses = {1 + _MASS_STEP * i for i in range(_ROWS)}
    stock = stats["stock"]

    assert set(listed["accession_id"]) <= ids and len(set(listed["accession_id"])) == len(
        listed["accession_id"],
    )
    assert {type(v) for v in listed["accession_id"]} == {int}
    assert set(listed["mass"]) <= masses and len(set(listed["mass"])) == len(listed["mass"])
    assert set(listed["grade"]) == grades
    assert stock.range is not None
    assert (stock.range.min, stock.range.max) == (_STOCK_BASE, _STOCK_BASE + _ROWS - 1)
    assert stock.sum == sum(_STOCK_BASE + i for i in range(_ROWS))
    assert stats["mass"].range is not None
    assert (stats["mass"].range.min, stats["mass"].range.max) == (1, Decimal("1.000001"))

    written = dump_yaml({name: listed[name] for name in ("accession_id", "mass", "grade")})
    assert yaml.load(written, Loader=_DigitLoader) == {
        name: listed[name] for name in ("accession_id", "mass", "grade")
    }


class _DigitLoader(yaml.SafeLoader):
    pass


_DigitLoader.add_constructor(
    "tag:yaml.org,2002:float",
    lambda loader, node: Decimal(loader.construct_scalar(node)),
)


_TYPES: dict[str, dict[str, str]] = {
    "postgres": {
        "id": "numeric(20,0)",
        "mass": "numeric(38,18)",
        "stock": "numeric(38,6)",
        "grade": "numeric(4,1)",
        "n": "integer",
    },
    "redshift": {
        "id": "numeric(20,0)",
        "mass": "numeric(38,18)",
        "stock": "numeric(38,6)",
        "grade": "numeric(4,1)",
        "n": "integer",
    },
    "mysql": {
        "id": "decimal(20,0)",
        "mass": "decimal(38,18)",
        "stock": "decimal(38,6)",
        "grade": "decimal(4,1)",
        "n": "int",
    },
    "duckdb": {
        "id": "DECIMAL(20,0)",
        "mass": "DECIMAL(38,18)",
        "stock": "DECIMAL(38,6)",
        "grade": "DECIMAL(4,1)",
        "n": "INTEGER",
    },
    "snowflake": {
        "id": "DECIMAL(20,0)",
        "mass": "DECIMAL(38,18)",
        "stock": "DECIMAL(38,6)",
        "grade": "DECIMAL(4,1)",
        "n": "INTEGER",
    },
    "clickhouse": {
        "id": "Decimal(20, 0)",
        "mass": "Decimal(38, 18)",
        "stock": "Decimal(38, 6)",
        "grade": "Decimal(4, 1)",
        "n": "Int32",
    },
    "databricks": {
        "id": "DECIMAL(20,0)",
        "mass": "DECIMAL(38,18)",
        "stock": "DECIMAL(38,6)",
        "grade": "DECIMAL(4,1)",
        "n": "INT",
    },
    "sqlite": {
        "id": "DECIMAL(20,0)",
        "mass": "DECIMAL(38,18)",
        "stock": "DECIMAL(38,6)",
        "grade": "DECIMAL(4,1)",
        "n": "INTEGER",
    },
    "bigquery": {
        "id": "BIGNUMERIC",
        "mass": "BIGNUMERIC",
        "stock": "NUMERIC",
        "grade": "NUMERIC",
        "n": "INT64",
    },
}


def _create(types: dict[str, str], table: str, suffix: str = "") -> str:
    return (
        f"CREATE TABLE {table} (accession_id {types['id']}, mass {types['mass']}, "
        f"stock {types['stock']}, grade {types['grade']}, n {types['n']}){suffix}"
    )


def _insert(types: dict[str, str], table: str) -> str:
    def cast(text: object, kind: str) -> str:
        return f"CAST('{text}' AS {types[kind]})"

    rows = ", ".join(
        f"({cast(_ID_BASE + i, 'id')}, {cast(1 + _MASS_STEP * i, 'mass')}, "
        f"{cast(_STOCK_BASE + i, 'stock')}, {cast(Decimal(-20) + Decimal('0.5') * (i % 10), 'grade')}, "
        f"{i % 5})"
        for i in range(_ROWS)
    )

    return f"INSERT INTO {table} VALUES {rows}"


def _seed_duckdb(request: pytest.FixtureRequest, types: dict[str, str]) -> None:
    con = request.getfixturevalue("duckdb_native_connection")
    con.execute(_create(types, "seedbank.lot"))
    con.execute(_insert(types, "seedbank.lot"))


def _seed_sqlite(request: pytest.FixtureRequest, types: dict[str, str]) -> None:
    con = request.getfixturevalue("sqlite_native_connection")
    con.execute(_create(types, "lot"))
    con.execute(_insert(types, "lot"))


def _seed_snowflake(request: pytest.FixtureRequest, types: dict[str, str]) -> None:
    shim = request.getfixturevalue("snowflake_duckdb_connection")
    shim.execute(_create(types, "seedbank.lot"))
    shim.execute(_insert(types, "seedbank.lot"))


def _seed_postgres(request: pytest.FixtureRequest, types: dict[str, str]) -> None:

    creds = request.getfixturevalue("postgres_test_db")

    with pg_connect(creds) as conn:
        conn.execute(cast(LiteralString, _create(types, "seedbank.lot")))
        conn.execute(cast(LiteralString, _insert(types, "seedbank.lot")))
        conn.execute("ANALYZE")


def _seed_redshift(request: pytest.FixtureRequest, types: dict[str, str]) -> None:
    shim = request.getfixturevalue("redshift_postgres_connection")
    shim.execute(_create(types, "seedbank.lot"))
    shim.execute(_insert(types, "seedbank.lot"))
    shim.execute("ANALYZE")


def _seed_mysql(request: pytest.FixtureRequest, types: dict[str, str]) -> None:
    creds = request.getfixturevalue("mysql_test_db")
    statements = [_create(types, "lot"), _insert(types, "lot"), "ANALYZE TABLE lot"]
    _mysql_exec_many(int(creds["port"]), creds["database"], statements)


def _seed_clickhouse(request: pytest.FixtureRequest, types: dict[str, str]) -> None:
    cursor = request.getfixturevalue("clickhouse_native_connection")
    cursor.execute(_create(types, "seedbank.lot", " ENGINE = Memory"))
    cursor.execute(_insert(types, "seedbank.lot"))


def _seed_databricks(request: pytest.FixtureRequest, types: dict[str, str]) -> None:
    cursor = request.getfixturevalue("databricks_test_schema")
    cursor.execute(_create(types, "lot", " USING DELTA"))
    cursor.execute(_insert(types, "lot"))


def _seed_bigquery(request: pytest.FixtureRequest, types: dict[str, str]) -> None:
    cursor, dataset = request.getfixturevalue("bigquery_test_dataset")
    table = f"`dbprint-test`.`{dataset}`.lot"
    cursor.execute(_create(types, table))
    cursor.execute(_insert(types, table))


_SEEDERS: dict[str, Any] = {
    "bigquery": _seed_bigquery,
    "clickhouse": _seed_clickhouse,
    "databricks": _seed_databricks,
    "duckdb": _seed_duckdb,
    "mysql": _seed_mysql,
    "postgres": _seed_postgres,
    "redshift": _seed_redshift,
    "snowflake": _seed_snowflake,
    "sqlite": _seed_sqlite,
}


def test_a_rerun_over_unchanged_decimals_reports_no_change_and_keeps_every_digit(
    tmp_path: Path,
) -> None:
    database = tmp_path / "garden.duckdb"
    con = duckdb.connect(str(database))
    con.execute(_create(_TYPES["duckdb"], "lot"))
    con.execute(_insert(_TYPES["duckdb"], "lot"))
    con.close()
    conn = ConnectionConfig(
        name="garden",
        adapter="duckdb",
        output=tmp_path / "prints",
        profile=ProfileConfig(sketches=SketchesProfile(columns="all")),
    )

    for _ in range(2):
        Engine(DuckdbAdapter({"database": str(database)}), conn, tmp_path).generate(
            GenerateRequest(force=True),
        )

    table_dir = tmp_path / "prints" / "garden" / "garden" / "main" / "lot"
    text = (table_dir / "statistics.yaml").read_text(encoding="utf-8")
    changes = yaml.safe_load((tmp_path / "prints" / "garden" / "diff.yaml").read_text())["changes"]

    assert "sketch:" in text
    assert str(1 + _MASS_STEP * 19) in text
    assert [c for c in changes if c["kind"] == "statistic_changed"] == []
    assert "lot" not in {
        c.get("table", "").rsplit(".", 1)[-1] for c in changes if c["kind"] == "table_added"
    }
