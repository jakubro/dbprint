"""What the engine writes for a table's functional dependencies (SPEC 2.2.13).

The measurement belongs to the adapters (`probe_dependencies`, covered in
`tests/adapters/test_base_contract.py::TestProbeDependencies`); these cover candidate
selection, the strength threshold, and the skips that leave `dependencies` empty.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dbprint.adapters import (
    BaseStats,
    ColumnMeta,
    ColumnStats,
    MockAdapter,
    MockTable,
    TableCounts,
    TableScope,
)
from dbprint.config import ConnectionConfig, ProfileConfig, RelationshipsProfile, RuleConfig
from dbprint.engine import Engine
from tests._engine_run import artifact
from tests._prints import columns, mock_table


class TestCandidateSelection:
    @pytest.mark.parametrize(
        ("strengths", "emitted"),
        [
            pytest.param(
                {("status", "status_label"): 1.0},
                {("status", "status_label", 1.0)},
                id="a name-adjacent pair",
            ),
            pytest.param(
                {("rank", "biome"): 1.0},
                {("rank", "biome", 1.0)},
                id="a low-cardinality pair with unrelated names",
            ),
            pytest.param(
                {("biome", "rank"): 1.0, ("rank", "biome"): 1.0},
                {("rank", "biome", 1.0)},
                id="direction follows cardinality: biome (2) cannot determine rank (5)",
            ),
            pytest.param(
                {("status", "status_label"): 1.0, ("status_label", "status"): 1.0},
                {("status", "status_label", 1.0), ("status_label", "status", 1.0)},
                id="a cardinality tie tests both directions",
            ),
            pytest.param(
                {("status_id", "status"): 1.0},
                set(),
                id="a near-unique determinant is excluded",
            ),
            pytest.param(
                {("status", "status_constant"): 1.0},
                set(),
                id="a constant dependent is excluded",
            ),
            pytest.param(
                {("status", "status_note"): 1.0},
                set(),
                id="a null-bearing column never enters a pair",
            ),
            pytest.param(
                {("viability_pct", "rank"): 1.0},
                set(),
                id="an unrelated high-cardinality pair is never a candidate",
            ),
            pytest.param({("rank", "biome"): 0.3}, set(), id="a weak pairing is not reported"),
            pytest.param(
                {("rank", "biome"): 0.998},
                {("rank", "biome", 0.998)},
                id="a near dependency keeps its strength",
            ),
            pytest.param({}, set(), id="no dependency reports nothing"),
        ],
    )
    def test_a_pair_is_emitted_only_where_it_is_a_candidate_and_strong_enough(
        self,
        tmp_path: Path,
        strengths: dict[tuple[str, str], float],
        emitted: set[tuple[str, str, float]],
    ) -> None:
        payload = _generate(tmp_path, strengths=strengths)

        assert {
            (d["determinant"], d["dependent"], d["strength"]) for d in payload["dependencies"]
        } == emitted


class TestSkipConditions:
    @pytest.mark.parametrize(
        "extra",
        [{"sample": 0.5}, {"row_count": 0}],
        ids=["a narrowed read", "an empty table"],
    )
    def test_a_skipped_search_answers_empty_rather_than_failing(
        self,
        tmp_path: Path,
        extra: dict[str, Any],
    ) -> None:
        payload = _generate(tmp_path, strengths={("status", "status_label"): 1.0}, **extra)

        assert payload["dependencies"] == []
        assert "unmeasured" not in payload


class _ProbeFailingAdapter(MockAdapter):
    """Fails `probe_dependencies`, as a statement timeout on a wide table would."""

    def probe_dependencies(
        self,
        fqn: str,
        columns: list[ColumnMeta],
        counts: TableCounts,
        base: dict[str, BaseStats],
        candidates: tuple[tuple[str, str], ...],
        scope: TableScope | None = None,
    ) -> dict[tuple[str, str], float]:
        raise RuntimeError("simulated statement timeout")


class TestAFailedProbe:
    """SPEC 2.2.13: `[]` states the search ran and found nothing, so a run that could not ask
    must omit the block and name it instead - the two readings are not interchangeable.
    """

    def test_the_block_is_absent_and_named_unmeasured_and_the_table_still_profiles(
        self,
        tmp_path: Path,
    ) -> None:
        payload = _generate(
            tmp_path,
            strengths={("status", "status_label"): 1.0},
            adapter=_ProbeFailingAdapter,
        )

        assert "dependencies" not in payload
        assert payload["unmeasured"] == ["dependencies"]
        assert payload["columns"]["status"]["cardinality"] == 3


def _generate(
    tmp_path: Path,
    *,
    strengths: dict[tuple[str, str], float],
    sample: float | None = None,
    row_count: int = 10_000,
    adapter: type[MockAdapter] = MockAdapter,
) -> dict[str, Any]:
    rules = (
        (RuleConfig(profile={"read": {"tables": {"mode": "sample", "fraction": sample}}}),)
        if sample is not None
        else ()
    )
    conn = ConnectionConfig(
        name="w",
        adapter="postgres",
        output=tmp_path,
        rules=rules,
        profile=ProfileConfig(relationships=RelationshipsProfile(infer=False)),
    )
    fixture = _fixture(strengths, row_count)
    Engine(adapter(fixture), conn, tmp_path).generate()

    return artifact(tmp_path / "w", "public.wide")


# One column per candidate-selection rule: `status`/`status_label` name-adjacent at equal
# cardinality, `rank`/`biome` unrelated, `status_*` degenerate, `viability_pct` neither.
_CARDINALITIES = {
    "status": 3,
    "status_label": 3,
    "rank": 5,
    "biome": 2,
    "status_id": 9_999,
    "status_constant": 1,
    "status_note": 3,
    "viability_pct": 500,
}


def _fixture(strengths: dict[tuple[str, str], float], row_count: int) -> dict[str, MockTable]:
    def _column(name: str, *, null_count: int = 0) -> ColumnStats:
        cardinality = _CARDINALITIES[name]

        return ColumnStats(
            sql_type="text",
            nullable=null_count > 0,
            null_count=null_count,
            null_rate=null_count / row_count if row_count else 0.0,
            cardinality=cardinality,
            cardinality_ratio=cardinality / row_count if row_count else 0.0,
            cardinality_method="exact",
            values=(),
            values_coverage=1.0,
            distribution="uniform",
        )

    names = tuple(_CARDINALITIES)
    stats = {name: _column(name, null_count=(1 if name == "status_note" else 0)) for name in names}

    return {
        "public.wide": mock_table(
            "public.wide",
            columns(*((name, "text") for name in names)),
            stats,
            ddl="CREATE TABLE public.wide (placeholder text);\n",
            row_count=row_count,
            dependency_strengths=dict(strengths),
        ),
    }
