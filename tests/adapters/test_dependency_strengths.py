"""A published `strength` is a share (SPEC 2.2.6, 2.2.13): six decimals, never `1.0` while a pairing is extra."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from dbprint.adapters import statements
from dbprint.adapters.base import BaseStats
from dbprint.adapters.duckdb import DIALECT


@pytest.mark.parametrize(
    ("determinant", "joint", "strength"),
    [
        pytest.param(1_999_999, 2_000_000, 0.999999, id="one extra pairing never rounds onto 1.0"),
        pytest.param(20, 21, 0.952381, id="six decimals"),
        pytest.param(21, 21, 1.0, id="no extra pairing is exact"),
        pytest.param(22, 21, 1.0, id="a determinant count read apart from the joint one is capped"),
    ],
)
def test_a_strength_is_a_bounded_share(determinant: int, joint: int, strength: float) -> None:
    def execute(sql: str, params: Any = None, /) -> Any:
        return SimpleNamespace(fetchone=lambda: (joint,))

    got = statements.dependency_strengths(
        execute,
        DIALECT,
        "garden",
        {
            "herbarium_id": BaseStats(
                null_count=0,
                cardinality=determinant,
                cardinality_method="exact",
            ),
        },
        (("herbarium_id", "biome"),),
        {"herbarium_id": "herbarium_id", "biome": "biome"},
    )

    assert got == {("herbarium_id", "biome"): strength}
