"""What the engine writes and renders for a table's `timeline` (SPEC 2.2.16) - the grouped
statement belongs to the adapters; these cover the anchor rule, adaptive unit and skips.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dbprint.adapters import (
    ColumnStats,
    MockAdapter,
    MockTable,
    PhysicalLayout,
    PhysicalLayoutKey,
    Range,
)
from dbprint.config import (
    ConnectionConfig,
    ProfileConfig,
    RelationshipsProfile,
    RuleConfig,
    TimelineProfile,
)
from dbprint.config.project import RedactRule
from dbprint.conformance import validate_print
from dbprint.engine import Engine
from tests._engine_run import artifact
from tests._prints import columns, mock_table


class TestAnchorSelection:
    @pytest.mark.parametrize(
        ("spec", "extra", "anchor"),
        [
            pytest.param(
                {"created_at": ("timestamp", 0, 200), "clustered_at": ("timestamp", 500, 200)},
                {
                    "physical_layout": PhysicalLayout(
                        mechanism="cluster",
                        keys=(PhysicalLayoutKey(expression="clustered_at", column="clustered_at"),),
                    ),
                    "timeline_buckets": {"clustered_at": (("2024-01-01T00:00:00", 5),)},
                },
                "clustered_at",
                id="the physical layout key wins over a lower null rate",
            ),
            pytest.param(
                {"created_at": ("timestamp", 100, 200), "updated_at": ("timestamp", 50, 200)},
                {"timeline_buckets": {"updated_at": (("2024-01-01T00:00:00", 5),)}},
                "updated_at",
                id="the lowest null rate wins",
            ),
            pytest.param(
                {"a_col": ("timestamp", 0, 100), "b_col": ("timestamp", 0, 300)},
                {"timeline_buckets": {"b_col": (("2024-01-01T00:00:00", 5),)}},
                "b_col",
                id="ties break on higher cardinality",
            ),
            pytest.param(
                {"zeta": ("timestamp", 0, 200), "alpha": ("timestamp", 0, 200)},
                {"timeline_buckets": {"alpha": (("2024-01-01T00:00:00", 5),)}},
                "alpha",
                id="ties break lexicographically on the column name",
            ),
            pytest.param(
                {"secret_at": ("timestamp", 0, 200)},
                {"redact": (RedactRule(columns=("*.secret_at",), with_="mask"),)},
                None,
                id="a redacted temporal column is never chosen",
            ),
            pytest.param(
                {"clock_only": ("time", 0, 200)},
                {},
                None,
                id="a time-only column never qualifies",
            ),
            pytest.param(
                {"name": ("text", 0, 300)},
                {},
                None,
                id="no temporal column means absent",
            ),
        ],
    )
    def test_the_anchor_is_chosen_by_the_rule_or_absent(
        self,
        tmp_path: Path,
        spec: dict[str, tuple[str, int, int]],
        extra: dict[str, Any],
        anchor: str | None,
    ) -> None:
        payload = _generate(tmp_path, spec, **extra)

        assert payload.get("timeline", {}).get("column") == anchor
        assert (anchor is None) is ("timeline" not in payload)


class TestUnitSelection:
    @pytest.mark.parametrize(
        ("span", "unit"),
        [(30, "day"), (90, "day"), (91, "week"), (730, "week"), (731, "month"), (None, "day")],
    )
    def test_the_unit_widens_with_the_span_at_90_and_730_days(
        self,
        tmp_path: Path,
        span: int | None,
        unit: str,
    ) -> None:
        payload = _generate(
            tmp_path,
            {"created_at": ("timestamp", 0, 200)},
            spans={"created_at": span},
            timeline_buckets={"created_at": (("2024-01-01T00:00:00", 5),)}
            if span is not None
            else {},
        )

        assert payload["timeline"]["unit"] == unit

    def test_an_anchor_bound_naming_no_instant_buckets_by_month_whatever_its_span(
        self,
        tmp_path: Path,
    ) -> None:
        payload = _generate(
            tmp_path,
            {"created_at": ("timestamp", 0, 200)},
            spans={"created_at": 3},
            maxima={"created_at": "infinity"},
            timeline_buckets={"created_at": (("2024-01-01T00:00:00", 5), ("infinity", 2))},
        )

        assert payload["timeline"]["unit"] == "month"


class TestBucketsAndCoverage:
    @pytest.mark.parametrize(
        ("row_count", "rows_scanned", "buckets", "coverage"),
        [
            (100, None, (("2024-01-01T00:00:00", 30), ("2024-02-01T00:00:00", 20)), 0.5),
            (100, None, (), 0.0),
            (7, None, (("2024-01-01T00:00:00", 6),), 0.857143),
            (100, None, (("2024-01-01T00:00:00", 100),), 1.0),
            (100, 90, (("2024-01-01T00:00:00", 100),), 0.999999),
        ],
        ids=[
            "listed over scanned",
            "no buckets",
            "six places",
            "fully covered reads one",
            "an overrun clamps below one",
        ],
    )
    def test_coverage_is_the_listed_counts_over_rows_scanned(
        self,
        tmp_path: Path,
        row_count: int,
        rows_scanned: int | None,
        buckets: tuple[tuple[str, int], ...],
        coverage: float,
    ) -> None:
        payload = _generate(
            tmp_path,
            {"created_at": ("timestamp", 0, 200)},
            row_count=row_count,
            rows_scanned=rows_scanned,
            timeline_buckets={"created_at": buckets} if buckets else {},
        )

        assert payload["timeline"]["coverage"] == coverage
        assert payload["timeline"]["buckets"] == [{"start": s, "count": c} for s, c in buckets]

    def test_a_clamped_coverage_is_conformant_and_reports_the_overrun(
        self,
        tmp_path: Path,
    ) -> None:
        payload = _generate(
            tmp_path,
            {"created_at": ("timestamp", 0, 200)},
            row_count=100,
            timeline_buckets={"created_at": (("2024-01-01T00:00:00", 103),)},
        )
        codes = {issue.code for issue in validate_print(tmp_path / "w")}

        assert payload["timeline"]["coverage"] == 0.999999  # noqa: RUF069 - the expected value is an exact literal
        assert "stats.timeline-coverage-mismatch" not in codes
        assert "stats.timeline-buckets-exceed-rows-scanned" in codes


class TestSkipConditions:
    @pytest.mark.parametrize(
        ("extra", "disabled"),
        [
            pytest.param({"sample": 0.5}, False, id="a narrowed read"),
            pytest.param({"row_count": 0}, False, id="an empty table"),
            pytest.param({"compute_timeline": False}, True, id="switched off, and named disabled"),
        ],
    )
    def test_the_block_is_suppressed_where_it_cannot_be_measured(
        self,
        tmp_path: Path,
        extra: dict[str, Any],
        disabled: bool,
    ) -> None:
        payload = _generate(
            tmp_path,
            {"created_at": ("timestamp", 0, 200)},
            timeline_buckets={"created_at": (("2024-01-01T00:00:00", 5),)},
            **extra,
        )

        assert "timeline" not in payload
        assert ("timeline" in payload.get("disabled", [])) is disabled
        assert not [c for c in payload["columns"].values() if "populated" in c]


def _generate(
    tmp_path: Path,
    columns_spec: dict[str, tuple[str, int, int]],
    *,
    row_count: int = 1000,
    rows_scanned: int | None = None,
    timeline_buckets: dict[str, tuple[tuple[str, int], ...]] | None = None,
    physical_layout: PhysicalLayout | None = None,
    spans: dict[str, int | None] | None = None,
    maxima: dict[str, str] | None = None,
    redact: tuple[RedactRule, ...] = (),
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
            redact=redact,
            timeline=TimelineProfile(enabled=compute_timeline),
        ),
    )
    fixture = _fixture(
        columns_spec,
        row_count=row_count,
        rows_scanned=rows_scanned,
        timeline_buckets=timeline_buckets,
        physical_layout=physical_layout,
        spans=spans,
        maxima=maxima or {},
    )
    Engine(MockAdapter(fixture), conn, tmp_path).generate()

    return artifact(tmp_path / "w", "public.wide")


# Temporal raw types the anchor rule accepts calendar bucketing for. "time" rides one test
# to prove the clock-only exclusion; every other spec here uses "timestamp".
_TEMPORAL_TYPES = frozenset({"timestamp", "date", "time"})


def _fixture(
    columns_spec: dict[str, tuple[str, int, int]],
    *,
    row_count: int,
    rows_scanned: int | None,
    timeline_buckets: dict[str, tuple[tuple[str, int], ...]] | None,
    physical_layout: PhysicalLayout | None,
    spans: dict[str, int | None] | None,
    maxima: dict[str, str],
) -> dict[str, MockTable]:
    spans = spans or {}

    def _column(
        sql_type: str,
        null_count: int,
        cardinality: int,
        span_days: int | None,
        maximum: str,
    ) -> ColumnStats:
        is_temporal = sql_type in _TEMPORAL_TYPES

        return ColumnStats(
            sql_type=sql_type,
            nullable=null_count > 0,
            null_count=null_count,
            null_rate=null_count / row_count if row_count else 0.0,
            cardinality=cardinality,
            cardinality_ratio=cardinality / row_count if row_count else 0.0,
            cardinality_method="exact",
            range=(
                Range(min="2024-01-01T00:00:00Z", max=maximum, span_days=span_days)
                if is_temporal
                else None
            ),
        )

    stats = {
        name: _column(
            sql_type,
            null_count,
            cardinality,
            spans.get(name, 900),
            maxima.get(name, "2024-02-01T00:00:00Z"),
        )
        for name, (sql_type, null_count, cardinality) in columns_spec.items()
    }

    return {
        "public.wide": mock_table(
            "public.wide",
            columns(*((name, t, nulls > 0) for name, (t, nulls, _) in columns_spec.items())),
            stats,
            ddl="CREATE TABLE public.wide (placeholder text);\n",
            row_count=row_count,
            rows_scanned=rows_scanned,
            physical_layout=physical_layout,
            timeline_buckets=timeline_buckets or {},
        ),
    }
