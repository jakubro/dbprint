"""Statistics invariants per SPEC 2.2."""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeGuard, get_args

from dbprint.spec import parts as part_paths
from dbprint.spec.absence import disabled_of, emits, sample_verdicts
from dbprint.spec.classification import (
    compute_candidate_key_exception,
    compute_cardinality_ratio,
    compute_null_rate,
    has_day_resolution,
    is_binary_type,
    is_candidate_key,
    is_string_like_type,
)
from dbprint.spec.coverage import coverage_share, is_incoherent
from dbprint.spec.distribution import PROSE
from dbprint.spec.looks_like import MATCH_THRESHOLD
from dbprint.spec.normalization import fold
from dbprint.spec.percentiles import beyond_float64_precision
from dbprint.spec.percentiles import tolerance as percentile_tolerance
from dbprint.spec.profile import BLOCKS_OF, COLUMN_FIELDS_OF
from dbprint.spec.redaction import (
    MASK_PLACEHOLDER,
    REDACTED_DAY_COUNT_GRANULARITY,
    WITHHELD_UNDER_REDACTION,
    governed_literals,
    is_digest,
    is_redacted,
)
from dbprint.spec.rounding import BoundEdge, bounded_ratio, round_bound, round_statistic
from dbprint.spec.scope import scanned_nothing
from dbprint.spec.secret_formats import holds_secret
from dbprint.spec.sketch import METHOD as SKETCH_METHOD
from dbprint.spec.sketch import K as SKETCH_K
from dbprint.spec.sketch import decode_sketch
from dbprint.spec.statistics_matrix import FORBIDDEN_FIELDS as _FORBIDDEN_BY_CLASSIFICATION
from dbprint.spec.statistics_matrix import REQUIRED_FIELDS as _REQUIRED_BY_CLASSIFICATION
from dbprint.spec.statistics_matrix import (
    part_forbidden_fields,
    part_required_fields,
    redactable_classifications,
)
from dbprint.spec.temporal_age import (
    age_days,
    day_span,
    later_than_every_instant,
    names_no_instant,
    parse_instant,
)
from dbprint.spec.temporal_range import LeadingYear, leading_year
from dbprint.spec.value_text import scalar_text, value_order_key
from .issue import Issue


# One float64 step at 1.7e18 is 256, so an absolute tolerance cannot compare two readings of one
# measurement there. Temporal compares need none: both sides parse the same ISO text.
_ABSOLUTE_TOLERANCE = 1e-06


# The `inferred.*` rows of the SPEC 2.2.3 matrix, separate from the flat fields because the
# container's verdict overrides each sub-field independently. `candidate_key` carries no row.
_FORBIDDEN_INFERRED_BY_CLASSIFICATION: dict[str, set[str]] = {
    "boolean": {
        "looks_like",
        "sampled",
        "matched",
        "looks_like_candidate",
        "looks_like_candidate_share",
        "fk_candidate",
        "epoch_unit",
    },
    "json": {
        "looks_like",
        "sampled",
        "matched",
        "looks_like_candidate",
        "looks_like_candidate_share",
        "fk_candidate",
        "epoch_unit",
    },
    "categorical": {"fk_candidate"},
    "temporal": {
        "looks_like",
        "sampled",
        "matched",
        "looks_like_candidate",
        "looks_like_candidate_share",
        "fk_candidate",
        "epoch_unit",
    },
    "numeric": {
        "looks_like",
        "sampled",
        "matched",
        "looks_like_candidate",
        "looks_like_candidate_share",
        "fk_candidate",
    },
    "spatial": {
        "looks_like",
        "sampled",
        "matched",
        "looks_like_candidate",
        "looks_like_candidate_share",
        "fk_candidate",
        "epoch_unit",
        "candidate_key",
        "candidate_key_exception",
    },
    "vector": {
        "looks_like",
        "sampled",
        "matched",
        "looks_like_candidate",
        "looks_like_candidate_share",
        "fk_candidate",
        "epoch_unit",
        "candidate_key",
        "candidate_key_exception",
    },
    "binary": {"fk_candidate", "epoch_unit"},
    "text": {"fk_candidate"},
}


# SPEC 2.2.18: an array's floating-point elements pool every position, so they list no values.
_POOLED_FLOAT_FIELDS = frozenset({"values", "frequencies", "distribution"})

# SPEC 2.2.18: a part has no join-key role, so it carries neither uniqueness verdict.
_PART_FORBIDDEN_INFERRED = frozenset({"candidate_key", "candidate_key_exception"})

_REDACTED_LITERAL_RULE = {
    "mask": f"each MUST be the placeholder {MASK_PLACEHOLDER!r}",
    "hash": "each MUST be 16 lowercase hexadecimal characters",
    "drop": "under drop no values entry carries a value",
}


@dataclass(frozen=True)
class _ConditionalCell:
    """A SPEC 2.2.3 cell whose verdict depends on another field of the same column - REQUIRED
    while its condition is unmet, FORBIDDEN once it holds; the matrix is otherwise classification.
    """

    classifications: frozenset[str]
    fields: frozenset[str]
    reason: str
    spec_ref: str
    holds: Callable[[dict, int], bool]


def _inferred_of(col: dict) -> dict:
    """The column's `inferred` sub-object, or an empty one when it has none."""

    value = col.get("inferred")

    return value if isinstance(value, dict) else {}


def _string_valued_sql_type(col: dict) -> bool:
    """Whether `col`'s declared type is one `length` could apply to, cross-dialect - the same
    elimination test every adapter's Phase A uses, so the matrix cannot outrun a producer.
    """

    sql_type = col.get("sql_type")

    return isinstance(sql_type, str) and (is_string_like_type(sql_type) or is_binary_type(sql_type))


def _no_day_resolution(col: dict) -> bool:
    """Whether `col`'s declared type has no day component `quantized_count` could describe - the
    same elimination test every adapter's temporal fetch uses to decide whether to compute it.
    """

    sql_type = col.get("sql_type")

    return not (isinstance(sql_type, str) and has_day_resolution(sql_type))


def _no_non_null_rows(col: dict, rows_scanned: int) -> bool:
    """Whether the scanned set holds no non-null value for `length` to aggregate over - only
    `categorical`/`foreign_key_candidate` can be string-typed and all-null at once (SPEC 3.3).
    """

    null_count = col.get("null_count")

    if not isinstance(null_count, int):
        return False

    return rows_scanned - null_count <= 0


def _no_bounded_value(col: dict, rows_scanned: int) -> bool:
    null_count = col.get("null_count")
    geometry = col.get("geometry")
    empty = geometry.get("empty_count") if isinstance(geometry, dict) else None

    if not isinstance(null_count, int):
        return False

    non_null = rows_scanned - null_count

    return non_null <= 0 or (isinstance(empty, int) and empty >= non_null)


def _no_nonzero_vector(col: dict, rows_scanned: int) -> bool:
    zero_count = col.get("zero_count")

    if _no_non_null_rows(col, rows_scanned):
        return True

    null_count = col.get("null_count")

    return (
        isinstance(null_count, int)
        and isinstance(zero_count, int)
        and zero_count >= rows_scanned - null_count
    )


def _no_finite_value(col: dict, rows_scanned: int) -> bool:
    non_finite = col.get("non_finite_count")
    null_count = col.get("null_count")

    return (
        isinstance(non_finite, int)
        and isinstance(null_count, int)
        and non_finite >= rows_scanned - null_count
    )


_CONDITIONAL_CELLS: tuple[_ConditionalCell, ...] = (
    # `drop` emits no literal, so the bound fields are absent, not placeholders (SPEC 2.2.9).
    # `freshness` is unaffected: `max_age_days` is derived, not a value read from a cell.
    _ConditionalCell(
        classifications=frozenset({"numeric", "temporal"}),
        fields=frozenset({"range", "percentiles"}),
        reason="the column declares redacted: drop, which emits no literal",
        spec_ref="§2.2.9",
        holds=lambda col, rows_scanned: col.get("redacted") == "drop",
    ),
    # Prose top values are unusable and their grouped scan is expensive, so the format
    # exempts the enumeration (and `distribution`, derived from it) for `text` alone.
    _ConditionalCell(
        classifications=frozenset({"text"}),
        fields=frozenset({"values", "values_coverage", "distribution"}),
        reason="the column is inferred prose, which publishes no value list",
        spec_ref="§2.2.3",
        holds=lambda col, rows_scanned: _inferred_of(col).get("looks_like") == PROSE,
    ),
    # `sketch` keeps its own code, `stats.sketch-on-redacted-column`.
    _ConditionalCell(
        classifications=redactable_classifications(),
        fields=WITHHELD_UNDER_REDACTION - {"sketch"},
        reason=(
            "the column carries a redacted marker, which publishes only what a renaming of its "
            "values cannot change"
        ),
        spec_ref="§2.2.9",
        holds=lambda col, rows_scanned: is_redacted(col),
    ),
    _ConditionalCell(
        classifications=frozenset({"numeric"}),
        fields=frozenset({"range", "percentiles", "mean", "sum"}),
        reason="the scanned set holds no finite value for a numeric statistic to read",
        spec_ref="§2.2.4",
        holds=_no_finite_value,
    ),
    _ConditionalCell(
        classifications=frozenset({"spatial"}),
        fields=frozenset({"extent"}),
        reason="the column holds no non-empty value for a bounding box to describe",
        spec_ref="§2.2.3",
        holds=_no_bounded_value,
    ),
    _ConditionalCell(
        classifications=frozenset({"vector"}),
        fields=frozenset({"dimension"}),
        reason="the scanned set holds no non-null vector to count the elements of",
        spec_ref="§2.2.3",
        holds=_no_non_null_rows,
    ),
    _ConditionalCell(
        classifications=frozenset({"vector"}),
        fields=frozenset({"norm"}),
        reason="the scanned set holds no non-zero vector to take the norm of",
        spec_ref="§2.2.3",
        holds=_no_nonzero_vector,
    ),
    # `length` follows the value's type, not the classification - `categorical` and
    # `foreign_key_candidate` match before any type-based branch runs (SPEC 3.2).
    _ConditionalCell(
        classifications=frozenset({"categorical", "foreign_key_candidate"}),
        fields=frozenset({"length"}),
        reason=(
            "the column's sql_type carries neither a string value nor bytes, or the scanned set "
            "holds no non-null value for the aggregate to describe"
        ),
        spec_ref="§2.2.3",
        holds=lambda col, rows_scanned: (
            not _string_valued_sql_type(col) or _no_non_null_rows(col, rows_scanned)
        ),
    ),
    # `quantized_count` follows the value's day resolution, not the classification alone:
    # DATE is always its own day-truncation and TIME/YEAR carry no date at all (SPEC 2.2.3).
    _ConditionalCell(
        classifications=frozenset({"temporal"}),
        fields=frozenset({"quantized_count"}),
        reason=(
            "the column's sql_type carries no day component to truncate to - DATE is "
            "already its own truncation, TIME and YEAR carry no date at all"
        ),
        spec_ref="§2.2.3",
        holds=lambda col, rows_scanned: _no_day_resolution(col),
    ),
)


def check(data: Any, path: str, tbl_fqn: str) -> list[Issue]:
    """Check one statistics.yaml body beyond what the JSON Schema covers."""

    if not isinstance(data, dict):
        return []

    issues: list[Issue] = []
    row_count = data.get("row_count", 0)
    columns = data.get("columns", {})
    profiled_at = data.get("profiled_at")
    # SPEC 2.2.15: no query was issued at all - the schema's own CatalogOnlyColumn
    # definition governs each column's field set, so the SPEC 2.2.3 matrix does not apply.
    catalog_only = data.get("catalog_only") is True

    issues.extend(_check_table_unmeasured(data, path))
    issues.extend(_check_disabled(data, path))
    issues.extend(_check_depends_on(data, path))
    issues.extend(_check_scope(data, path, row_count))

    # SPEC 2.2.8 counts over the scanned set: the whole table only when `scope` is absent.
    scoped = isinstance(data.get("scope"), dict)
    rows_scanned = _rows_scanned(data, row_count)

    if not isinstance(columns, dict):
        return issues

    issues.extend(_check_null_patterns(data, path, columns, rows_scanned))
    lists_columns = not scanned_nothing(data)
    issues.extend(_check_physical_layout(data, path, columns, lists_columns=lists_columns))
    issues.extend(_check_merging(data, path, columns, lists_columns=lists_columns))
    issues.extend(
        _check_grain(data, path, columns, row_count, scoped, lists_columns=lists_columns),
    )
    issues.extend(_check_dependencies(data, path, columns, row_count, scoped))
    issues.extend(_check_timeline(data, path, columns, row_count, scoped, rows_scanned))
    issues.extend(_check_populated(data, path, columns))
    issues.extend(_check_catalog_only_columns(columns, path, catalog_only=catalog_only))

    for col_name, col in columns.items():
        if not isinstance(col, dict):
            continue

        col_path = f"{path}::columns.{col_name}"
        issues.extend(
            _check_column(
                col,
                col_path,
                col_name,
                rows_scanned,
                scoped=scoped,
                profiled_at=profiled_at,
                catalog_only=catalog_only,
            ),
        )
        issues.extend(_check_parts(col, col_path, profiled_at))

    return issues


_POOLED_FLOAT_CELL = _ConditionalCell(
    classifications=frozenset({"numeric"}),
    fields=_POOLED_FLOAT_FIELDS,
    reason="the part is an array's floating-point elements, which pool every position",
    spec_ref="§2.2.18",
    holds=lambda col, rows_scanned: True,
)


def _check_column(
    col: dict,
    col_path: str,
    col_name: str,
    rows_scanned: int,
    *,
    scoped: bool,
    profiled_at: Any,
    catalog_only: bool,
    part: bool = False,
    enclosing_sensitivity: str | None = None,
) -> list[Issue]:
    """Every per-column check; a part reads `occurrences` as its population (SPEC 2.2.18)."""

    issues: list[Issue] = []
    classification = col.get("classification")

    # Both read the SPEC 2.2.3 matrix, so both need a classification it has a row for. An
    # unknown one warns (SPEC 5); `catalog_only` (SPEC 2.2.15) replaces the matrix entirely.
    if classification in _REQUIRED_BY_CLASSIFICATION and not catalog_only:
        issues.extend(
            _check_matrix(
                col,
                col_path,
                classification,
                rows_scanned,
                part=col_name if part else None,
            ),
        )
        issues.extend(_check_unmeasured(col, col_path, classification, rows_scanned, part=part))

    issues.extend(_check_count_invariants(col, col_path, rows_scanned))

    if not part:
        issues.extend(_check_candidate_key(col, col_path, rows_scanned))
        issues.extend(
            _check_population_marker(col, col_path, scoped=scoped, rows_scanned=rows_scanned),
        )

    issues.extend(_check_value_order(col, col_path))
    issues.extend(_check_distinct_values(col, col_path))
    issues.extend(_check_spelling_groups(col, col_path))
    issues.extend(_check_redaction_marker(col, col_path))
    issues.extend(_check_redacted_literals(col, col_path))
    issues.extend(_check_geometry(col, col_path, rows_scanned))
    issues.extend(_check_vector_bounds(col, col_path))
    issues.extend(_check_types_sum(col, col_path, rows_scanned))
    issues.extend(_check_unredacted_sensitive(col, col_path, enclosing_sensitivity))
    issues.extend(_check_unflagged_secret(col, col_path, enclosing_sensitivity))
    issues.extend(_check_distribution(col, col_path))
    issues.extend(_check_frequencies_distribution(col, col_path, rows_scanned))
    issues.extend(_check_precision(col, col_path))
    issues.extend(_check_unrepresentable(col, col_path))
    issues.extend(_check_span_days(col, col_path))
    issues.extend(_check_percentiles_order(col, col_path))
    issues.extend(_check_percentiles_containment(col, col_path))
    issues.extend(_check_mean_containment(col, col_path))
    issues.extend(_check_values_containment(col, col_path))
    issues.extend(_check_non_finite_statistic(col, col_path))
    issues.extend(_check_length_order(col, col_path))
    issues.extend(_check_normalized_cardinality_order(col, col_path))
    issues.extend(_check_looks_like_candidate(col, col_path))
    issues.extend(_check_max_age_days_mismatch(col, col_path, profiled_at))
    issues.extend(_check_redacted_day_counts(col, col_path))

    if not part:
        issues.extend(_check_physical_name(col, col_path, col_name))
        issues.extend(_check_sketch(col, col_path))

    return issues


def _check_parts(col: dict, col_path: str, profiled_at: Any) -> list[Issue]:
    """SPEC 2.2.18: canonical paths, every parent listed, `parts_found` at least the list."""

    parts = col.get("parts")

    if not isinstance(parts, dict):
        return []

    issues: list[Issue] = []
    found = col.get("parts_found")

    if isinstance(found, int) and found < len(parts):
        issues.append(
            Issue(
                col_path,
                "stats.parts-found-below-listed",
                "error",
                f"parts_found={found} is below the {len(parts)} parts listed.",
                "§2.2.18",
            ),
        )

    for part_path, block in parts.items():
        block_path = f"{col_path}.parts[{part_path}]"

        if not isinstance(part_path, str) or not part_paths.is_canonical(part_path):
            issues.append(
                Issue(
                    block_path,
                    "stats.part-path-not-canonical",
                    "error",
                    f"{part_path!r} is not a part path in its one canonical spelling.",
                    "§2.2.18",
                ),
            )

            continue

        up = part_paths.parent(part_path)

        if up is not None and up not in parts:
            issues.append(
                Issue(
                    block_path,
                    "stats.part-parent-unlisted",
                    "error",
                    f"the part {up!r} that {part_path!r} sits inside is not listed.",
                    "§2.2.18",
                ),
            )

        occurrences = block.get("occurrences") if isinstance(block, dict) else None

        if isinstance(block, dict) and isinstance(occurrences, int):
            issues.extend(
                _check_column(
                    block,
                    block_path,
                    part_path,
                    occurrences,
                    scoped=False,
                    profiled_at=profiled_at,
                    catalog_only=False,
                    part=True,
                    enclosing_sensitivity=_enclosing_sensitivity(col, parts, part_path),
                ),
            )

    issues.extend(_check_keyed_member_paths(col, col_path, parts))

    return issues


def _enclosing_sensitivity(col: dict, parts: dict, part_path: str) -> str | None:
    up = part_paths.parent(part_path)
    chain = part_paths.enclosing_chain(up, parts) if up is not None else ()

    for block in (*chain, col):
        inferred = block.get("inferred") if isinstance(block, dict) else None
        sensitivity = inferred.get("sensitivity") if isinstance(inferred, dict) else None

        if isinstance(sensitivity, str):
            return sensitivity

    return None


def _check_null_patterns(
    data: dict,
    path: str,
    columns: dict,
    rows_scanned: int,
) -> list[Issue]:
    """Validate the table-level null census per SPEC 2.2.10 - summing the pattern counts naming
    a column must reproduce its own `null_count`, which two different scans cannot satisfy.
    """

    block = data.get("null_patterns")
    nulls_exist = any(
        isinstance(col, dict) and isinstance(col.get("null_count"), int) and col["null_count"] > 0
        for col in columns.values()
    )

    if block is None or not isinstance(block, dict):
        # SPEC 2.2.1: a file naming the census unmeasured has already said the read did not
        # answer, so its absence asserts nothing about whether the table carries nulls.
        if (
            nulls_exist
            and "null_patterns" not in _table_unmeasured_of(data)
            and "null_patterns" not in disabled_of(data)
        ):
            return [
                Issue(
                    path,
                    "stats.null-patterns-absent-with-nulls",
                    "error",
                    "a column carries nulls but no `null_patterns` block says which columns "
                    "carry them together; an absent block asserts the table has no nulls",
                    "§2.2.10",
                ),
            ]

        return []

    issues: list[Issue] = []

    if not nulls_exist:
        issues.append(
            Issue(
                path,
                "stats.null-patterns-absent-with-nulls",
                "error",
                "a `null_patterns` block is present but no column reports a null; the block "
                "is emitted only when some column carries one",
                "§2.2.10",
            ),
        )

    patterns = block.get("patterns")

    if not isinstance(patterns, list):
        return issues

    entries = [p for p in patterns if isinstance(p, dict)]
    issues.extend(_check_null_pattern_columns(entries, path, columns))
    issues.extend(_check_null_pattern_distinctness(entries, path))
    issues.extend(_check_null_pattern_order(entries, path))
    issues.extend(_check_null_pattern_totals(entries, block, path, rows_scanned))

    return issues + _check_null_pattern_reconciliation(entries, block, path, columns)


def _check_depends_on(data: dict, path: str) -> list[Issue]:
    """SPEC 2.2.17: `depends_on` names what a view/matview reads, never what a table does -
    object grain, so nothing here cross-checks `columns` or `relationships.yaml`.
    """

    if "depends_on" not in data or data.get("type") != "table":
        return []

    return [
        Issue(
            path,
            "stats.depends-on-on-table",
            "error",
            "depends_on is present but type is 'table'; the field names what a "
            "view/matview reads and MUST NOT appear on a plain table.",
            "§2.2.17",
        ),
    ]


def _check_merging(
    data: dict,
    path: str,
    columns: dict,
    *,
    lists_columns: bool = True,
) -> list[Issue]:
    """SPEC 2.2.19: a sorting-key entry's `column` names a column in `columns`."""

    block = data.get("merging")

    if not isinstance(block, dict) or not lists_columns:
        return []

    named = {k["column"] for k in block.get("key") or [] if isinstance(k, dict) and "column" in k}

    if not (unknown := sorted(str(name) for name in named if name not in columns)):
        return []

    return [
        Issue(
            path,
            "stats.merging-unknown-column",
            "error",
            f"merging.key names column(s) {unknown} not present in `columns`.",
            "§2.2.19",
        ),
    ]


def _check_physical_layout(
    data: dict,
    path: str,
    columns: dict,
    *,
    lists_columns: bool = True,
) -> list[Issue]:
    """SPEC 2.2.11: a named `column` must exist, and the two surfaces must agree - they are two
    views of one fact, so emitting one without the other writes a self-contradicting file.
    """

    block = data.get("physical_layout")

    if not isinstance(block, dict) or not lists_columns:
        return []

    keys = [k for k in block.get("keys") or [] if isinstance(k, dict)]
    declared = {k["column"] for k in keys if isinstance(k.get("column"), str)}
    unknown = sorted(name for name in declared if name not in columns)
    issues: list[Issue] = []

    if unknown:
        issues.append(
            Issue(
                path,
                "stats.physical-layout-unknown-column",
                "error",
                f"physical_layout.keys names column(s) {unknown} not present in `columns`.",
                "§2.2.11",
            ),
        )

    marked = {
        name
        for name, col in columns.items()
        if isinstance(col, dict) and col.get("physical_layout_key") is True
    }
    undeclared = sorted(marked - declared)
    unmarked = sorted(declared - marked)

    if undeclared:
        issues.append(
            Issue(
                path,
                "stats.physical-layout-key-not-declared",
                "error",
                f"column(s) {undeclared} carry `physical_layout_key: true` but are not named "
                "in physical_layout.keys.",
                "§2.2.11",
            ),
        )

    if unmarked:
        issues.append(
            Issue(
                path,
                "stats.physical-layout-key-missing-marker",
                "error",
                f"physical_layout.keys names column(s) {unmarked} that do not carry "
                "`physical_layout_key: true`.",
                "§2.2.11",
            ),
        )

    return issues


def _check_grain(
    data: dict,
    path: str,
    columns: dict,
    row_count: int,
    scoped: bool,
    *,
    lists_columns: bool = True,
) -> list[Issue]:
    """SPEC 2.2.12: every named column exists, no entry repeats, and a measured key never
    lands where a sample or an empty table would overclaim uniqueness.

    Does not parse `ddl.sql` to cross-check a `declared` entry; SPEC 2.6.7 calls it brittle.
    """

    block = data.get("grain")

    if not isinstance(block, dict):
        return []

    keys = [k for k in block.get("keys") or [] if isinstance(k, dict)]
    unknown: set[str] = set()
    seen: set[frozenset[str]] = set()
    duplicated: set[frozenset[str]] = set()
    measured_present = False

    for key in keys:
        cols = key.get("columns")

        if not isinstance(cols, list):
            continue

        names = tuple(c for c in cols if isinstance(c, str))
        unknown.update(name for name in names if name not in columns)
        # A duplicate is the same column SET twice: order matters to a declared key's own
        # encoding (SPEC 2.2.12), but two entries over the same columns are redundant anyway.
        combination = frozenset(names)

        if combination in seen:
            duplicated.add(combination)

        seen.add(combination)

        if key.get("detection") == "measured":
            measured_present = True

    issues: list[Issue] = []

    if unknown and lists_columns:
        issues.append(
            Issue(
                path,
                "stats.grain-unknown-column",
                "error",
                f"grain.keys names column(s) {sorted(unknown)} not present in `columns`.",
                "§2.2.12",
            ),
        )

    if duplicated:
        issues.append(
            Issue(
                path,
                "stats.grain-duplicate-key",
                "error",
                f"grain.keys lists {sorted(sorted(c) for c in duplicated)} more than once.",
                "§2.2.12",
            ),
        )

    if measured_present and scoped:
        issues.append(
            Issue(
                path,
                "stats.grain-measured-under-scope",
                "error",
                "grain.keys carries a `measured` entry on a file that also carries `scope`; "
                "uniqueness over a sample is not uniqueness.",
                "§2.2.12",
            ),
        )

    if measured_present and row_count == 0:
        issues.append(
            Issue(
                path,
                "stats.grain-measured-on-empty-table",
                "error",
                "grain.keys carries a `measured` entry on a table with row_count 0; every "
                "combination is trivially unique there and MUST be excluded.",
                "§2.2.12",
            ),
        )

    return issues


def _check_dependencies(
    data: dict,
    path: str,
    columns: dict,
    row_count: int,
    scoped: bool,
) -> list[Issue]:
    """SPEC 2.2.13: every named column exists, strength is in range, cardinality permits the
    direction, and no measurement lands where a sample or an empty table would overclaim.
    """

    entries = [e for e in data.get("dependencies") or [] if isinstance(e, dict)]

    if not entries:
        return []

    issues: list[Issue] = []
    unknown: set[str] = set()
    self_referential = 0
    out_of_range = 0
    direction_violations = 0

    for entry in entries:
        determinant, dependent = entry.get("determinant"), entry.get("dependent")

        if isinstance(determinant, str) and determinant not in columns:
            unknown.add(determinant)

        if isinstance(dependent, str) and dependent not in columns:
            unknown.add(dependent)

        if determinant is not None and determinant == dependent:
            self_referential += 1

        strength = entry.get("strength")

        if not isinstance(strength, (int, float)) or not 0 < strength <= 1:
            out_of_range += 1
        else:
            issues.extend(
                _precision_issue(strength, path, "dependencies[].strength", ratio=True),
            )

        # SPEC 2.2.13: cardinality(determinant) >= cardinality(dependent) is necessary for
        # the direction to be possible - a function's image has no more distinct values than
        # its domain. Read independent of `strength`: an exact claim is as checkable as a
        # partial one.
        det_col = columns.get(determinant) if isinstance(determinant, str) else None
        dep_col = columns.get(dependent) if isinstance(dependent, str) else None
        det_cardinality = det_col.get("cardinality") if isinstance(det_col, dict) else None
        dep_cardinality = dep_col.get("cardinality") if isinstance(dep_col, dict) else None

        if (
            isinstance(det_cardinality, int)
            and isinstance(dep_cardinality, int)
            and det_cardinality < dep_cardinality
        ):
            direction_violations += 1

    if unknown:
        issues.append(
            Issue(
                path,
                "stats.dependencies-unknown-column",
                "error",
                f"dependencies names column(s) {sorted(unknown)} not present in `columns`.",
                "§2.2.13",
            ),
        )

    if self_referential:
        issues.append(
            Issue(
                path,
                "stats.dependencies-self-referential",
                "error",
                f"dependencies carries {self_referential} entry(ies) whose determinant and "
                f"dependent name the same column.",
                "§2.2.13",
            ),
        )

    if out_of_range:
        issues.append(
            Issue(
                path,
                "stats.dependencies-strength-out-of-range",
                "error",
                f"dependencies carries {out_of_range} entry(ies) whose strength is not in (0, 1].",
                "§2.2.13",
            ),
        )

    if direction_violations:
        issues.append(
            Issue(
                path,
                "stats.dependencies-direction-impossible",
                "error",
                f"dependencies carries {direction_violations} entry(ies) whose determinant has "
                f"lower cardinality than its dependent - impossible for that direction.",
                "§2.2.13",
            ),
        )

    if scoped:
        issues.append(
            Issue(
                path,
                "stats.dependencies-measured-under-scope",
                "error",
                "dependencies is non-empty on a file that also carries `scope`; a dependency "
                "measured over a sample is not a dependency.",
                "§2.2.13",
            ),
        )

    if row_count == 0:
        issues.append(
            Issue(
                path,
                "stats.dependencies-measured-on-empty-table",
                "error",
                "dependencies is non-empty on a table with row_count 0; every combination is "
                "trivially functional there and MUST be excluded.",
                "§2.2.13",
            ),
        )

    return issues


def _check_timeline(
    data: dict,
    path: str,
    columns: dict,
    row_count: int,
    scoped: bool,
    rows_scanned: int,
) -> list[Issue]:
    """SPEC 2.2.16: the anchor names a real, non-redacted temporal column, buckets are
    ascending by `start`, and `coverage` is the bounded share of the listed counts over
    `rows_scanned` - an overrun of which is reported from the operands, not the share.
    """

    block = data.get("timeline")

    if not isinstance(block, dict):
        return []

    issues: list[Issue] = []
    column = block.get("column")
    col = columns.get(column) if isinstance(column, str) else None

    if not isinstance(column, str) or col is None:
        issues.append(
            Issue(
                path,
                "stats.timeline-unknown-column",
                "error",
                f"timeline.column names {column!r}, not present in `columns`.",
                "§2.2.16",
            ),
        )
    else:
        if col.get("classification") != "temporal":
            issues.append(
                Issue(
                    path,
                    "stats.timeline-anchor-not-temporal",
                    "error",
                    f"timeline.column {column!r} classifies {col.get('classification')!r}, "
                    "not `temporal`.",
                    "§2.2.16",
                ),
            )

        if col.get("redacted") is not None:
            issues.append(
                Issue(
                    path,
                    "stats.timeline-anchor-redacted",
                    "error",
                    f"timeline.column {column!r} carries a `redacted` marker; the anchor "
                    "rule MUST never choose a redacted column.",
                    "§2.2.16",
                ),
            )

    if scoped:
        issues.append(
            Issue(
                path,
                "stats.timeline-under-scope",
                "error",
                "timeline is present on a file that also carries `scope`; a bucketed count "
                "over a sample is not a timeline.",
                "§2.2.16",
            ),
        )

    if row_count == 0:
        issues.append(
            Issue(
                path,
                "stats.timeline-on-empty-table",
                "error",
                "timeline is present on a table with row_count 0; there is nothing to bucket.",
                "§2.2.16",
            ),
        )

    buckets = [b for b in block.get("buckets") or [] if isinstance(b, dict)]
    starts = [b.get("start") for b in buckets if isinstance(b.get("start"), str)]

    if starts != sorted(starts):
        issues.append(
            Issue(
                path,
                "stats.timeline-buckets-unordered",
                "error",
                "timeline.buckets is not ascending by `start`.",
                "§2.2.16",
            ),
        )

    covered = sum(b.get("count") for b in buckets if isinstance(b.get("count"), int))

    if covered > rows_scanned:
        issues.append(
            Issue(
                path,
                "stats.timeline-buckets-exceed-rows-scanned",
                "warning",
                f"timeline bucket counts sum to {covered} over {rows_scanned} rows scanned; "
                f"the buckets and the row count were read in separate statements",
                "§2.2.16",
            ),
        )

    coverage = block.get("coverage")

    if isinstance(coverage, (int, float)):
        # A raw division here would reject every clamp `coverage_share` applies to an overrun.
        # `exhaustive` comes from the operands: read off the field, a false `1.0` would pass.
        expected = coverage_share(covered, rows_scanned, exhaustive=covered == rows_scanned)

        if _ratio_disagrees(coverage, expected):
            issues.append(
                Issue(
                    path,
                    "stats.timeline-coverage-mismatch",
                    "error",
                    f"timeline.coverage is {coverage}, but the listed bucket counts over "
                    f"rows_scanned computes to {expected}.",
                    "§2.2.16",
                ),
            )

    return issues


def _check_populated(data: dict, path: str, columns: dict) -> list[Issue]:
    """SPEC 2.2.4: `populated` requires `timeline` in the same file, and each instant lies
    within the anchor column's own measured `range`.

    Containment is a warning, not an error: the window and the anchor's bounds are read by
    separate statements, so an anchor advancing between them carries `to` past its own max.
    """

    timeline = data.get("timeline")
    anchor_name = timeline.get("column") if isinstance(timeline, dict) else None
    anchor_col = columns.get(anchor_name) if isinstance(anchor_name, str) else None
    anchor_range = anchor_col.get("range") if isinstance(anchor_col, dict) else None
    bounds = anchor_range if isinstance(anchor_range, dict) else {}
    lo_raw = bounds.get("min")
    hi_raw = bounds.get("max")
    lo = parse_instant(lo_raw)
    hi = parse_instant(hi_raw)

    issues: list[Issue] = []

    for col_name, col in columns.items():
        if not isinstance(col, dict):
            continue

        populated = col.get("populated")

        if not isinstance(populated, dict):
            continue

        col_path = f"{path}::columns.{col_name}"

        if anchor_name is None:
            issues.append(
                Issue(
                    col_path,
                    "stats.populated-without-timeline",
                    "error",
                    "populated is present but the file carries no timeline block to name "
                    "the anchor its instants are read against.",
                    "§2.2.4",
                ),
            )
            continue

        # The anchor's bounds hold for the whole loop, so skipping this column and stopping agree.
        if lo is None or hi is None:
            continue  # pragma: no mutate

        for key in ("from", "to"):
            instant = parse_instant(populated.get(key))

            if instant is not None and not lo <= instant <= hi:
                issues.append(
                    Issue(
                        col_path,
                        "stats.populated-out-of-anchor-range",
                        "warning",
                        f"populated.{key} is {populated.get(key)!r}, outside the anchor "
                        f"{anchor_name!r}'s own range [{lo_raw!r}, {hi_raw!r}]; the two were "
                        f"read in separate statements.",
                        "§2.2.4",
                    ),
                )

    return issues


def _check_null_pattern_columns(entries: list[dict], path: str, columns: dict) -> list[Issue]:
    """Every named column exists in this file, so a pattern is readable on its own."""

    unknown = sorted(
        {name for entry in entries for name in _pattern_columns(entry) if name not in columns},
    )

    if not unknown:
        return []

    return [
        Issue(
            path,
            "stats.null-patterns-unknown-column",
            "error",
            f"`null_patterns` names {unknown}, absent from this file's `columns` map",
            "§2.2.10",
        ),
    ]


def _check_null_pattern_distinctness(entries: list[dict], path: str) -> list[Issue]:
    """Each combination appears once, or the entries do not partition anything - a duplicate
    double-counts the rows it describes without either count being wrong on its own.
    """

    seen = [_pattern_columns(entry) for entry in entries]
    repeated = sorted({combination for combination in seen if seen.count(combination) > 1})

    if not repeated:
        return []

    return [
        Issue(
            path,
            "stats.null-patterns-duplicate-combination",
            "error",
            f"`null_patterns` lists {[list(c) for c in repeated]} more than once; entries "
            f"partition the rows they cover, so each combination appears at most once",
            "§2.2.10",
        ),
    ]


def _check_null_pattern_order(entries: list[dict], path: str) -> list[Issue]:
    """SPEC 2.2.10: count descending, ties by ascending column-name array."""

    keys = [(-_pattern_count(entry), _pattern_columns(entry)) for entry in entries]

    if keys == sorted(keys):
        return []

    return [
        Issue(
            path,
            "stats.null-patterns-not-ordered",
            "error",
            "`null_patterns.patterns` is not ordered by `count` descending with ties broken "
            "by ascending `columns`",
            "§2.2.10",
        ),
    ]


def _check_null_pattern_totals(
    entries: list[dict],
    block: dict,
    path: str,
    rows_scanned: int,
) -> list[Issue]:
    """The listed counts fit inside the scanned rows, and `coverage` is their share."""

    issues: list[Issue] = []
    listed = sum(_pattern_count(entry) for entry in entries)

    if listed > rows_scanned:
        detail = (
            f"`null_patterns` counts sum to {listed} over {rows_scanned} rows scanned; "
            f"the entries partition the rows they cover, so they cannot exceed them"
        )

        if _overrun_explained(block):
            issues.append(
                Issue(
                    path,
                    "stats.null-patterns-sum-exceeds-rows-scanned-bounded",
                    "warning",
                    detail,
                    "§2.2.10",
                ),
            )
        else:
            issues.append(
                Issue(
                    path,
                    "stats.null-patterns-sum-exceeds-rows-scanned",
                    "error",
                    detail,
                    "§2.2.10",
                ),
            )

    coverage = block.get("coverage")

    if not isinstance(coverage, (int, float)) or isinstance(coverage, bool):
        return issues

    # Recomputed through `coverage_share`, which clamps a truncated census below 1.0, so a
    # census whose omitted tail rounds away is not rejected as its producer's own error. The
    # clamp hides nothing: an incoherent read is checked above, against the operands.
    expected = coverage_share(listed, rows_scanned, exhaustive=_is_exhaustive(coverage))

    if _ratio_disagrees(coverage, expected):
        issues.append(
            Issue(
                path,
                "stats.null-patterns-coverage-mismatch",
                "error",
                f"`null_patterns.coverage` is {coverage} but the listed counts ({listed}) over "
                f"the rows scanned ({rows_scanned}) give {expected}",
                "§2.2.10",
            ),
        )

    return issues


def _check_null_pattern_reconciliation(
    entries: list[dict],
    block: dict,
    path: str,
    columns: dict,
) -> list[Issue]:
    """Per column, the patterns naming it account for at most its own `null_count`.

    Exactly its `null_count` at `coverage: 1.0`, where every row is described by some entry.
    """

    coverage = block.get("coverage")
    complete = (
        isinstance(coverage, (int, float)) and not isinstance(coverage, bool) and coverage == 1.0  # noqa: RUF069 - coverage 1.0 is the exhaustive sentinel
    )
    implied: dict[str, int] = {}

    for entry in entries:
        for name in _pattern_columns(entry):
            implied[name] = implied.get(name, 0) + _pattern_count(entry)

    issues: list[Issue] = []

    for name, col in columns.items():
        if not isinstance(col, dict) or not isinstance(col.get("null_count"), int):
            continue

        null_count = col["null_count"]
        counted = implied.get(name, 0)

        if counted > null_count or (complete and counted != null_count):
            detail = (
                f"the `null_patterns` entries naming {name!r} account for {counted} null "
                f"rows, but the column reports null_count {null_count}"
            )

            if _overrun_explained(block):
                issues.append(
                    Issue(
                        path,
                        "stats.null-patterns-reconciliation-mismatch-bounded",
                        "warning",
                        detail,
                        "§2.2.10",
                    ),
                )
            else:
                issues.append(
                    Issue(
                        path,
                        "stats.null-patterns-reconciliation-mismatch",
                        "error",
                        detail,
                        "§2.2.10",
                    ),
                )

    return issues


def _overrun_explained(block: dict) -> bool:
    """Whether a census overrun can only be writes between its reads (SPEC 2.2.10).

    `bounded` discloses it; a capped list (coverage < 1.0, no `coverage_method`) covers fewer rows.
    """

    coverage = block.get("coverage")
    method = block.get("coverage_method")
    truncated = (
        method is None
        and isinstance(coverage, (int, float))
        and not isinstance(coverage, bool)
        and coverage < 1.0
    )

    return method == "bounded" or truncated


def _pattern_columns(entry: dict) -> tuple[str, ...]:
    names = entry.get("columns")

    return tuple(n for n in names if isinstance(n, str)) if isinstance(names, list) else ()


def _pattern_count(entry: dict) -> int:
    count = entry.get("count")

    return count if isinstance(count, int) and not isinstance(count, bool) else 0


def _rows_scanned(data: dict, row_count: int) -> int:
    """Rows the statistics were measured over; the table's own count by default."""

    scope = data.get("scope")

    if not isinstance(scope, dict):
        return row_count

    value = scope.get("rows_scanned")

    return value if isinstance(value, int) else row_count


def _check_scope(data: dict, path: str, row_count: int) -> list[Issue]:
    """Validate the optional subset-provenance block per SPEC 2.2.8.

    `rows_scanned` above an exact `row_count` is impossible and reported; above an estimated
    one it is a lagging estimate, which SPEC 2.2.8 sanctions.
    """

    scope = data.get("scope")

    if scope is None:
        return []

    scope_path = f"{path}::scope"

    if not isinstance(scope, dict):
        return [
            Issue(
                scope_path,
                "stats.scope-not-a-mapping",
                "error",
                f"scope must be a mapping, got {type(scope).__name__}.",
                "§2.2.8",
            ),
        ]

    issues: list[Issue] = []
    rows_scanned = scope.get("rows_scanned")
    sample = scope.get("sample")
    has_filter = isinstance(scope.get("filter"), str)
    # Only an explicit `approximate` relaxes the rule; missing or unrecognized does not.
    row_count_method = data.get("row_count_method")

    if not isinstance(rows_scanned, int):
        issues.append(
            Issue(
                scope_path,
                "stats.scope-missing-rows-scanned",
                "error",
                "scope is present but carries no integer rows_scanned.",
                "§2.2.8",
            ),
        )
    elif rows_scanned > row_count and row_count_method != "approximate":
        issues.append(
            Issue(
                scope_path,
                "stats.scope-rows-scanned-exceeds-row-count",
                "error",
                f"rows_scanned={rows_scanned} exceeds row_count={row_count} and "
                f"row_count_method is {row_count_method!r}; a subset cannot be larger than the "
                f"set unless the set was estimated.",
                "§2.2.8",
            ),
        )

    if sample is not None and (not isinstance(sample, (int, float)) or not 0 < sample <= 1):
        issues.append(
            Issue(
                scope_path,
                "stats.scope-sample-out-of-range",
                "error",
                f"sample={sample!r} is outside the interval (0, 1].",
                "§2.2.8",
            ),
        )

    # Presence, not validity: two narrowing keys is the violation, whatever they hold.
    if "sample" in scope and "filter" in scope:
        issues.append(
            Issue(
                scope_path,
                "stats.scope-sample-and-filter",
                "error",
                "scope carries both sample and filter; a table is narrowed by a predicate or "
                "by a fraction, never both.",
                "§2.2.8",
            ),
        )

    if rows_scanned == row_count and sample is None and not has_filter:
        issues.append(
            Issue(
                scope_path,
                "stats.scope-asserts-nothing",
                "warning",
                "scope covers the whole table and records neither sample nor filter; omit it.",
                "§2.2.8",
            ),
        )

    return issues


# Catalog/DDL-derivable per-column fields - never a query result. Mirrors the schema's own
# CatalogOnlyColumn definition, so the two cannot disagree about what is permitted.
_CATALOG_ONLY_COLUMN_FIELDS = frozenset(
    {
        "sql_type",
        "nullable",
        "classification",
        "physical_name",
        "collation",
        "physical_layout_key",
        "derived_from",
    },
)


def _check_catalog_only_columns(
    columns: dict,
    path: str,
    *,
    catalog_only: bool,
) -> list[Issue]:
    """SPEC 2.2.15: a file stating no query was issued may not publish a measurement.

    The schema's CatalogOnlyColumn already forbids these structurally; this names the
    offending column and field, which a bare schema violation does not.
    """

    if not catalog_only:
        return []

    issues: list[Issue] = []

    for col_name, col in columns.items():
        if not isinstance(col, dict):
            continue

        measured = sorted(set(col) - _CATALOG_ONLY_COLUMN_FIELDS)

        if measured:
            issues.append(
                Issue(
                    f"{path}::columns.{col_name}",
                    "stats.measurement-under-catalog-only",
                    "error",
                    f"catalog_only states no query was issued, but this column carries "
                    f"{', '.join(measured)} - a measurement.",
                    "§2.2.15",
                ),
            )

    return issues


def _check_matrix(
    col: dict,
    col_path: str,
    classification: str,
    rows_scanned: int,
    *,
    part: str | None = None,
) -> list[Issue]:
    issues: list[Issue] = []
    required, forbidden, exceptions = _matrix_cells(col, classification, rows_scanned, part=part)

    for field in required:
        if field not in col:
            issues.append(
                Issue(
                    col_path,
                    "stats.missing-required-field-for-classification",
                    "error",
                    f"Column with classification={classification!r} is missing required field {field!r}.",
                    "§2.2.3",
                ),
            )

    for field in forbidden:
        if field in col:
            cell = exceptions.get(field)
            issues.append(
                Issue(
                    col_path,
                    "stats.forbidden-field-for-classification",
                    "error",
                    f"Column with classification={classification!r} MUST NOT emit field {field!r}"
                    + (f", since {cell.reason}." if cell is not None else "."),
                    cell.spec_ref if cell is not None else "§2.2.3",
                ),
            )

    issues.extend(_check_inferred_matrix(col, col_path, classification, part=part is not None))

    return issues


def _required_fields(classification: str, *, part: bool) -> frozenset[str]:
    if part:
        return part_required_fields(classification)

    return _REQUIRED_BY_CLASSIFICATION[classification]


def unmeasured_of(col: dict) -> frozenset[str]:
    """The field names the column declares it could not measure (SPEC 2.2.4), or an empty set."""

    value = col.get("unmeasured")

    if not isinstance(value, list):
        return frozenset()

    return frozenset(name for name in value if isinstance(name, str))


def _matrix_cells(
    col: dict,
    classification: str,
    rows_scanned: int,
    *,
    part: str | None = None,
) -> tuple[set[str], set[str], dict[str, _ConditionalCell]]:
    """The required and forbidden field sets for one column, exceptions applied.

    Each moved field carries the exception that moved it, so a rejection names the condition.
    """

    required = set(_required_fields(classification, part=part is not None))
    forbidden = set(
        part_forbidden_fields(classification)
        if part is not None
        else _FORBIDDEN_BY_CLASSIFICATION[classification],
    )
    exceptions: dict[str, _ConditionalCell] = {}

    sql_type = col.get("sql_type")

    if part is not None and part_paths.pools_floats(part, classification, str(sql_type)):
        required -= _POOLED_FLOAT_FIELDS
        forbidden |= _POOLED_FLOAT_FIELDS
        exceptions.update(dict.fromkeys(_POOLED_FLOAT_FIELDS, _POOLED_FLOAT_CELL))

    for cell in _CONDITIONAL_CELLS:
        if classification not in cell.classifications or not cell.holds(col, rows_scanned):
            continue

        required -= cell.fields
        forbidden |= cell.fields
        exceptions.update(dict.fromkeys(cell.fields, cell))

    # SPEC 2.2.4: a field the column names unmeasured stops being required, and does not become
    # forbidden - `_check_unmeasured` reports an emitted one, so adding it here would charge twice.
    required -= unmeasured_of(col)

    return required, forbidden, exceptions


def _check_inferred_matrix(
    col: dict,
    col_path: str,
    classification: str,
    *,
    part: bool = False,
) -> list[Issue]:
    """Check the `inferred.*` forbidden rows of the matrix, which a flat key test cannot reach -
    same code as the flat rows, with the dotted name in the detail; none is ever REQUIRED.
    """

    inferred = col.get("inferred")

    if not isinstance(inferred, dict):
        return []

    return [
        Issue(
            col_path,
            "stats.forbidden-field-for-classification",
            "error",
            f"Column with classification={classification!r} MUST NOT emit field 'inferred.{name}'.",
            "§2.2.3",
        )
        for name in sorted(
            _FORBIDDEN_INFERRED_BY_CLASSIFICATION.get(classification, set())
            | (_PART_FORBIDDEN_INFERRED if part else set()),
        )
        if name in inferred
    ]


def _check_candidate_key(col: dict, col_path: str, rows_scanned: int) -> list[Issue]:
    """SPEC 4.2: `candidate_key` agrees with the ratio and `candidate_key_exception` with the counts.

    Independent of classification: it applies to every column carrying a cardinality.
    """

    cardinality = col.get("cardinality")
    cardinality_ratio = col.get("cardinality_ratio")
    cardinality_method = col.get("cardinality_method")
    null_count = col.get("null_count")

    if not (
        isinstance(cardinality, int)
        and isinstance(cardinality_ratio, (int, float))
        and not isinstance(cardinality_ratio, bool)
        and isinstance(cardinality_method, str)
        and isinstance(null_count, int)
    ):
        return []

    inferred = _inferred_of(col)
    expected_key = is_candidate_key(cardinality, float(cardinality_ratio)) or None
    observed_key = inferred.get("candidate_key")
    issues: list[Issue] = []

    if observed_key != expected_key:
        issues.append(
            Issue(
                col_path,
                "stats.candidate-key-mismatch",
                "error",
                f"inferred.candidate_key={observed_key!r} disagrees with the recomputed "
                f"value {expected_key!r} for cardinality_ratio={cardinality_ratio!r}.",
                "§4.2",
            ),
        )

    expected_exception = (
        compute_candidate_key_exception(
            cardinality,
            cardinality_method,
            rows_scanned,
            null_count,
        )
        if expected_key
        else None
    )
    observed_exception = inferred.get("candidate_key_exception")

    if observed_exception != expected_exception:
        issues.append(
            Issue(
                col_path,
                "stats.candidate-key-exception-mismatch",
                "error",
                f"inferred.candidate_key_exception={observed_exception!r} disagrees with the "
                f"recomputed value {expected_exception!r}.",
                "§4.2",
            ),
        )

    return issues


def _check_population_marker(
    col: dict,
    col_path: str,
    *,
    scoped: bool,
    rows_scanned: int,
) -> list[Issue]:
    """SPEC 2.2.8: every column echoes `rows_scanned` when the file is scoped, never otherwise.

    Presence is decided by the file's own `scope` block, not by `classification`.
    """

    marker = col.get("rows_scanned")
    expected = rows_scanned if scoped else None

    if marker != expected:
        return [
            Issue(
                col_path,
                "stats.population-marker-mismatch",
                "error",
                f"rows_scanned={marker!r} but the file's scope requires {expected!r}.",
                "§2.2.8",
            ),
        ]

    return []


def _check_count_invariants(col: dict, col_path: str, rows_scanned: int) -> list[Issue]:
    issues: list[Issue] = []
    null_count = col.get("null_count")
    cardinality = col.get("cardinality")
    values = col.get("values")

    if isinstance(null_count, int) and null_count > rows_scanned:
        issues.append(
            Issue(
                col_path,
                "stats.null-count-exceeds-row-count",
                "error",
                f"null_count={null_count} exceeds the scanned row count {rows_scanned}.",
                "§2.2.7",
            ),
        )

    # `nullable` is a DDL fact (SPEC 2.2.2), not a data measurement, so it cannot legitimately
    # disagree with a NULL the same column's own scan already counted.
    if col.get("nullable") is False and isinstance(null_count, int) and null_count > 0:
        issues.append(
            Issue(
                col_path,
                "stats.nullable-contradicts-null-count",
                "error",
                f"nullable=False but null_count={null_count}; a column declared "
                f"non-nullable cannot have scanned a NULL.",
                "§2.2.2",
            ),
        )

    if (
        isinstance(cardinality, int)
        and isinstance(null_count, int)
        and cardinality > max(rows_scanned - null_count, 0)
    ):
        issues.append(
            Issue(
                col_path,
                "stats.cardinality-exceeds-row-count",
                "error",
                f"cardinality={cardinality} exceeds the non-null scanned count "
                f"{rows_scanned - null_count}.",
                "§2.2.7",
            ),
        )

    # Wherever one is published the bound applies, over the same population the cardinality
    # check above uses; a redacted column publishes none (SPEC 2.2.9).
    if isinstance(null_count, int):
        non_null = max(rows_scanned - null_count, 0)

        for field in (
            "zero_count",
            "negative_count",
            "empty_count",
            "quantized_count",
            "non_finite_count",
        ):
            issues.extend(_degenerate_count_issue(col_path, field, col.get(field), non_null))

    # Recomputed through the producer's own pure-arithmetic rules. Unlike values_coverage
    # neither rule clamps: the impossible input (a count exceeding rows_scanned) is caught
    # above, so there is no operand check to read around.
    if isinstance(null_count, int):
        null_rate = col.get("null_rate")

        if isinstance(null_rate, (int, float)) and not isinstance(null_rate, bool):
            expected_rate = compute_null_rate(null_count, rows_scanned)

            if _ratio_disagrees(float(null_rate), expected_rate):
                issues.append(
                    Issue(
                        col_path,
                        "stats.null-rate-mismatch",
                        "error",
                        f"null_rate={null_rate} disagrees with null_count={null_count} of "
                        f"rows_scanned={rows_scanned} ({expected_rate}).",
                        "§2.2.6",
                    ),
                )

    if isinstance(cardinality, int):
        cardinality_ratio = col.get("cardinality_ratio")

        if isinstance(cardinality_ratio, (int, float)) and not isinstance(cardinality_ratio, bool):
            expected_ratio = compute_cardinality_ratio(cardinality, rows_scanned)

            if _ratio_disagrees(float(cardinality_ratio), expected_ratio):
                issues.append(
                    Issue(
                        col_path,
                        "stats.cardinality-ratio-mismatch",
                        "error",
                        f"cardinality_ratio={cardinality_ratio} disagrees with "
                        f"cardinality={cardinality} of rows_scanned={rows_scanned} "
                        f"({expected_ratio}).",
                        "§2.2.6",
                    ),
                )

    if isinstance(values, list) and isinstance(null_count, int):
        listed = _listed_total(values)
        non_null = max(rows_scanned - null_count, 0)
        coverage = col.get("values_coverage")
        exhaustive = _is_exhaustive(coverage)

        # An exhaustive list carries the whole column, so its counts must add up.
        if exhaustive and listed != non_null:
            issues.append(
                Issue(
                    col_path,
                    "stats.values-sum-mismatch",
                    "warning",
                    f"values_coverage is 1.0 but the listed counts ({listed}) do not equal "
                    f"the non-null scanned count ({non_null}).",
                    "§2.2.4",
                ),
            )
        elif is_incoherent(listed, non_null):
            # `coverage_share` clamps this case to its ceiling, so the comparison below
            # never sees it; the operands are checked directly instead of the clamped output.
            issues.append(
                Issue(
                    col_path,
                    "stats.values-sum-mismatch",
                    "warning",
                    f"listed value counts ({listed}) exceed the non-null scanned count "
                    f"({non_null}); values and null_count were read in separate statements.",
                    "§2.2.4",
                ),
            )

        if isinstance(coverage, (int, float)) and not isinstance(coverage, bool) and non_null:
            # Recomputed via coverage_share, so the compare uses the producer's own clamped rule.
            expected = coverage_share(listed, non_null, exhaustive=exhaustive)

            if _ratio_disagrees(float(coverage), expected):
                issues.append(
                    Issue(
                        col_path,
                        "stats.values-coverage-mismatch",
                        "warning",
                        f"values_coverage={coverage} disagrees with the listed counts "
                        f"({listed} of {non_null} = {expected}).",
                        "§2.2.4",
                    ),
                )

        # An exhaustive list carries every distinct non-null value, so its entry count must
        # equal cardinality; gated on `exact`, since an estimate may legitimately disagree.
        if (
            exhaustive
            and isinstance(cardinality, int)
            and col.get("cardinality_method") == "exact"
            and len(values) != cardinality
        ):
            detail = (
                f"the values list carries {len(values)} entries but cardinality is "
                f"{cardinality}; an exhaustive list must carry exactly cardinality entries."
            )

            if len(values) < cardinality:
                # `bounded` (SPEC 2.2.4) is the producer disclosing that values and cardinality
                # were not read at the same instant - the disagreement here is already named.
                if col.get("values_coverage_method") == "bounded":
                    issues.append(
                        Issue(
                            col_path,
                            "stats.values-list-short-of-cardinality-bounded",
                            "warning",
                            detail,
                            "§2.2.4",
                        ),
                    )
                else:
                    issues.append(
                        Issue(
                            col_path,
                            "stats.values-list-short-of-cardinality",
                            "error",
                            detail,
                            "§2.2.4",
                        ),
                    )
            else:
                issues.append(
                    Issue(
                        col_path,
                        "stats.values-list-exceeds-cardinality",
                        "warning",
                        detail,
                        "§2.2.4",
                    ),
                )

    return issues


def _check_value_order(col: dict, col_path: str) -> list[Issue]:
    """Verify the SPEC 2.2.4 ordering: count DESC, ties by published text."""

    values = col.get("values")

    if not isinstance(values, list) or len(values) < 2:
        return []

    # `mask` and `drop` leave no literal for the SPEC 2.2.4 tie-break; a `hash` digest is one.
    by_count_only = is_redacted(col) and col.get("redacted") != "hash"
    keys = [
        (-int(e["count"]),)
        if by_count_only
        else value_order_key(int(e["count"]), _published_text(e.get("value")))
        for e in values
        if isinstance(e, dict) and isinstance(e.get("count"), int)
    ]

    if len(keys) != len(values) or keys == sorted(keys):
        return []

    return [
        Issue(
            col_path,
            "stats.values-not-ordered",
            "error",
            "values is not ordered by count descending with ties by the published text of value.",
            "§2.2.4",
        ),
    ]


def _check_distinct_values(col: dict, col_path: str) -> list[Issue]:
    """No value repeats in one list: same kind and published text; `mask` and `drop` are exempt."""

    values = col.get("values")

    if not isinstance(values, list) or (is_redacted(col) and col.get("redacted") != "hash"):
        return []

    seen: set[tuple[str, str]] = set()
    repeated: dict[tuple[str, str], Any] = {}

    for entry in values:
        if not isinstance(entry, dict) or "value" not in entry:
            continue

        value = entry["value"]
        kind = (
            "boolean"
            if isinstance(value, bool)
            else "number"
            if isinstance(value, (int, float))
            else "string"
        )
        key = (kind, _published_text(value))

        if key in seen:
            repeated.setdefault(key, value)

        seen.add(key)

    return [
        Issue(
            col_path,
            "stats.values-duplicate-value",
            "error",
            f"values lists {value!r} more than once; each entry is one distinct value of the "
            "column, so a repeated value is another value published under its literal.",
            "§2.2.4",
        )
        for value in repeated.values()
    ]


def _published_text(value: Any) -> str:
    """The text a value is written as: a number's own source, else its artifact spelling."""

    source = getattr(value, "source", None)

    if isinstance(source, str):
        return source

    try:
        return scalar_text(value)
    except TypeError:
        return str(value)


def _check_spelling_groups(col: dict, col_path: str) -> list[Issue]:
    """A `spelling_of` names a canonical entry of the same list, and folds to it (SPEC 2.2.4)."""

    values = col.get("values")

    if not isinstance(values, list) or is_redacted(col):
        return []

    entries = [e for e in values if isinstance(e, dict)]
    canonical = {str(e["value"]) for e in entries if "value" in e and "spelling_of" not in e}
    issues = []

    for entry in entries:
        if "spelling_of" not in entry:
            continue

        target = entry["spelling_of"]
        value = entry.get("value")

        if str(target) not in canonical:
            issues.append(
                Issue(
                    col_path,
                    "stats.spelling-of-target-unlisted",
                    "error",
                    f"values entry {value!r} carries spelling_of={target!r}, which is not a "
                    "listed value without a spelling_of of its own.",
                    "§2.2.4",
                ),
            )
        elif not (isinstance(value, str) and isinstance(target, str)) or fold(value) != fold(
            target,
        ):
            issues.append(
                Issue(
                    col_path,
                    "stats.spelling-of-key-mismatch",
                    "error",
                    f"values entry {value!r} carries spelling_of={target!r} but the two do not "
                    "fold to one key (trimmed, lower-cased).",
                    "§2.2.4",
                ),
            )

    return issues


def _listed_total(values: list) -> int:
    return sum(
        int(e["count"]) for e in values if isinstance(e, dict) and isinstance(e.get("count"), int)
    )


def _is_exhaustive(coverage: object) -> bool:
    """True when the list claims to carry the whole column."""

    return isinstance(coverage, (int, float)) and not isinstance(coverage, bool) and coverage == 1.0  # noqa: RUF069 - coverage 1.0 is the exhaustive sentinel


def _check_unmeasured(
    col: dict,
    col_path: str,
    classification: str,
    rows_scanned: int,
    *,
    part: bool = False,
) -> list[Issue]:
    """SPEC 2.2.4: a named field must be absent, and must be one the matrix required - otherwise
    the marker either contradicts a measurement or absorbs the structural absences SPEC 7.2 covers.
    """

    named = unmeasured_of(col)

    if not named:
        return []

    issues: list[Issue] = []
    # Against the UNEXEMPTED matrix: `_matrix_cells` has already moved these out of `required`,
    # so asking it here would report every name as unrequired.
    required = set(_required_fields(classification, part=part))

    for cell in _CONDITIONAL_CELLS:
        if classification in cell.classifications and cell.holds(col, rows_scanned):
            required -= cell.fields

    required |= sample_verdicts(classification)

    for field in sorted(named):
        if emits(col, field):
            issues.append(
                Issue(
                    col_path,
                    "stats.unmeasured-names-emitted-field",
                    "error",
                    f"unmeasured names {field!r}, which this column also emits.",
                    "§2.2.4",
                ),
            )
        elif field not in required:
            issues.append(
                Issue(
                    col_path,
                    "stats.unmeasured-names-unrequired-field",
                    "error",
                    f"unmeasured names {field!r}, which classification={classification!r} "
                    f"does not require; its absence needs no marker.",
                    "§2.2.4",
                ),
            )

    return issues


def _table_unmeasured_of(data: dict) -> frozenset[str]:
    """The table-level blocks the file declares it could not measure (SPEC 2.2.1)."""

    value = data.get("unmeasured")

    if not isinstance(value, list):
        return frozenset()

    return frozenset(name for name in value if isinstance(name, str))


def _check_table_unmeasured(data: dict, path: str) -> list[Issue]:
    """SPEC 2.2.1: a named table-level block must be absent, for the column rule's own reason."""

    return [
        Issue(
            path,
            "stats.unmeasured-names-emitted-block",
            "error",
            f"unmeasured names {block!r}, which this file also emits.",
            "§2.2.1",
        )
        for block in sorted(_table_unmeasured_of(data))
        if data.get(block) is not None
    ]


def _check_disabled(data: dict, path: str) -> list[Issue]:
    """SPEC 2.2.21: a switched-off measurement emits nothing, and is never also named unmeasured."""

    disabled = disabled_of(data)

    if not disabled:
        return []

    issues: list[Issue] = []
    unmeasured = set(_table_unmeasured_of(data))

    for name in sorted(disabled):
        for block in BLOCKS_OF.get(name, ()):
            if data.get(block) is not None:
                issues.append(_disabled_emitted(path, name, block))

            if block in unmeasured:
                issues.append(_disabled_unmeasured(path, name, block))

    columns = data.get("columns")

    for col_name, col in columns.items() if isinstance(columns, dict) else ():
        if not isinstance(col, dict):
            continue

        owners = [(f"{path}::columns.{col_name}", col)]
        parts = col.get("parts")

        if isinstance(parts, dict):
            owners += [
                (f"{path}::columns.{col_name}.parts.{part}", block)
                for part, block in parts.items()
                if isinstance(block, dict)
            ]

        for where, block in owners:
            named = unmeasured_of(block)

            for name in sorted(disabled):
                for field in COLUMN_FIELDS_OF.get(name, ()):
                    if emits(block, field):
                        issues.append(_disabled_emitted(where, name, field))

                    if field in named:
                        issues.append(_disabled_unmeasured(where, name, field))

    return issues


def _disabled_emitted(where: str, name: str, field: str) -> Issue:
    return Issue(
        where,
        "stats.disabled-names-emitted-field",
        "error",
        f"disabled names {name!r}, which switches off {field!r}, but it is emitted.",
        "§2.2.21",
    )


def _disabled_unmeasured(where: str, name: str, field: str) -> Issue:
    return Issue(
        where,
        "stats.disabled-and-unmeasured",
        "error",
        f"unmeasured names {field!r}, which belongs to {name!r}, switched off in disabled.",
        "§2.2.21",
    )


def _check_distribution(col: dict, col_path: str) -> list[Issue]:
    """Verify distribution against an exhaustive `values` list, when verifiable.

    A truncated list shows the minimum frequency of a prefix, not the column's.
    """

    distribution = col.get("distribution")
    values = col.get("values")

    if not (isinstance(distribution, str) and isinstance(values, list) and values):
        return []

    if not _is_exhaustive(col.get("values_coverage")):
        return []

    counts = [
        int(e["count"])
        for e in values
        if isinstance(e, dict) and isinstance(e.get("count"), int) and e["count"] >= 0
    ]

    if not counts:
        return []

    total = sum(counts)

    if total == 0:
        return []

    top = max(counts)
    bot = min(counts) if min(counts) > 0 else 1
    expected = _distribution_for_categorical(top, bot, total)

    if distribution != expected:
        return [
            Issue(
                col_path,
                "stats.distribution-mismatch",
                "warning",
                f"distribution={distribution!r} disagrees with the value list; "
                f"expected {expected!r}.",
                "§2.2.5",
            ),
        ]

    return []


def _check_frequencies_distribution(col: dict, col_path: str, rows_scanned: int) -> list[Issue]:
    """Verify `distribution` against `frequencies` on numeric/temporal columns.

    Those two carry no `values` list for `_check_distribution` to recompute from. Exact rather
    than heuristic - `frequencies` comes from the same top-N fetch the verdict does - hence the
    error severity. Only runs where `cardinality` is exact.
    """

    distribution = col.get("distribution")
    frequencies = col.get("frequencies")
    null_count = col.get("null_count")
    cardinality = col.get("cardinality")

    if not (isinstance(distribution, str) and isinstance(frequencies, dict)):
        return []

    if col.get("cardinality_method") != "exact":
        return []

    if not isinstance(null_count, int) or isinstance(null_count, bool):
        return []

    if not isinstance(cardinality, int) or isinstance(cardinality, bool):
        return []

    counts = [frequencies.get(k) for k in ("top", "bottom", "listed", "total")]

    if not all(isinstance(c, int) and not isinstance(c, bool) for c in counts):
        return []

    top, bottom, listed, total = counts
    non_null = max(rows_scanned - null_count, 0)
    exhaustive = listed == cardinality
    expected = _distribution_for_frequencies(
        top,
        bottom,
        listed,
        total,
        non_null,
        exhaustive=exhaustive,
    )

    if distribution != expected:
        return [
            Issue(
                col_path,
                "stats.distribution-contradicts-frequencies",
                "error",
                f"distribution={distribution!r} disagrees with frequencies "
                f"(top={top}, bottom={bottom}, listed={listed}, total={total}); "
                f"expected {expected!r}.",
                "§2.2.5",
            ),
        ]

    return []


def _check_redaction_marker(col: dict, col_path: str) -> list[Issue]:
    """A value entry carrying no literal must say why (SPEC 2.2.9)."""

    values = col.get("values")

    if not isinstance(values, list) or col.get("redacted") is not None:
        return []

    if any(isinstance(e, dict) and "value" not in e for e in values):
        return [
            Issue(
                col_path,
                "stats.redacted-without-marker",
                "error",
                "a values entry carries no `value` but the column declares no `redacted` primitive.",
                "§2.2.9",
            ),
        ]

    return []


def _check_redacted_literals(col: dict, col_path: str) -> list[Issue]:
    """A marked column or part publishes no literal its primitive withholds (SPEC 2.2.9, 2.2.4).

    The detail counts the offending literals and never quotes one: check output lands in logs.
    """

    primitive = col.get("redacted")

    if primitive not in ("mask", "hash", "drop"):
        return []

    values = col.get("values")
    entries = [e for e in values if isinstance(e, dict)] if isinstance(values, list) else []
    offending = {"spelling_of": sum("spelling_of" in e for e in entries)}

    if primitive == "drop":
        offending["values"] = sum(e.get("value") is not None for e in entries)
    else:
        rng = col.get("range")
        percentiles = col.get("percentiles")
        offending["values"] = _off_form(primitive, [e.get("value") for e in entries])
        offending["range"] = _off_form(
            primitive,
            [rng.get("min"), rng.get("max")] if isinstance(rng, dict) else [],
        )
        offending["percentiles"] = _off_form(
            primitive,
            list(percentiles.values()) if isinstance(percentiles, dict) else [],
        )

    return [
        Issue(
            col_path,
            "stats.redacted-literal-published",
            "error",
            (
                f"spelling_of appears on {count} values entries of a redacted={primitive!r} "
                "column; a redacted column MUST NOT emit spelling_of (§2.2.4)."
                if field == "spelling_of"
                else f"{field} carries {count} literal(s) a redacted={primitive!r} column "
                f"withholds; {_REDACTED_LITERAL_RULE[primitive]}."
            ),
            "§2.2.9",
        )
        for field, count in sorted(offending.items())
        if count
    ]


def _off_form(primitive: str, literals: list[Any]) -> int:
    holds = is_digest if primitive == "hash" else lambda literal: literal == MASK_PLACEHOLDER

    return sum(literal is not None and not holds(literal) for literal in literals)


def _check_geometry(col: dict, col_path: str, rows_scanned: int) -> list[Issue]:
    """SPEC 2.2.4: each `geometry` list partitions the non-null values; an `extent` is a box."""

    issues: list[Issue] = []
    geometry = col.get("geometry")
    null_count = col.get("null_count")

    if isinstance(geometry, dict) and isinstance(null_count, int):
        non_null = rows_scanned - null_count
        mismatched = [
            name
            for name in ("kinds", "srids", "dimensions")
            if isinstance(geometry.get(name), list)
            and sum(e.get("count", 0) for e in geometry[name] if isinstance(e, dict)) != non_null
        ]
        mismatched += [
            name
            for name in ("empty_count", "invalid_count")
            if isinstance(geometry.get(name), int) and geometry[name] > non_null
        ]

        if mismatched:
            issues.append(
                Issue(
                    col_path,
                    "stats.geometry-count-mismatch",
                    "error",
                    f"geometry {', '.join(mismatched)} disagree with the {non_null} non-null "
                    f"value(s) scanned.",
                    "§2.2.4",
                ),
            )

    extent = col.get("extent")

    if isinstance(extent, dict) and any(
        isinstance(extent.get(lo), (int, float))
        and isinstance(extent.get(hi), (int, float))
        and extent[lo] > extent[hi]
        for lo, hi in (("min_x", "max_x"), ("min_y", "max_y"))
    ):
        issues.append(
            Issue(
                col_path,
                "stats.extent-inverted",
                "error",
                f"extent has a minimum above its maximum: {extent!r}.",
                "§2.2.4",
            ),
        )

    return issues


def _check_vector_bounds(col: dict, col_path: str) -> list[Issue]:
    """SPEC 2.2.4: `dimension` and `norm` each name a minimum no greater than their maximum."""

    inverted = [
        name
        for name in ("dimension", "norm")
        if isinstance(bounds := col.get(name), dict)
        and isinstance(bounds.get("min"), (int, float))
        and isinstance(bounds.get("max"), (int, float))
        and bounds["min"] > bounds["max"]
    ]

    if not inverted:
        return []

    return [
        Issue(
            col_path,
            "stats.vector-bounds-inverted",
            "error",
            f"{', '.join(inverted)} has a minimum above its maximum.",
            "§2.2.4",
        ),
    ]


def _check_types_sum(col: dict, col_path: str, rows_scanned: int) -> list[Issue]:
    """SPEC 2.2.4: `types` counts every non-null value of its population exactly once."""

    types = col.get("types")
    null_count = col.get("null_count")

    if not isinstance(types, dict) or not isinstance(null_count, int):
        return []

    counted = sum(n for n in types.values() if isinstance(n, int))

    if counted == rows_scanned - null_count:
        return []

    return [
        Issue(
            col_path,
            "stats.types-sum-mismatch",
            "warning",
            f"types sums to {counted}, but the population less null_count is "
            f"{rows_scanned - null_count}.",
            "§2.2.4",
        ),
    ]


def _check_unflagged_secret(
    col: dict,
    col_path: str,
    enclosing_sensitivity: str | None = None,
) -> list[Issue]:
    """SPEC 4.4.3: the detail counts the literals and never quotes one - check output lands in logs."""

    inferred = col.get("inferred")
    own = inferred.get("sensitivity") if isinstance(inferred, dict) else None

    if isinstance(own, str) or isinstance(enclosing_sensitivity, str):
        return []

    return [
        Issue(
            col_path,
            "privacy.unflagged-secret",
            "error",
            f"{field} carries {n} literal(s) holding a recognised secret format, and neither this "
            "block nor one it sits inside declares inferred.sensitivity.",
            "§4.4.3",
        )
        for field, literals in governed_literals(col).items()
        if (n := sum(isinstance(item, str) and holds_secret(item) for item in literals))
    ]


def _check_keyed_member_paths(col: dict, col_path: str, parts: dict) -> list[Issue]:
    """SPEC 2.2.18: only a member beside a listed `[keys]` spells a cell value; a record field is catalog text."""

    spelled: dict[str, int] = {}

    for path in parts:
        if not isinstance(path, str) or not part_paths.is_canonical(path):
            continue

        step = part_paths.parse(path)[-1]
        key_set = (part_paths.parent(path) or "") + part_paths.KEYS

        if step.kind == "member" and key_set in parts and holds_secret(step.name or ""):
            spelled[key_set] = spelled.get(key_set, 0) + 1

    issues: list[Issue] = []

    for key_set, n in spelled.items():
        block = parts[key_set]
        inferred = block.get("inferred") if isinstance(block, dict) else None
        own = inferred.get("sensitivity") if isinstance(inferred, dict) else None

        if isinstance(own, str) or _enclosing_sensitivity(col, parts, key_set) is not None:
            continue

        issues.append(
            Issue(
                f"{col_path}.parts[{key_set}]",
                "privacy.unflagged-secret",
                "error",
                f"{n} member path(s) beside this key set spell a key holding a recognised secret "
                "format, and neither this key set nor a block it sits inside declares "
                "inferred.sensitivity.",
                "§4.4.3",
            ),
        )

    return issues


def _check_unredacted_sensitive(
    col: dict,
    col_path: str,
    enclosing_sensitivity: str | None = None,
) -> list[Issue]:
    """SPEC 4.4.2/2.2.9: a block whose own or nearest enclosing `sensitivity` publishes a cell value
    with no marker warns - only warns, since the recall-biased axis must not move the exit code.
    """

    inferred = col.get("inferred")
    own = inferred.get("sensitivity") if isinstance(inferred, dict) else None
    sensitivity = own if isinstance(own, str) else enclosing_sensitivity

    if sensitivity is None or col.get("redacted") is not None:
        return []

    published = [field for field in ("values", "range", "percentiles", "extent") if field in col]

    if not published:
        return []

    declares = (
        f"column declares inferred.sensitivity={sensitivity!r}"
        if isinstance(own, str)
        else f"sits inside a column or part declaring inferred.sensitivity={sensitivity!r}"
    )

    return [
        Issue(
            col_path,
            "privacy.unredacted-sensitive",
            "warning",
            f"{declares} and publishes {', '.join(published)} with no redacted primitive "
            "covering it.",
            "§4.4",
        ),
    ]


def _check_precision(col: dict, col_path: str) -> list[Issue]:
    """Verify SPEC 2.2.6's rule, both halves: six decimals, floored at six significant figures.

    Only numeric forms are read - a temporal bound is an ISO string, and notation is unreadable
    from a parsed value, so 2.2.6's rendering half is untested.
    """

    issues: list[Issue] = []

    for field in ("null_rate", "cardinality_ratio", "values_coverage"):
        issues.extend(_precision_issue(col.get(field), col_path, field, ratio=True))

    for field in ("mean", "sum"):
        issues.extend(_precision_issue(col.get(field), col_path, field))

    bounds = col.get("range")

    if isinstance(bounds, dict):
        for edge in get_args(BoundEdge):
            issues.extend(_precision_issue(bounds.get(edge), col_path, f"range.{edge}", edge=edge))

    percentiles = col.get("percentiles")

    if isinstance(percentiles, dict):
        for key, value in percentiles.items():
            issues.extend(_precision_issue(value, col_path, f"percentiles.{key}"))

    return issues


def _precision_issue(
    value: object,
    col_path: str,
    field: str,
    *,
    ratio: bool = False,
    edge: BoundEdge | None = None,
) -> list[Issue]:
    if not isinstance(value, float):
        return []

    # A non-finite value has no decimal places to count.
    if not math.isfinite(value):
        return []

    # A ratio floors at six decimals, never at six significant figures (SPEC 2.2.6), so a value
    # below half of one is a producer that skipped its floor rather than a small measurement.
    if ratio:
        emitted = bounded_ratio(value, 1.0)
    elif edge is not None:
        emitted = round_bound(value, edge)
    else:
        emitted = round_statistic(value)

    if emitted == value:
        return []

    return [
        Issue(
            col_path,
            "stats.excess-precision",
            "error",
            f"{field}={value!r} is not what SPEC 2.2.6 emits for it: {emitted!r}.",
            "§2.2.6",
        ),
    ]


def _ratio_disagrees(published: float, expected: float) -> bool:
    """Whether a share differs from its recomputation: a bound is exact, anything else within 1e-06."""

    if published == expected:
        return False

    on_bound = 0.0 in (published, expected) or 1.0 in (published, expected)

    return on_bound or abs(published - expected) > _ABSOLUTE_TOLERANCE


def _degenerate_count_issue(col_path: str, field: str, value: object, bound: int) -> list[Issue]:
    """`zero_count`/`negative_count`/`empty_count` bounded by the non-null scanned rows - one
    code covers all three, the message naming which field and by how much.
    """

    if not isinstance(value, int) or isinstance(value, bool) or value <= bound:
        return []

    return [
        Issue(
            col_path,
            "stats.degenerate-count-exceeds-row-count",
            "error",
            f"{field}={value} exceeds the non-null scanned count {bound}.",
            "§2.2.7",
        ),
    ]


def _check_unrepresentable(col: dict, col_path: str) -> list[Issue]:
    """Verify SPEC 2.2.4's two consistency rules for `unrepresentable` - both are relational over
    the column's other fields, so the JSON Schema cannot state either.
    """

    entries = col.get("unrepresentable")

    if not isinstance(entries, list):
        return []

    if not entries:
        return [
            Issue(
                col_path,
                "stats.unrepresentable-empty",
                "error",
                "unrepresentable is an empty list; omit the key instead.",
                "§2.2.4",
            ),
        ]

    emitted = _emitted_temporal_fields(col)

    return [
        Issue(
            col_path,
            "stats.unrepresentable-names-unemitted-field",
            "error",
            f"unrepresentable names {name!r}, which the column did not emit.",
            "§2.2.4",
        )
        for name in entries
        if isinstance(name, str) and name not in emitted
    ]


def _emitted_temporal_fields(col: dict) -> set[str]:
    """The `min` / `max` / percentile keys this column actually emitted."""

    fields: set[str] = set()
    bounds = col.get("range")

    if isinstance(bounds, dict):
        fields.update(name for name in ("min", "max") if name in bounds)

    percentiles = col.get("percentiles")

    if isinstance(percentiles, dict):
        fields.update(percentiles.keys())

    return fields


def _check_span_days(col: dict, col_path: str) -> list[Issue]:
    """SPEC 2.2.4: `span_days` must equal `day_count(range.min, range.max)`.

    Skipped wherever the bounds cannot be read back: `redacted: mask`/`hash` coarsens
    `span_days` instead (SPEC 2.2.9), `drop` emits neither field, and an unparseable value is
    that rule's business.
    """

    if col.get("redacted") in ("mask", "hash"):
        return []

    rng = col.get("range")

    if not isinstance(rng, dict):
        return []

    span_days = rng.get("span_days")

    if not isinstance(span_days, int):
        return []

    low, high = rng.get("min"), rng.get("max")

    if names_no_instant(low) or names_no_instant(high):
        bound = "min" if names_no_instant(low) else "max"

        return [
            Issue(
                col_path,
                "stats.span-days-mismatch",
                "error",
                f"span_days={span_days} but range.{bound}={rng.get(bound)!r} names no instant, "
                f"so no day count reaches it.",
                "§2.2.4",
            ),
        ]

    expected = day_span(low, high, str(col.get("sql_type") or ""))

    if expected is None:
        return []

    if span_days != expected:
        return [
            Issue(
                col_path,
                "stats.span-days-mismatch",
                "error",
                f"span_days={span_days} but day_count(range.min, range.max)={expected}.",
                "§2.2.4",
            ),
        ]

    return []


def _numeric_tolerance(a: float, b: float, *, beyond: bool) -> float:
    # Sized by the pair being compared: a wide range's far end never licenses its near end.
    if not beyond:
        return _ABSOLUTE_TOLERANCE

    return max(_ABSOLUTE_TOLERANCE, percentile_tolerance(a, b))


def _percentile_value(raw: object, classification: str | None) -> Any:
    """`raw` as a comparable value: an instant for `temporal`, a float otherwise, else None.

    A temporal value `fromisoformat` rejects - every `unrepresentable` one - becomes its `LeadingYear`.
    """

    if classification == "temporal":
        return parse_instant(raw) or leading_year(raw)

    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None

    value = float(raw)

    return None if math.isnan(value) or math.isinf(value) else value


def _percentile_entries(col: dict) -> list[tuple[int, Any, Any]]:
    """(percent, raw value, parsed value) triples from `percentiles`, ordered by percent.

    An entry that cannot be read back is dropped rather than failing the column. The key set
    is configurable (`StatisticsConfig().percentiles`), so whatever subset is present is
    ordered rather than the default five.
    """

    percentiles = col.get("percentiles")

    if not isinstance(percentiles, dict) or not percentiles:
        return []

    classification = col.get("classification")
    entries: list[tuple[int, Any, Any]] = []

    for key, raw in percentiles.items():
        if not isinstance(key, str) or not key.startswith("p"):
            continue

        try:
            percent = int(key[1:])
        except ValueError:
            continue

        parsed = _percentile_value(raw, classification)

        if parsed is not None:
            entries.append((percent, raw, parsed))

    return sorted(entries, key=lambda entry: entry[0])


def _check_percentiles_order(col: dict, col_path: str) -> list[Issue]:
    """SPEC 2.2.4: percentiles ascend with their keys - non-decreasing, not strict.

    A single-valued column publishes the same percentile at every key and is correct.
    """

    entries = _percentile_entries(col)

    return [
        Issue(
            col_path,
            "stats.percentiles-not-ordered",
            "error",
            f"percentiles.p{percent_a:02d}={raw_a!r} exceeds percentiles.p{percent_b:02d}="
            f"{raw_b!r}; percentiles must ascend with their keys.",
            "§2.2.4",
        )
        for (percent_a, raw_a, value_a), (percent_b, raw_b, value_b) in itertools.pairwise(entries)
        if _descends(value_a, value_b)
    ]


def _descends(earlier: Any, later: Any) -> bool:
    if isinstance(earlier, LeadingYear) or isinstance(later, LeadingYear):
        return earlier.year > later.year

    if isinstance(earlier, (int, float)) and isinstance(later, (int, float)):
        beyond = beyond_float64_precision(earlier) and beyond_float64_precision(later)

        return earlier > later + _numeric_tolerance(earlier, later, beyond=beyond)

    return bool(earlier > later)


def _check_percentiles_containment(col: dict, col_path: str) -> list[Issue]:
    """SPEC 2.2.4: every percentile lies within `[range.min, range.max]`; skipped under `redacted`.

    A bound past 2**53 licenses one float64 step of tolerance, against itself alone.
    """

    if col.get("redacted") is not None:
        return []

    rng = col.get("range")

    if not isinstance(rng, dict):
        return []

    classification = col.get("classification")
    lo = _percentile_value(rng.get("min"), classification)
    hi = _percentile_value(rng.get("max"), classification)

    if lo is None or hi is None:
        return []

    numeric = isinstance(lo, (int, float))
    issues: list[Issue] = []

    for percent, raw, value in _percentile_entries(col):
        outside = (
            value < lo - _numeric_tolerance(value, lo, beyond=beyond_float64_precision(lo))
            or value > hi + _numeric_tolerance(value, hi, beyond=beyond_float64_precision(hi))
            if numeric
            else _descends(lo, value) or _descends(value, hi)
        )

        if outside:
            issues.append(
                Issue(
                    col_path,
                    "stats.percentile-outside-range",
                    "error",
                    f"percentiles.p{percent:02d}={raw!r} lies outside range "
                    f"[{rng.get('min')!r}, {rng.get('max')!r}].",
                    "§2.2.4",
                ),
            )

    return issues


def _check_mean_containment(col: dict, col_path: str) -> list[Issue]:
    """SPEC 2.2.4: `mean` lies within `[range.min, range.max]`.

    Impossible over a nonempty column, so only a lost magnitude publishes one. Skipped under
    any `redacted` marker, whose bounds carry no literal to compare.
    """

    if is_redacted(col):
        return []

    rng = col.get("range")
    mean = col.get("mean")

    if not isinstance(rng, dict) or not _is_real_number(mean):
        return []

    lo, hi = rng.get("min"), rng.get("max")

    if not (_is_real_number(lo) and _is_real_number(hi)):
        return []

    # Ungated: an average of exact values can land one step outside them at any magnitude.
    below = lo - _numeric_tolerance(mean, lo, beyond=True)
    above = hi + _numeric_tolerance(mean, hi, beyond=True)

    if below <= mean <= above:
        return []

    return [
        Issue(
            col_path,
            "stats.mean-outside-range",
            "error",
            f"mean={mean!r} lies outside range [{lo!r}, {hi!r}].",
            "§2.2.4",
        ),
    ]


def _check_values_containment(col: dict, col_path: str) -> list[Issue]:
    """SPEC 2.2.4: a listed number outside the range; exact below 2**53, with no 1e-06 slack."""

    if col.get("classification") != "numeric" or is_redacted(col):
        return []

    rng = col.get("range")
    values = col.get("values")

    if not isinstance(rng, dict) or not isinstance(values, list):
        return []

    lo, hi = rng.get("min"), rng.get("max")

    if not (_is_real_number(lo) and _is_real_number(hi)):
        return []

    return [
        Issue(
            col_path,
            "stats.value-outside-range",
            "warning",
            f"values lists {value!r}, outside range [{lo!r}, {hi!r}].",
            "§2.2.4",
        )
        for entry in values
        if isinstance(entry, dict)
        and _is_real_number(value := entry.get("value"))
        and (value < lo - _bound_slack(value, lo) or value > hi + _bound_slack(value, hi))
    ]


def _bound_slack(value: float, bound: float) -> float:
    return percentile_tolerance(value, bound) if beyond_float64_precision(bound) else 0


def _is_real_number(value: Any) -> TypeGuard[float]:
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        or (isinstance(value, float) and math.isfinite(value))
    )


def _check_non_finite_statistic(col: dict, col_path: str) -> list[Issue]:
    """SPEC 2.2.4: every numeric statistic reads the finite values alone, so none is NaN or inf."""

    if col.get("classification") != "numeric":
        return []

    rng = col.get("range")
    percentiles = col.get("percentiles")
    rng = rng if isinstance(rng, dict) else {}
    percentiles = percentiles if isinstance(percentiles, dict) else {}
    fields = {
        "range.min": rng.get("min"),
        "range.max": rng.get("max"),
        **{f"percentiles.{key}": value for key, value in percentiles.items()},
        "mean": col.get("mean"),
        "sum": col.get("sum"),
    }

    return [
        Issue(
            col_path,
            "stats.non-finite-statistic",
            "error",
            f"{field}={value!r} is not a finite number; numeric statistics read finite values only.",
            "§2.2.4",
        )
        for field, value in fields.items()
        if isinstance(value, float) and not math.isfinite(value)
    ]


def _check_length_order(col: dict, col_path: str) -> list[Issue]:
    """SPEC 2.2.4: `length.min` <= `length.avg` <= `length.max` - an average outside its own
    bounds is impossible over any nonempty sample, so only a producer inversion publishes one.
    """

    length = col.get("length")

    if not isinstance(length, dict):
        return []

    lo, avg, hi = length.get("min"), length.get("avg"), length.get("max")

    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (lo, avg, hi)):
        return []

    if lo <= avg <= hi:
        return []

    return [
        Issue(
            col_path,
            "stats.length-order-violated",
            "error",
            f"length.min={lo!r}, length.avg={avg!r}, length.max={hi!r}; expected min <= avg <= max.",
            "§2.2.4",
        ),
    ]


def _check_normalized_cardinality_order(col: dict, col_path: str) -> list[Issue]:
    """SPEC 2.2.4: `normalized_cardinality` <= `cardinality` - unchecked where `cardinality` is
    approximate, an undershooting estimate being legitimately exceeded by the exact count.

    A warning, not an error: the two counts are read by separate statements, so a table taking
    writes between them can carry a folded count above the one it is compared against.
    """

    normalized = col.get("normalized_cardinality")
    cardinality = col.get("cardinality")

    if not isinstance(normalized, int) or isinstance(normalized, bool):
        return []

    if not isinstance(cardinality, int) or isinstance(cardinality, bool):
        return []

    if col.get("cardinality_method") == "approximate":
        return []

    if normalized <= cardinality:
        return []

    return [
        Issue(
            col_path,
            "stats.normalized-cardinality-exceeds-cardinality",
            "warning",
            f"normalized_cardinality={normalized!r} exceeds cardinality={cardinality!r}; "
            "folding case and trimming whitespace cannot increase distinctness, so the two "
            "counts were read in separate statements.",
            "§2.2.4",
        ),
    ]


def _check_looks_like_candidate(col: dict, col_path: str) -> list[Issue]:
    """SPEC 4.1.3: the near-miss is mutually exclusive with a verdict, and stops being a
    near-miss once its own share clears the verdict threshold - it would have been one.
    """

    inferred = _inferred_of(col)
    candidate = inferred.get("looks_like_candidate")
    share = inferred.get("looks_like_candidate_share")

    if candidate is None and share is None:
        return []

    issues: list[Issue] = []

    if inferred.get("looks_like") is not None:
        issues.append(
            Issue(
                col_path,
                "stats.looks-like-candidate-with-verdict",
                "error",
                "inferred.looks_like_candidate is present alongside inferred.looks_like; "
                "the near-miss applies only where no verdict was reached.",
                "§4.1.3",
            ),
        )

    if isinstance(share, (int, float)) and not isinstance(share, bool) and share >= MATCH_THRESHOLD:
        issues.append(
            Issue(
                col_path,
                "stats.looks-like-candidate-at-verdict-threshold",
                "error",
                f"inferred.looks_like_candidate_share={share!r} clears the SPEC 4.1.3 verdict "
                "threshold; a share this high would have been inferred.looks_like instead.",
                "§4.1.3",
            ),
        )

    return issues


def _check_max_age_days_mismatch(col: dict, col_path: str, profiled_at: Any) -> list[Issue]:
    """SPEC 2.2.4: `freshness.max_age_days` must equal `max(0, day_count(range.max, profiled_at))`
    - skipped wherever the bound cannot be read back the same way, redaction included.
    """

    if is_redacted(col):
        return []

    freshness = col.get("freshness")

    if not isinstance(freshness, dict):
        return []

    observed = freshness.get("max_age_days")

    if not isinstance(observed, int):
        return []

    rng = col.get("range")

    if not isinstance(rng, dict):
        return []

    high = rng.get("max")

    if names_no_instant(high) and not later_than_every_instant(high):
        return [
            Issue(
                col_path,
                "stats.max-age-days-mismatch",
                "error",
                f"freshness.max_age_days={observed} but range.max={high!r} names no instant, so "
                f"the newest value has no age.",
                "§2.2.4",
            ),
        ]

    expected = age_days(high, profiled_at, str(col.get("sql_type") or ""))

    if expected is None:
        return []

    if observed != expected:
        return [
            Issue(
                col_path,
                "stats.max-age-days-mismatch",
                "error",
                f"freshness.max_age_days={observed} but "
                f"max(0, day_count(range.max, profiled_at))={expected}.",
                "§2.2.4",
            ),
        ]

    return []


def _check_redacted_day_counts(col: dict, col_path: str) -> list[Issue]:
    """SPEC 2.2.3/2.2.9: a redacted temporal column's derived day counts are coarsened.

    Both counts are arithmetic against a published constant, so full precision reconstructs
    the bound they withhold. Checked under every primitive: `drop` leaves `range` absent but
    still emits `freshness`, so `max_age_days` is reachable when `span_days` is not.
    """

    if col.get("redacted") is None:
        return []

    issues: list[Issue] = []
    freshness = col.get("freshness")

    if isinstance(freshness, dict):
        issues.extend(
            _uncoarsened_issue(freshness.get("max_age_days"), "freshness.max_age_days", col_path),
        )

    rng = col.get("range")

    if isinstance(rng, dict):
        issues.extend(_uncoarsened_issue(rng.get("span_days"), "range.span_days", col_path))

    return issues


def _check_physical_name(col: dict, col_path: str, col_name: str) -> list[Issue]:
    """SPEC 2.2.4: `physical_name` MUST be omitted when it equals the map key."""

    physical_name = col.get("physical_name")

    if not isinstance(physical_name, str) or physical_name != col_name:
        return []

    return [
        Issue(
            col_path,
            "stats.physical-name-matches-key",
            "warning",
            f"physical_name={physical_name!r} equals the map key {col_name!r}; omit the field.",
            "§2.2.4",
        ),
    ]


def _check_sketch(col: dict, col_path: str) -> list[Issue]:
    """SPEC 2.2.14 eligibility, shape and determinism, not overlap: a well-formed sketch may
    still be wrong, but judging that needs a second column to check it against.
    """

    sketch = col.get("sketch")

    if not isinstance(sketch, dict):
        return []

    issues: list[Issue] = []

    if is_redacted(col):
        issues.append(
            Issue(
                col_path,
                "stats.sketch-on-redacted-column",
                "error",
                f"column declares redacted={col['redacted']!r} and carries a sketch; the "
                "digests enumerate the very values the primitive withheld.",
                "§2.2.14",
            ),
        )

    method = sketch.get("method")

    if method != SKETCH_METHOD:
        issues.append(
            Issue(
                col_path,
                "stats.sketch-unknown-method",
                "error",
                f"sketch.method={method!r} is not a recognized SPEC 2.2.14 method.",
                "§2.2.14",
            ),
        )

    hashes = decode_sketch(sketch.get("values")) if isinstance(sketch.get("values"), str) else None

    if hashes is None:
        issues.append(
            Issue(
                col_path,
                "stats.sketch-invalid-encoding",
                "error",
                "sketch.values is not valid base64 of a multiple of 8 bytes "
                "(SPEC 2.2.14's packed big-endian uint64 array).",
                "§2.2.14",
            ),
        )

        return issues

    if len(hashes) > SKETCH_K:
        issues.append(
            Issue(
                col_path,
                "stats.sketch-oversized",
                "error",
                f"sketch carries {len(hashes)} values, more than k={SKETCH_K}.",
                "§2.2.14",
            ),
        )

    if hashes != sorted(hashes):
        issues.append(
            Issue(
                col_path,
                "stats.sketch-not-ascending",
                "error",
                "sketch.values is not ascending; a KMV sketch's k minimums are unordered "
                "or a byte-order mistake in the producer's own hash.",
                "§2.2.14",
            ),
        )

    return issues


def _uncoarsened_issue(value: Any, field: str, col_path: str) -> list[Issue]:
    if not isinstance(value, int) or value % REDACTED_DAY_COUNT_GRANULARITY == 0:
        return []

    return [
        Issue(
            col_path,
            "stats.uncoarsened-redacted-day-count",
            "error",
            f"{field}={value} is not a multiple of {REDACTED_DAY_COUNT_GRANULARITY} on a "
            "column declaring redacted.",
            "§2.2.9",
        ),
    ]


def _distribution_for_categorical(top: int, bot: int, total: int) -> str:
    if top / total >= 0.95:
        return "dominant_value"
    elif top / bot > 2:
        return "imbalanced"
    else:
        return "uniform"


def _distribution_for_frequencies(
    top: int,
    bottom: int,
    listed: int,
    total: int,
    non_null: int,
    *,
    exhaustive: bool,
) -> str:
    """SPEC 2.2.5's priority order recomputed from a top-N summary rather than the ordered counts."""

    if listed <= 0 or non_null <= 0:
        return "uniform"

    if is_incoherent(total, non_null):
        return _imbalance_or_uniform_from_frequencies(top, bottom, listed, exhaustive=exhaustive)

    if top / non_null >= 0.95:
        return "dominant_value"

    if not exhaustive and total / non_null < 0.30:
        return "long_tail"

    return _imbalance_or_uniform_from_frequencies(top, bottom, listed, exhaustive=exhaustive)


def _imbalance_or_uniform_from_frequencies(
    top: int,
    bottom: int,
    listed: int,
    *,
    exhaustive: bool,
) -> str:
    if exhaustive and listed == 1:
        return "dominant_value"

    return "imbalanced" if bottom > 0 and top / bottom > 2 else "uniform"
