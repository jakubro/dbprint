"""What the engine writes and renders for a table's null census (SPEC 2.2.10).

The measurement is the adapters'; these cover the half after it - the block reaching the
artifact in schema shape, an absent census staying absent, and `dbprint context` telling a
reader the combinations are observed rather than enforced. Fixtures borrow the shipped
print's real censuses, except a capped one, which nothing ships.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dbprint.adapters import (
    BaseStats,
    ColumnMeta,
    ColumnStats,
    MockAdapter,
    MockTable,
    NullPattern,
    NullPatterns,
    StatisticsConfig,
    TableCounts,
    TableScope,
)
from dbprint.config import ConnectionConfig, ProfileConfig, RelationshipsProfile
from dbprint.conformance.statistics import check
from dbprint.engine import Engine
from tests._engine_run import artifact
from tests._prints import VAULT_COLUMNS, columns, exact_stats, mock_table


ACCESSION_NULL_PATTERNS = NullPatterns(
    patterns=(
        NullPattern(columns=("storage_temperature_c",), count=2353),
        NullPattern(columns=("storage_temperature_c", "traits"), count=147),
    ),
    coverage=1.0,
    coverage_method="measured",
)

TAXON_NULL_PATTERNS = NullPatterns(
    patterns=(
        NullPattern(columns=(), count=296),
        NullPattern(columns=("parent_taxon_id",), count=4),
    ),
    coverage=1.0,
    coverage_method="measured",
)


class TestEmission:
    def test_the_block_carries_the_coverage_and_every_combination_and_an_absent_census_leaves_no_key(
        self,
        tmp_path: Path,
    ) -> None:
        payload = _generate_accession(tmp_path / "accession", ACCESSION_NULL_PATTERNS)

        assert payload["null_patterns"] == {
            "coverage": 1.0,
            "coverage_method": "measured",
            "patterns": [
                {"columns": ["storage_temperature_c"], "count": 2353},
                {"columns": ["storage_temperature_c", "traits"], "count": 147},
            ],
        }
        assert "null_patterns" not in _generate_vault(tmp_path / "vault")


class _CensusFailingAdapter(MockAdapter):
    """Fails the grouped null scan, as a statement timeout on a wide table would."""

    def compute_null_patterns(
        self,
        fqn: str,
        columns: list[ColumnMeta],
        config: StatisticsConfig,
        counts: TableCounts,
        base: dict[str, BaseStats],
        scope: TableScope | None = None,
    ) -> NullPatterns | None:
        raise RuntimeError("simulated statement timeout")


class TestAFailedCensus:
    """An absent block asserts the table carries no nulls (SPEC 2.2.10), so a run whose scan
    failed says otherwise through the marker - and validates, where an unmarked absence does not.
    """

    def test_the_file_names_the_block_unmeasured_so_the_absence_raises_no_census_error(
        self,
        tmp_path: Path,
    ) -> None:
        payload = _generate(
            tmp_path,
            "seedbank.accession",
            _accession_fixture(ACCESSION_NULL_PATTERNS),
            adapter=_CensusFailingAdapter,
        )
        codes = {i.code for i in check(payload, "statistics.yaml", "seedbank.accession")}
        unmarked = {k: v for k, v in payload.items() if k != "unmeasured"}

        assert "null_patterns" not in payload
        assert payload["unmeasured"] == ["null_patterns"]
        assert "stats.null-patterns-absent-with-nulls" not in codes
        assert "stats.null-patterns-absent-with-nulls" in {
            i.code for i in check(unmarked, "statistics.yaml", "seedbank.accession")
        }


class TestTruncatedCoverageMethod:
    """A capped census - `coverage` short of 1.0 - carries no method (SPEC 2.2.10).

    Nothing shipped truncates, so this uses a structural fixture rather than a seedbank name
    for a shape it does not have.
    """

    def test_coverage_method_absent_leaves_no_key_behind(self, tmp_path: Path) -> None:
        census = NullPatterns(
            patterns=(NullPattern(columns=("b",), count=1),),
            coverage=0.5,
        )
        payload = _generate(tmp_path, "public.t", _structural_fixture(census))

        assert "coverage_method" not in payload["null_patterns"]


def _generate(
    tmp_path: Path,
    table_key: str,
    fixture: dict[str, MockTable],
    adapter: type[MockAdapter] = MockAdapter,
) -> dict[str, Any]:
    conn = ConnectionConfig(
        name="w",
        adapter="postgres",
        output=tmp_path,
        profile=ProfileConfig(relationships=RelationshipsProfile(infer=False)),
    )
    Engine(adapter(fixture), conn, tmp_path).generate()
    schema, name = table_key.split(".")

    return artifact(tmp_path / "w", f"{schema}.{name}")


def _generate_accession(tmp_path: Path, census: NullPatterns | None) -> dict[str, Any]:
    return _generate(tmp_path, "seedbank.accession", _accession_fixture(census))


def _generate_vault(tmp_path: Path) -> dict[str, Any]:
    return _generate(tmp_path, "seedbank.vault", _vault_fixture())


def _accession_fixture(census: NullPatterns | None) -> dict[str, MockTable]:
    """seedbank.accession's null-bearing columns.

    storage_temperature_c is unmeasured on every row; traits is opaque JSON absent on some.
    """

    return {
        "seedbank.accession": mock_table(
            "seedbank.accession",
            columns(
                ("accession_id", "bigint"),
                ("traits", "jsonb", True),
                ("storage_temperature_c", "numeric(4,1)", True),
            ),
            {
                "accession_id": ColumnStats(
                    sql_type="bigint",
                    nullable=False,
                    null_count=0,
                    null_rate=0.0,
                    cardinality=2500,
                    cardinality_ratio=1.0,
                    cardinality_method="exact",
                ),
                "traits": ColumnStats(
                    sql_type="jsonb",
                    nullable=True,
                    null_count=147,
                    null_rate=0.0588,
                    cardinality=161,
                    cardinality_ratio=0.0644,
                    cardinality_method="exact",
                ),
                "storage_temperature_c": ColumnStats(
                    sql_type="numeric(4,1)",
                    nullable=True,
                    null_count=2500,
                    null_rate=1.0,
                    cardinality=0,
                    cardinality_ratio=0.0,
                    cardinality_method="exact",
                    values=(),
                    values_coverage=1.0,
                    distribution="uniform",
                ),
            },
            ddl="CREATE TABLE seedbank.accession (\n"
            "    accession_id bigint NOT NULL,\n"
            "    traits jsonb,\n"
            "    storage_temperature_c numeric(4,1)\n"
            ");\n",
            null_patterns=census,
            row_count=2500,
        ),
    }


def _vault_fixture() -> dict[str, MockTable]:
    """seedbank.vault: every column is declared NOT NULL, so no census applies at all."""

    return {
        "seedbank.vault": mock_table(
            "seedbank.vault",
            VAULT_COLUMNS[:2],
            {
                "vault_id": exact_stats("integer", 8, 0.166667),
                "shelf_code": exact_stats("character varying(8)", 6, 0.125),
            },
            null_patterns=None,
            row_count=48,
        ),
    }


def _structural_fixture(census: NullPatterns) -> dict[str, MockTable]:
    """A placeholder shape for the one state nothing shipped exercises: a truncated census."""

    return {
        "public.t": mock_table(
            "public.t",
            columns(("a", "text", True), ("b", "text", True)),
            {
                "a": ColumnStats(
                    sql_type="text",
                    nullable=True,
                    null_count=0,
                    null_rate=0.0,
                    cardinality=1,
                    cardinality_ratio=1.0,
                    cardinality_method="exact",
                ),
                "b": ColumnStats(
                    sql_type="text",
                    nullable=True,
                    null_count=1,
                    null_rate=1.0,
                    cardinality=0,
                    cardinality_ratio=0.0,
                    cardinality_method="exact",
                ),
            },
            ddl="CREATE TABLE public.t (a text, b text);\n",
            null_patterns=census,
            row_count=1,
        ),
    }
