"""A diff holding every event kind a human reads, rendered by `render_human_text`, and its golden.

Regenerate with `python -m tests.fixtures.diff_golden`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dbprint.cli.rendering.diff_data import DiffRenderOptions, render_human_text


GOLDEN = Path(__file__).resolve().parent / "diff_golden" / "human.txt"

OPTIONS = DiffRenderOptions(
    thresholds={"cardinality_ratio": 0.02, "percentile_pct": 0.05, "default": 0.01},
    threshold_override=0.0,
)


def _statistic(column: str, stat: str, before: Any, after: Any, delta_pct: float | None) -> dict:
    event: dict[str, Any] = {
        "kind": "statistic_changed",
        "table": "public.gauge",
        "column": column,
        "stat": stat,
        "before": before,
        "after": after,
    }

    if delta_pct is not None:
        event |= {"delta": after - before, "delta_pct": delta_pct}

    return event


def _row_count(before: int, after: int, method: str) -> dict[str, Any]:
    return {
        "kind": "table_row_count_changed",
        "table": "public.curator",
        "before": before,
        "after": after,
        "delta": after - before,
        "before_method": method,
        "after_method": method,
    }


def _index(name: str, before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": "index_modified",
        "table": "public.curator",
        "index_name": name,
        "before": before,
        "after": after,
    }


_BTREE = {"columns": ["email"], "unique": True, "type": "btree"}

DIFF: dict[str, Any] = {
    "format_version": 1,
    "connection": "primary",
    "adapter": "postgres",
    "baseline": {
        "path": "prints/primary",
        "generated_at": "2026-01-01T00:00:00Z",
        "dbprint_version": "0.4.2",
    },
    "target": {
        "scanned_at": "2026-08-26T12:00:00Z",
        "tables_scanned": 12,
        "selectors": {"include": ["public.*"], "exclude": ["public.tmp_*"]},
    },
    "summary": {
        "tables_added": 0,
        "columns_added": 1,
        "statistics_drifted": 5,
        "unchanged_tables": 10,
    },
    "changes": [
        {"kind": "table_added", "table": "public.curation_event", "type": "table"},
        {"kind": "table_removed", "table": "public.legacy"},
        {
            "kind": "column_added",
            "table": "public.curator",
            "column": "email",
            "sql_type": "varchar",
            "nullable": True,
        },
        {
            "kind": "column_type_changed",
            "table": "public.curator",
            "column": "seed_count",
            "before": "int",
            "after": "bigint",
        },
        {"kind": "table_type_changed", "table": "s.t", "before": "table", "after": "view"},
        {"kind": "column_removed", "table": "public.curator", "column": "legacy_code"},
        {
            "kind": "column_nullable_changed",
            "table": "public.curator",
            "column": "herbarium_id",
            "before": True,
            "after": False,
        },
        {
            "kind": "column_default_changed",
            "table": "public.curator",
            "column": "is_active",
            "before": None,
            "after": "true",
        },
        {
            "kind": "comment_changed",
            "table": "public.curator",
            "target": "column",
            "column": "email",
            "before": None,
            "after": "user-facing email address",
        },
        {
            "kind": "comment_changed",
            "table": "public.herbarium",
            "target": "table",
            "before": "who curates",
            "after": None,
        },
        {
            "kind": "merging_changed",
            "table": "public.curation_event",
            "before": None,
            "after": {
                "engine": "ReplacingMergeTree",
                "key": [{"expression": "id"}],
                "one_row_per_key": True,
                "rows": "stored",
            },
        },
        {
            "kind": "column_physical_name_changed",
            "table": "s.t",
            "column": "b",
            "before": "b",
            "after": "B",
        },
        {
            "kind": "column_collation_changed",
            "table": "s.t",
            "column": "b",
            "before": "en_US",
            "after": "C",
        },
        _row_count(100, 120, "exact"),
        _row_count(1_000_000, 1_050_000, "approximate"),
        _row_count(120, 100, "exact"),
        {
            "kind": "grain_changed",
            "table": "public.curator",
            "before": {"keys": []},
            "after": {"keys": [{"columns": ["id"], "detection": "declared"}]},
        },
        {
            "kind": "grain_changed",
            "table": "public.herbarium",
            "before": {"keys": [], "search": {"exhausted": False}},
            "after": {"keys": [], "search": {"exhausted": True}},
        },
        {
            "kind": "physical_layout_changed",
            "table": "public.curation_event",
            "before": None,
            "after": {"mechanism": "cluster", "keys": [{"expression": "logged_at::date"}]},
        },
        {
            "kind": "depends_on_changed",
            "table": "public.germination_by_taxon_mv",
            "before": ["seedbank.germination_trial"],
            "after": ["seedbank.germination_reading"],
        },
        {
            "kind": "depends_on_changed",
            "table": "public.daily_viability_mv",
            "before": [],
            "after": ["seedbank.germination_reading"],
        },
        {"kind": "external_changed", "table": "public.remote_lot", "before": False, "after": True},
        _statistic("id", "cardinality_ratio", 1.0, 0.95, -0.05),
        _statistic("status", "classification", "categorical", "text", None),
        _statistic("sparse", "null_rate", 0.9996, 0.9995, -0.0001),
        _statistic("sparse", "mean", 0.00000005, 0.00000006, 0.0002),
        _statistic("sparse", "mean", 18446744073709548000.0, 18446744073709543000.0, -0.00001),
        {
            "kind": "statistic_changed",
            "table": "public.gauge",
            "column": "status",
            "stat": "values",
            "before": [{"value": "ok", "count": 2}],
            "after": [{"value": "ok", "count": 3}],
        },
        {
            "kind": "relationship_added",
            "source_table": "public.curator",
            "source_column": ["herbarium_id"],
            "target_table": "public.herbarium",
            "target_column": ["id"],
            "on_delete": "CASCADE",
            "on_update": "NO ACTION",
            "detection": "declared",
        },
        {
            "kind": "relationship_added",
            "source_table": "public.specimen_loan",
            "source_column": ["curator_id"],
            "target_table": "public.curator",
            "target_column": ["id"],
            "detection": "inferred",
        },
        {
            "kind": "relationship_removed",
            "source_table": "public.herbarium",
            "source_column": ["curator_id"],
            "target_table": "public.curator",
            "target_column": ["id"],
            "detection": "declared",
        },
        {
            "kind": "relationship_modified",
            "source_table": "public.curator",
            "source_column": ["herbarium_id"],
            "target_table": "public.herbarium",
            "target_column": ["id"],
            "on_delete": {"before": "NO ACTION", "after": "CASCADE"},
            "on_update": "NO ACTION",
        },
        {
            "kind": "index_added",
            "table": "public.curator",
            "index_name": "curator_email_idx",
            "columns": ["email"],
            "unique": True,
            "type": "btree",
        },
        _index("curator_email_idx", _BTREE, {**_BTREE, "unique": False}),
        _index("curator_email_idx", _BTREE, {**_BTREE, "type": "hash"}),
        _index("curator_email_idx", _BTREE, {**_BTREE, "columns": ["email", "id"]}),
        {"kind": "index_removed", "table": "public.curator", "index_name": "curator_old_idx"},
    ],
}


def render() -> str:
    return render_human_text(DIFF, OPTIONS)


def restage() -> None:
    """Rewrite the committed golden from a fresh render."""

    GOLDEN.parent.mkdir(exist_ok=True)
    GOLDEN.write_text(render(), encoding="utf-8")


if __name__ == "__main__":
    restage()
    print(f"restaged {GOLDEN}")
