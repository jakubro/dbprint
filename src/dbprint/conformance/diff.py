"""Diff invariants per SPEC 2.6."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any, TypeGuard

import yaml

from dbprint.spec.artifacts import declared_artifacts, walkable_tables
from dbprint.spec.drift import NON_NUMERIC_STATS, SUMMARY_COUNTERS, Data, column_field_rule
from dbprint.spec.redaction import GOVERNED_LITERAL_FIELDS, NOT_COMPARED_UNDER_REDACTION
from dbprint.spec.secret_formats import holds_secret
from .issue import Issue
from .yaml_utils import load_yaml


# The statistics a `redacted` marker withholds or substitutes (SPEC 2.2.9), by path head.
_VALUE_BEARING_STATS = NOT_COMPARED_UNDER_REDACTION

# Ordered, because the mismatch message names them in this order.
_TABLE_TOTAL_KEYS = (
    "tables_modified",
    "unchanged_tables",
    "unevaluated_tables",
    "tables_added",
)


def check(data: Any, path: str) -> list[Issue]:
    """Check one diff.yaml body beyond what the JSON Schema covers."""

    if not isinstance(data, dict):
        return []

    issues: list[Issue] = []
    changes = data.get("changes", []) or []
    summary = data.get("summary", {}) or {}

    issues.extend(_check_summary_counts(changes, summary, path))
    issues.extend(_check_summary_total(data, summary, path))

    for i, change in enumerate(changes):
        if not isinstance(change, dict):
            continue

        where = f"{path}::changes[{i}]"
        kind = change.get("kind")

        if kind == "relationship_modified":
            issues.extend(_check_rel_modified(change, where))
        elif kind == "comment_changed":
            issues.extend(_check_comment(change, where))
        elif kind == "statistic_changed":
            issues.extend(_check_statistic(change, where))
            issues.extend(_check_secret_compared(change, where))
        elif kind == "table_row_count_changed":
            issues.extend(_check_row_count_changed(change, where))
        elif kind == "grain_changed":
            issues.extend(_check_grain_changed(change, where))
        elif kind == "physical_layout_changed":
            issues.extend(_check_physical_layout_changed(change, where))
        elif kind == "merging_changed":
            issues.extend(_check_merging_changed(change, where))
        elif kind == "depends_on_changed":
            issues.extend(_check_depends_on_changed(change, where))
        elif kind == "table_type_changed":
            issues.extend(_check_table_type_changed(change, where))
        elif kind == "external_changed":
            issues.extend(_check_external_changed(change, where))
        elif kind == "column_physical_name_changed":
            issues.extend(_check_physical_name_changed(change, where))
        elif kind == "column_collation_changed":
            issues.extend(_check_collation_changed(change, where))

    return issues


def check_redacted_values(
    print_root: Path,
    manifest_data: dict,
    data: Any,
    path: str,
) -> list[Issue]:
    """SPEC 2.6.6: a column whose statistics declare `redacted` has no comparable cell values.

    Cross-artifact by necessity - the marker is in `statistics.yaml`, the event that leaks is here.
    """

    if not isinstance(data, dict):
        return []

    marked = _redacted_columns(print_root, manifest_data)

    if not marked:
        return []

    issues: list[Issue] = []

    for i, change in enumerate(data.get("changes", []) or []):
        if not isinstance(change, dict) or change.get("kind") != "statistic_changed":
            continue

        stat = change.get("stat")

        if not isinstance(stat, str) or stat.split(".")[0] not in _VALUE_BEARING_STATS:
            continue

        if (change.get("table"), change.get("column"), change.get("part")) not in marked:
            continue

        issues.append(
            Issue(
                f"{path}::changes[{i}]",
                "privacy.redacted-value-compared",
                "error",
                f"stat {stat!r} is compared on {change.get('column')!r}, whose statistics "
                f"declare a `redacted` marker over that value.",
                "§2.6.6",
            ),
        )

    return issues


def _redacted_columns(
    print_root: Path,
    manifest_data: dict,
) -> set[tuple[str, str, str | None]]:
    """Every `(table, column, part)` whose committed statistics carry a `redacted` marker; `part`
    is None for the column itself (SPEC 2.2.18).
    """

    marked: set[tuple[str, str, str | None]] = set()

    for tbl_fqn, tbl_entry in walkable_tables(manifest_data).items():
        artifacts = declared_artifacts(tbl_entry)

        if "statistics" not in artifacts:
            continue

        stats_path = print_root / tbl_entry.get("path", "") / artifacts["statistics"]

        if not stats_path.is_file():
            continue

        try:
            stats = load_yaml(stats_path)
        except yaml.YAMLError:
            continue

        if not isinstance(stats, dict):
            continue

        for name, column in (stats.get("columns") or {}).items():
            if not isinstance(column, dict):
                continue

            if column.get("redacted") is not None:
                marked.add((tbl_fqn, name, None))

            marked |= {
                (tbl_fqn, name, path)
                for path, part in (column.get("parts") or {}).items()
                if isinstance(part, dict) and part.get("redacted") is not None
            }

    return marked


def _check_secret_compared(change: dict, where: str) -> list[Issue]:
    """SPEC 2.6.6: unlike the marker check, this holds marker or none; the detail never quotes."""

    stat = change.get("stat")

    if not isinstance(stat, str) or stat.split(".")[0] not in GOVERNED_LITERAL_FIELDS:
        return []

    held = [
        side
        for side in ("before", "after")
        if any(holds_secret(text) for text in _strings(change.get(side)))
    ]

    if not held:
        return []

    return [
        Issue(
            where,
            "privacy.secret-value-compared",
            "error",
            f"stat {stat!r} is compared on {change.get('column')!r}, and {' and '.join(held)} "
            "holds a literal in a recognised secret format.",
            "§2.6.6",
        ),
    ]


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]

    if isinstance(value, dict):
        value = list(value.values())

    return [text for item in value for text in _strings(item)] if isinstance(value, list) else []


def _check_summary_counts(changes: list[Any], summary: dict, path: str) -> list[Issue]:
    actual: Counter[str] = Counter()

    for change in changes:
        if not isinstance(change, dict):
            continue

        kind = change.get("kind")

        if isinstance(kind, str):
            actual[kind] += 1

    mismatches: list[str] = []

    for summary_key, kinds in SUMMARY_COUNTERS.items():
        expected = sum(actual[k] for k in kinds)

        if summary.get(summary_key, 0) != expected:
            counted = (
                f"actual events for {next(iter(kinds))}" if len(kinds) == 1 else "actual events sum"
            )
            mismatches.append(
                f"{summary_key} reports {summary.get(summary_key)}, {counted}: {expected}",
            )

    if not mismatches:
        return []

    return [
        Issue(
            path,
            "diff.summary-count-mismatch",
            "warning",
            "; ".join(mismatches),
            "§2.6.4",
        ),
    ]


def _check_summary_total(data: dict, summary: dict, path: str) -> list[Issue]:
    """The four table counters partition `target.tables_scanned` (SPEC 2.6.4).

    A count that silently absorbs objects the diff never compared shows up here as arithmetic.
    """

    target = data.get("target")
    scanned = target.get("tables_scanned") if isinstance(target, dict) else None

    if not _is_count(scanned):
        return []

    counted: list[int] = []

    # A missing or misshapen operand already reads as `schema.missing-required-field`.
    for key in _TABLE_TOTAL_KEYS:
        value = summary.get(key)

        if not _is_count(value):
            return []

        counted.append(value)

    total = sum(counted)

    if total == scanned:
        return []

    parts = ", ".join(
        f"{key}={value}" for key, value in zip(_TABLE_TOTAL_KEYS, counted, strict=True)
    )

    return [
        Issue(
            path,
            "diff.summary-total-mismatch",
            "warning",
            f"{parts} sum to {total}, but target.tables_scanned is {scanned}.",
            "§2.6.4",
        ),
    ]


def _check_rel_modified(change: dict, where: str) -> list[Issue]:
    if "on_delete" not in change and "on_update" not in change:
        return [
            Issue(
                where,
                "diff.relationship-modified-no-change",
                "error",
                "relationship_modified event must carry on_delete and/or on_update.",
                "§2.6.6",
            ),
        ]

    return []


def _check_comment(change: dict, where: str) -> list[Issue]:
    target = change.get("target")
    has_column = "column" in change

    if target == "column" and not has_column:
        return [
            Issue(
                where,
                "diff.comment-target-column-mismatch",
                "error",
                "comment_changed with target=column requires the `column` field.",
                "§2.6.6",
            ),
        ]
    elif target == "table" and has_column:
        return [
            Issue(
                where,
                "diff.comment-target-column-mismatch",
                "error",
                "comment_changed with target=table MUST NOT carry the `column` field.",
                "§2.6.6",
            ),
        ]
    else:
        return []


def _check_statistic(change: dict, where: str) -> list[Issue]:
    stat = change.get("stat", "")

    if not isinstance(stat, str):
        return []

    if not _is_measurement(stat):
        return [
            Issue(
                where,
                "diff.statistic-changed-not-a-measurement",
                "error",
                f"statistic_changed names {stat!r}, which is not a measured statistic (SPEC 2.6.6).",
                "§2.6.6",
            ),
        ]

    is_non_numeric = stat in NON_NUMERIC_STATS or stat.endswith(".classification")

    if is_non_numeric and ("delta" in change or "delta_pct" in change):
        return [
            Issue(
                where,
                "diff.statistic-changed-delta-on-non-numeric",
                "error",
                f"statistic_changed for {stat!r} (non-numeric) MUST NOT carry delta / delta_pct.",
                "§2.6.6",
            ),
        ]

    return _check_delta_sign_agreement(change, where)


def _check_delta_sign_agreement(change: dict, where: str) -> list[Issue]:
    delta = change.get("delta")
    delta_pct = change.get("delta_pct")

    if not isinstance(delta, (int, float)) or not isinstance(delta_pct, (int, float)):
        return []

    if _sign(delta) == _sign(delta_pct):
        return []

    return [
        Issue(
            where,
            "diff.statistic-changed-delta-pct-sign-mismatch",
            "error",
            f"delta={delta!r} and delta_pct={delta_pct!r} disagree in sign.",
            "§2.6.6",
        ),
    ]


def _is_measurement(stat: str) -> bool:
    try:
        return isinstance(column_field_rule(stat), Data)
    except KeyError:
        # The rule table maps the statistics root, so no column path reaches here.
        return False  # pragma: no mutate


def _check_table_type_changed(change: dict, where: str) -> list[Issue]:
    if change.get("before") != change.get("after"):
        return []

    return [
        Issue(
            where,
            "diff.table-type-changed-no-change",
            "error",
            "table_type_changed event's before and after are identical.",
            "§2.6.6",
        ),
    ]


def _check_external_changed(change: dict, where: str) -> list[Issue]:
    if change.get("before") != change.get("after"):
        return []

    return [
        Issue(
            where,
            "diff.external-changed-no-change",
            "error",
            "external_changed event's before and after are identical.",
            "§2.6.6",
        ),
    ]


def _check_physical_name_changed(change: dict, where: str) -> list[Issue]:
    if change.get("before") != change.get("after"):
        return []

    return [
        Issue(
            where,
            "diff.column-physical-name-changed-no-change",
            "error",
            "column_physical_name_changed event's before and after are identical.",
            "§2.6.6",
        ),
    ]


def _check_collation_changed(change: dict, where: str) -> list[Issue]:
    if change.get("before") != change.get("after"):
        return []

    return [
        Issue(
            where,
            "diff.column-collation-changed-no-change",
            "error",
            "column_collation_changed event's before and after are identical.",
            "§2.6.6",
        ),
    ]


def _check_grain_changed(change: dict, where: str) -> list[Issue]:
    if change.get("before") != change.get("after"):
        return []

    return [
        Issue(
            where,
            "diff.grain-changed-no-change",
            "error",
            "grain_changed event's before and after are identical.",
            "§2.6.6",
        ),
    ]


def _check_physical_layout_changed(change: dict, where: str) -> list[Issue]:
    if change.get("before") != change.get("after"):
        return []

    return [
        Issue(
            where,
            "diff.physical-layout-changed-no-change",
            "error",
            "physical_layout_changed event's before and after are identical.",
            "§2.6.6",
        ),
    ]


def _check_merging_changed(change: dict, where: str) -> list[Issue]:
    if change.get("before") != change.get("after"):
        return []

    return [
        Issue(
            where,
            "diff.merging-changed-no-change",
            "error",
            "merging_changed event's before and after are identical.",
            "§2.6.6",
        ),
    ]


def _check_depends_on_changed(change: dict, where: str) -> list[Issue]:
    if change.get("before") != change.get("after"):
        return []

    return [
        Issue(
            where,
            "diff.depends-on-changed-no-change",
            "error",
            "depends_on_changed event's before and after are identical.",
            "§2.6.6",
        ),
    ]


def _is_count(value: Any) -> TypeGuard[int]:
    """A non-negative integer that is not a bool, which `isinstance` would admit."""

    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _sign(value: float) -> int:
    return (value > 0) - (value < 0)


def _check_row_count_changed(change: dict, where: str) -> list[Issue]:
    before, after, delta = change.get("before"), change.get("after"), change.get("delta")

    if not isinstance(before, int) or not isinstance(after, int) or not isinstance(delta, int):
        return []

    if delta == after - before:
        return []

    return [
        Issue(
            where,
            "diff.row-count-changed-delta-mismatch",
            "error",
            f"delta={delta!r} does not equal after ({after!r}) - before ({before!r}).",
            "§2.6.6",
        ),
    ]
