"""What the engine writes for a table's declared clustering/partitioning key (SPEC 2.2.11).

The introspection is the adapters'; these cover the half after it - the table block and the
per-column marker reaching the artifact consistently, and `dbprint context` naming the
columns to filter on without a reader opening the DDL.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from dbprint.adapters import (
    ColumnStats,
    MockAdapter,
    MockTable,
    PhysicalLayout,
    PhysicalLayoutKey,
)
from dbprint.config import ConnectionConfig, ProfileConfig, RelationshipsProfile
from dbprint.engine import Engine, GenerateRequest
from tests._engine_run import artifact
from tests._prints import columns, mock_table


CLUSTER = PhysicalLayout(
    mechanism="cluster",
    keys=(
        PhysicalLayoutKey(expression="vault_id", column="vault_id"),
        PhysicalLayoutKey(expression="logged_at::date", column="logged_at"),
    ),
)

PARTITION_ON_AN_EXPRESSION = PhysicalLayout(
    mechanism="partition",
    keys=(PhysicalLayoutKey(expression="date_trunc('day', logged_at)", column=None),),
)

SORT = PhysicalLayout(
    mechanism="sort",
    keys=(PhysicalLayoutKey(expression="vault_id", column="vault_id"),),
)


class TestEmission:
    @pytest.mark.parametrize(
        ("layout", "block", "marked"),
        [
            pytest.param(
                CLUSTER,
                {
                    "mechanism": "cluster",
                    "keys": [
                        {"expression": "vault_id", "column": "vault_id"},
                        {"expression": "logged_at::date", "column": "logged_at"},
                    ],
                },
                {"vault_id", "logged_at"},
                id="a cluster key carries every key in order and marks each recovered column",
            ),
            pytest.param(
                PARTITION_ON_AN_EXPRESSION,
                {
                    "mechanism": "partition",
                    "keys": [{"expression": "date_trunc('day', logged_at)"}],
                },
                set(),
                id="an expression naming no single column marks none",
            ),
            pytest.param(
                SORT,
                {"mechanism": "sort", "keys": [{"expression": "vault_id", "column": "vault_id"}]},
                {"vault_id"},
                id="a sort key is a third mechanism of the same shape",
            ),
            pytest.param(None, None, set(), id="an undeclared key leaves no block and no marker"),
        ],
    )
    def test_the_block_and_the_per_column_marker_reach_the_artifact_together(
        self,
        tmp_path: Path,
        layout: PhysicalLayout | None,
        block: dict[str, Any] | None,
        marked: set[str],
    ) -> None:
        payload = _generate(tmp_path, layout)

        assert payload.get("physical_layout") == block
        assert {n for n, c in payload["columns"].items() if c.get("physical_layout_key")} == marked


class _LayoutReadFailingAdapter(MockAdapter):
    """Fails `introspect_physical_layout`, as a missing catalog grant would."""

    def introspect_physical_layout(self, fqn: str) -> PhysicalLayout | None:
        raise RuntimeError("simulated catalog failure")


class TestAFailedRead:
    """SPEC 2.2.11 reads an absent block as "not clustered", so a run that could not look must
    say so - and a later run must not then report the real key as newly declared.
    """

    def test_a_failed_read_names_the_block_unmeasured_where_a_measured_run_names_nothing(
        self,
        tmp_path: Path,
    ) -> None:
        failed = _generate(tmp_path / "failed", CLUSTER, adapter=_LayoutReadFailingAdapter)
        measured = _generate(tmp_path / "measured", CLUSTER)

        assert "physical_layout" not in failed
        assert failed["unmeasured"] == ["physical_layout"]
        assert "unmeasured" not in measured

    def test_the_next_run_reports_no_drift_against_a_failed_one_but_a_real_loss_still_fires(
        self,
        tmp_path: Path,
    ) -> None:
        """The baseline is hydrated from the artifact, so only its own marker tells a failed read
        from a key that was really dropped.
        """

        def drift(root: Path) -> list[str]:
            diff = yaml.safe_load((root / "w" / "diff.yaml").read_text())

            return [c["kind"] for c in diff["changes"] if c["kind"] == "physical_layout_changed"]

        _generate(tmp_path / "failed", CLUSTER, adapter=_LayoutReadFailingAdapter)
        _regenerate(tmp_path / "failed", CLUSTER)
        _generate(tmp_path / "measured", CLUSTER)
        _regenerate(tmp_path / "measured", None)

        assert drift(tmp_path / "failed") == []
        assert drift(tmp_path / "measured") == ["physical_layout_changed"]


def _generate(
    tmp_path: Path,
    layout: PhysicalLayout | None,
    adapter: type[MockAdapter] = MockAdapter,
) -> dict[str, Any]:
    Engine(adapter(_fixture(layout)), _conn(tmp_path), tmp_path).generate()

    return artifact(tmp_path / "w", "seedbank.specimen_loan")


def _regenerate(tmp_path: Path, layout: PhysicalLayout | None) -> dict[str, Any]:
    """Re-profile over a committed print and read the diff that second run wrote."""

    Engine(MockAdapter(_fixture(layout)), _conn(tmp_path), tmp_path).generate(
        GenerateRequest(force=True),
    )

    return yaml.safe_load((tmp_path / "w" / "diff.yaml").read_text())


def _conn(tmp_path: Path) -> ConnectionConfig:
    return ConnectionConfig(
        name="w",
        adapter="postgres",
        output=tmp_path,
        profile=ProfileConfig(relationships=RelationshipsProfile(infer=False)),
    )


def _fixture(layout: PhysicalLayout | None) -> dict[str, MockTable]:
    """A three-column table; `vault_id`/`logged_at` are the declared key, `condition` is not."""

    def _column() -> ColumnStats:
        return ColumnStats(
            sql_type="text",
            nullable=False,
            null_count=0,
            null_rate=0.0,
            cardinality=4,
            cardinality_ratio=0.04,
            cardinality_method="exact",
            values=(),
            values_coverage=1.0,
            distribution="uniform",
        )

    return {
        "seedbank.specimen_loan": mock_table(
            "seedbank.specimen_loan",
            columns(("vault_id", "text"), ("logged_at", "text"), ("condition", "text")),
            {
                "vault_id": _column(),
                "logged_at": _column(),
                "condition": _column(),
            },
            ddl="CREATE TABLE seedbank.specimen_loan (vault_id text, logged_at text, condition text);\n",
            physical_layout=layout,
            row_count=100,
        ),
    }
