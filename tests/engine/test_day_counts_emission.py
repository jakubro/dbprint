"""What the engine publishes as a temporal column's day counts beside a bound naming no instant
(SPEC 2.2.4): the span is dropped, an `infinity` maximum ages 0, a maximum with no age is unmeasured.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dbprint.adapters import ColumnStats, MockAdapter, Range
from dbprint.config import ConnectionConfig, ProfileConfig, RelationshipsProfile
from dbprint.config.project import RedactRule
from dbprint.engine import Engine
from tests._engine_run import artifact
from tests._prints import columns, mock_table


class TestADayCountBesideABoundNamingNoInstant:
    @pytest.mark.parametrize(
        ("low", "high", "sql_type", "span", "published"),
        [
            ("2016-01-01", "infinity", "date", 0, None),
            ("-infinity", "infinity", "timestamp", 7, None),
            ("0000-00-00", "2025-12-28", "date", 739978, None),
            ("2016-01-01", "2024-11-00", "date", 1034, None),
            ("2016-01-01", "2020-01-01", "date", 1461, 1461),
            ("08:00:00", "17:00:00", "time", 0, 0),
        ],
    )
    def test_the_span_is_published_only_between_two_instants(
        self,
        tmp_path: Path,
        low: str,
        high: str,
        sql_type: str,
        span: int,
        published: int | None,
    ) -> None:
        column = _generate(tmp_path, sql_type, Range(min=low, max=high, span_days=span))

        assert column["range"].get("span_days") == published

    @pytest.mark.parametrize(
        ("high", "sql_type", "freshness"),
        [
            ("infinity", "date", {"max_age_days": 0, "classification": "live"}),
            ("17:00:00", "time", {"max_age_days": 0, "classification": "live"}),
            ("2024-11-00", "date", None),
        ],
    )
    def test_the_age_follows_the_maximum(
        self,
        tmp_path: Path,
        high: str,
        sql_type: str,
        freshness: dict[str, Any] | None,
    ) -> None:
        column = _generate(tmp_path, sql_type, Range(min="2016-01-01", max=high, span_days=1))

        assert column.get("freshness") == freshness
        assert column.get("unmeasured") == (None if freshness else ["freshness"])

    def test_a_masked_column_follows_the_same_rule(self, tmp_path: Path) -> None:
        column = _generate(
            tmp_path,
            "date",
            Range(min="2016-01-01", max="infinity", span_days=0),
            redact=(RedactRule(columns=("*.expires_on",), with_="mask"),),
        )

        assert "span_days" not in column["range"]
        assert column["freshness"] == {"max_age_days": 0, "classification": "live"}


def _generate(
    tmp_path: Path,
    sql_type: str,
    rng: Range,
    *,
    redact: tuple[RedactRule, ...] = (),
) -> dict[str, Any]:
    stats = ColumnStats(
        sql_type=sql_type,
        nullable=False,
        null_count=0,
        null_rate=0.0,
        cardinality=200,
        cardinality_ratio=0.2,
        cardinality_method="exact",
        range=rng,
    )
    table = mock_table(
        "public.seed_lot",
        columns(("expires_on", sql_type)),
        {"expires_on": stats},
        row_count=1000,
    )
    conn = ConnectionConfig(
        name="w",
        adapter="postgres",
        output=tmp_path,
        profile=ProfileConfig(relationships=RelationshipsProfile(infer=False), redact=redact),
    )
    Engine(MockAdapter({"public.seed_lot": table}), conn, tmp_path).generate()

    return artifact(tmp_path / "w", "public.seed_lot")["columns"]["expires_on"]
