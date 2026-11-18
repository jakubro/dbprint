"""What the engine writes and renders for a column's `populated` window (SPEC 2.2.4) - the
grouped statement belongs to the adapters; these cover the anchor reuse, suppression and skips.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dbprint.adapters import (
    ColumnStats,
    MockAdapter,
    MockTable,
    Range,
)
from dbprint.config import (
    ConnectionConfig,
    ProfileConfig,
    RelationshipsProfile,
    RuleConfig,
    TimelineProfile,
)
from dbprint.engine import Engine
from tests._engine_run import artifact
from tests._prints import columns, mock_table


class TestAnchorReuse:
    @pytest.mark.parametrize(
        "kwargs",
        [
            pytest.param({"compute_timeline": False}, id="timeline switched off"),
            pytest.param({"sample": 0.5}, id="a narrowed read"),
            pytest.param({"anchor_sql_type": "text"}, id="no temporal anchor column"),
            pytest.param({"added_later_null_count": 0}, id="a fully populated column"),
            pytest.param({"added_later_null_count": 200}, id="an all-null column"),
        ],
    )
    def test_populated_is_absent_wherever_it_cannot_be_stated(
        self,
        tmp_path: Path,
        kwargs: dict[str, Any],
    ) -> None:
        payload = _generate(tmp_path, **kwargs)

        assert "populated" not in payload["columns"]["added_later"]

    def test_an_eligible_column_carries_its_window_and_the_anchor_none(
        self,
        tmp_path: Path,
    ) -> None:
        columns_ = _generate(tmp_path)["columns"]

        assert columns_["added_later"]["populated"] == {
            "from": "2026-03-04T00:00:00",
            "to": "2026-08-27T00:00:00",
        }
        assert columns_["abandoned"]["populated"] != columns_["added_later"]["populated"]
        assert "populated" not in columns_["created_at"]


def _generate(
    tmp_path: Path,
    *,
    row_count: int = 200,
    added_later_null_count: int = 40,
    anchor_sql_type: str = "timestamp",
    sample: float | None = None,
    compute_timeline: bool = True,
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
        profile=ProfileConfig(
            relationships=RelationshipsProfile(infer=False),
            timeline=TimelineProfile(enabled=compute_timeline),
        ),
    )
    fixture = _fixture(
        row_count=row_count,
        added_later_null_count=added_later_null_count,
        anchor_sql_type=anchor_sql_type,
    )
    Engine(MockAdapter(fixture), conn, tmp_path).generate()

    return artifact(tmp_path / "w", "fixture.backfilled")


def _fixture(
    *,
    row_count: int,
    added_later_null_count: int,
    anchor_sql_type: str,
) -> dict[str, MockTable]:
    is_temporal = anchor_sql_type == "timestamp"
    created_at = ColumnStats(
        sql_type=anchor_sql_type,
        nullable=False,
        null_count=0,
        null_rate=0.0,
        cardinality=200,
        cardinality_ratio=1.0,
        cardinality_method="exact",
        range=(
            Range(min="2024-01-01T00:00:00Z", max="2026-08-27T00:00:00Z", span_days=970)
            if is_temporal
            else None
        ),
    )

    def subject(null_count: int) -> ColumnStats:
        return ColumnStats(
            sql_type="text",
            nullable=null_count > 0,
            null_count=null_count,
            null_rate=null_count / row_count if row_count else 0.0,
            cardinality=200,
            cardinality_ratio=200 / row_count if row_count else 0.0,
            cardinality_method="exact",
        )

    table = mock_table(
        "fixture.backfilled",
        columns(
            ("created_at", anchor_sql_type),
            ("added_later", "text", True),
            ("abandoned", "text", True),
        ),
        {
            "created_at": created_at,
            "added_later": subject(added_later_null_count),
            "abandoned": subject(40),
        },
        ddl="CREATE TABLE fixture.backfilled (created_at timestamp, added_later text, "
        "abandoned text);\n",
        row_count=row_count,
        timeline_buckets={"created_at": (("2024-01-01T00:00:00", row_count),)}
        if is_temporal
        else {},
        populated_windows={
            "added_later": ("2026-03-04T00:00:00", "2026-08-27T00:00:00"),
            "abandoned": ("2024-01-01T00:00:00", "2024-06-01T00:00:00"),
        },
    )

    return {"fixture.backfilled": table}
