"""The adversarial print: one committed fixture carrying every consumer-visible state that
has produced a rendering defect.

Generated once per pytest session and re-validated by the conformance validator on every
build, so the one hand-patched field cannot itself ship malformed.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from click.testing import CliRunner

from dbprint.adapters import (
    ColumnStats,
    ForeignKeyMeta,
    Frequencies,
    Inferred,
    Length,
    MockAdapter,
    MockTable,
    NullPattern,
    NullPatterns,
    Range,
    ValueCount,
)
from dbprint.adapters.base import PartStats
from dbprint.adapters.mock import MockParts
from dbprint.cli.main import main
from dbprint.config import ConnectionConfig
from dbprint.spec.artifacts import MANIFEST_ANNOTATIONS_FILENAME, MANIFEST_FILENAME
from tests._cli import credential_env, patch_registry
from tests._engine_run import conformance_errors
from tests._prints import columns, mock_table


# UUIDs render at a fixed width, so every uuid-typed column's length summary is a constant.
_UUID_LENGTH = Length(min=36, max=36, avg=36.0, p95=36.0)


CONN_NAME = "primary"

# One source of truth for every value a claim's check compares the rendered output
# against - never re-derived from the artifact the check itself reads.
SCOPED_TABLE = "public.sowing_trial"
SCOPED_ROW_COUNT = 1000
SCOPED_ROWS_SCANNED = 250
REDACTED_COLUMN = "email"
REDACTED_PRIMITIVE = "mask"
FUTURE_DATED_COLUMN = "matures_at"
FUTURE_DATED_RANGE_MAX = "2099-01-01T00:00:00"
SCOPED_KEY_COLUMN = "id"
SCOPED_COMPLETE_LIST_COLUMN = "stage"
SCOPED_PART_COLUMN = "attrs"
SCOPED_PART_PATH = ".stage"
SCOPED_LATEST_COLUMN = "updated_at"
SCOPED_BOOLEAN_COLUMN = "germinated"
SCOPED_ALL_NULL_COLUMN = "retired_note"
# Its P1/P99 sit inside its min/max, so labelling them the range would hide both tails.
PERCENTILE_INSIDE_RANGE_COLUMN = "updated_at"
TRUNCATED_FK_COLUMN = "cultivar_id"
TRUNCATED_FK_COVERAGE = 0.4
FK_TARGET_TABLE = "public.cultivar"
UNEVALUATED_TABLE = "public.active_curators"
EMPTY_COLUMNS_TABLE = "public.empty_scan"
EMPTY_COLUMNS_NOTE_COLUMN = "rank"
EMPTY_COLUMNS_NOTE = "the botanical rank the accession was filed under"
APPROXIMATE_ROW_COUNT = 40_000
INCOMPLETE_GRAIN_TABLE = "public.wide_lookup"
DECLARED_MISSING_TABLE = "public.dropped_statistics"
OUTSIDE_PRINT_TABLE = "public.herbarium"
OUTSIDE_PRINT_SENTINEL = "SENTINEL-OUTSIDE-THE-PRINT"
DECLARED_MISSING_KIND = "statistics"
# DECLARED_MISSING_TABLE declares none - its manifest entry never lists it.
NEVER_DECLARED_KIND = "description"

DELIMITER_TABLE = "public.curation_event"
DOCUMENTED_TABLE = "public.curation_event"
DOCUMENTED_COLUMN = "condition"
UNDOCUMENTED_COLUMN = "remark"
DESCRIPTION = (
    "One row per curation pass over a herbarium sheet; `condition` is the state the sheet was "
    "found in.\n"
)
SPELLING_GROUP_TABLE = "public.curation_event"
SPELLING_GROUP_COLUMN = "rank"
SPELLING_GROUP = ("Junior", "junior")
OUTRANKED_VALUE = "senior"
EMPTY_JOIN_TABLE = "public.batch"
EMPTY_JOIN_COLUMN = "id"
EMPTY_JOIN_TARGET = "public.cultivar"
EMPTY_JOIN_TARGET_COLUMN = "id"
EMPTY_JOIN_COMPARED = 40
DELIMITER_COLUMN = "condition"
DELIMITER_VALUE = "fair|poor"
LINE_BREAK_VALUE = "sound\nbut small"
# Carries the Markdown grammar's own fact, list and label separators, and a quote to double.
GRAMMAR_VALUE = "sub; species, wild: collector's"
SPELLING_COLUMN = "remark"
ORPHAN_SPELLING_TABLE = "public.cultivar"
ORPHAN_SPELLING_COLUMN = "id"
ORPHAN_SPELLING_VALUE = "orphan-spelling"
GRAIN_NO_OUTCOME_TABLE = "public.batch"
EXTREME_TABLE = "public.gauge"
# Declared, inferred-and-rejected and measured edges, listed worst-first on disk.
SEVERAL_EDGES_TABLE = "public.gauge"
SEVERAL_EDGES_COLUMN = "sparse"
VOID_VERDICT_NOTE = "a reused tray number, not a cultivar"
REJECTED_EDGE_TARGET = "public.batch"
# An edge only `relationships.annotations.yaml` carries (SPEC 2.7.2), out of the same table.
HUMAN_EDGE_COLUMN = "status"
HUMAN_EDGE_TARGET = "public.curation_event"
HUMAN_EDGE_TARGET_COLUMN = "condition"
HUMAN_EDGE_NOTE = "the curation state a reading was taken under"
REJECTED_FIELD_TABLE = "public.curation_event"
REJECTED_FIELD_COLUMN = "id"
REJECTED_FIELD_NOTE = "issued per import, so it identifies no event on its own"
# A value note on a listed value past the five a repeating sampled list shows (SPEC 2.7.1).
UNSHOWN_NOTE_TABLE = "public.batch"
UNSHOWN_NOTE_COLUMN = "cohort"
COHORTS = (
    ("north", 900),
    ("south", 800),
    ("east", 700),
    ("west", 600),
    ("upland", 500),
    ("lowland", 400),
    ("coastal", 300),
)
UNSHOWN_NOTE_VALUE = "lowland"
UNSHOWN_NOTE = "sown below the frost line, so its germination dates run early"
ROWLESS_NOTE_TABLE = "public.batch"
ROWLESS_NOTE_COLUMN = "id"
ROWLESS_NOTE_VALUE = "00000000-0000-7000-8000-000000000042"
ROWLESS_NOTE = "the placeholder an import writes before its event exists"
# `manifest.annotations.yaml`'s notes (SPEC 2.7.3), which a reader of any one table must meet.
CONNECTION_NOTE = "condition codes are the curation states the herbarium assigns at intake"
CONNECTION_NOTE_HEADING = "Intake"
CONNECTION_NOTES = f"## {CONNECTION_NOTE_HEADING}\n\n{CONNECTION_NOTE}"
UNREADABLE_PROFILED_TABLE = "public.wide_lookup"
# A column the catalog spells otherwise than its lowercase key (SPEC 2.2.4).
SPELLED_TABLE = "public.wide_lookup"
SPELLED_COLUMN = "b"
SPELLED_NAME = "B"
UNREADABLE_PROFILED_AT = "not-a-date"
EXTREME_ROW_COUNT = 10_000
# Every float statistic of `wide`/`tiny` sits where `str(float)` switches to exponent form.
EXTREME_WIDE_P50 = 18446744073709548000.0
EXTREME_TINY_MEAN = 0.00000005
EXTREME_NULL_RATE = 0.9996
EXPONENT_FORM = re.compile(r"(?<![\w.])\d+(?:\.\d+)?[eE][+-]?\d+(?![\w.])")
PARTIAL_AS_WHOLE = re.compile(r"(?<![\d.])(?:0|100)(?:\.0)?%")
# Each reads as something else when printed raw: nothing, a genuine null, a fold.
SPELLING_VALUES = (
    "",
    "NULL",
    "seed coat intact and no visible damage under magnification after the second germination trial",
)

_CREDENTIAL_ENV = credential_env()

PROJECT_YAML = """\
connections:
  primary:
    adapter: postgres
    auto: true
    output: prints
    profile:
      redact:
      - columns:
        - '*.email'
        with: mask
    rules:
    - profile:
        read:
          tables:
            mode: sample
            fraction: 0.25
      match:
        tables:
        - public.sowing_trial
    - profile:
        read:
          tables:
            mode: filter
            filter: rank = 'never-matches'
      match:
        tables:
        - public.empty_scan
"""


def _scoped_stage_part() -> MockParts:
    """`attrs.stage`: a complete two-value list over every scanned row."""

    return MockParts(
        candidates=(
            PartStats(
                path=SCOPED_PART_PATH,
                occurrences=SCOPED_ROWS_SCANNED,
                stats=ColumnStats(
                    sql_type="VARCHAR",
                    nullable=True,
                    null_count=0,
                    null_rate=0.0,
                    cardinality=2,
                    cardinality_ratio=0.0,
                    cardinality_method="exact",
                    values=(
                        ValueCount(value="sown", count=150),
                        ValueCount(value="harvested", count=100),
                    ),
                    values_coverage=1.0,
                    distribution="imbalanced",
                    length=Length(min=4, max=9, avg=6.0, p95=9.0),
                ),
                samples=("sown", "harvested"),
            ),
        ),
        size=Length(min=1, max=1, avg=1.0, p95=1.0),
    )


def _fixture_tables() -> dict[str, MockTable]:
    sowing_trial = mock_table(
        "public.sowing_trial",
        columns(
            ("id", "uuid"),
            ("cultivar_id", "uuid"),
            ("email", "text"),
            ("matures_at", "timestamp with time zone"),
            ("stage", "text"),
            ("updated_at", "timestamp with time zone"),
            ("attrs", "jsonb"),
            (SCOPED_BOOLEAN_COLUMN, "boolean"),
            (SCOPED_ALL_NULL_COLUMN, "text", True),
        ),
        {
            "id": ColumnStats(
                sql_type="uuid",
                nullable=False,
                null_count=0,
                null_rate=0.0,
                cardinality=SCOPED_ROWS_SCANNED,
                cardinality_ratio=1.0,
                cardinality_method="exact",
                values=tuple(
                    ValueCount(value=f"00000000-0000-7000-8000-{i:012d}", count=1) for i in range(5)
                ),
                values_coverage=0.02,
                distribution="uniform",
                empty_count=0,
                length=_UUID_LENGTH,
                inferred=Inferred(candidate_key=True),
            ),
            "cultivar_id": ColumnStats(
                sql_type="uuid",
                nullable=False,
                null_count=0,
                null_rate=0.0,
                cardinality=60,
                cardinality_ratio=0.24,
                cardinality_method="exact",
                values=tuple(ValueCount(value=f"rank-{i:02d}", count=4) for i in range(30)),
                values_coverage=TRUNCATED_FK_COVERAGE,
                distribution="uniform",
                empty_count=0,
                length=Length(min=7, max=7, avg=7.0, p95=7.0),
            ),
            "email": ColumnStats(
                sql_type="text",
                nullable=False,
                null_count=0,
                null_rate=0.0,
                cardinality=1,
                cardinality_ratio=0.004,
                cardinality_method="exact",
                values=(ValueCount(value="a@example.com", count=SCOPED_ROWS_SCANNED),),
                values_coverage=1.0,
                distribution="dominant_value",
                empty_count=0,
                length=Length(min=14, max=14, avg=14.0, p95=14.0),
            ),
            "matures_at": ColumnStats(
                sql_type="timestamp with time zone",
                nullable=False,
                null_count=0,
                null_rate=0.0,
                cardinality=SCOPED_ROWS_SCANNED,
                cardinality_ratio=1.0,
                cardinality_method="exact",
                # A non-exhaustive top-N slice (SPEC 2.2.3) - `values_coverage` stays absent, so
                # nothing claims the list is complete.
                values=tuple(ValueCount(value=f"202{i}-01-01", count=1) for i in range(4, 9)),
                distribution="uniform",
                frequencies=Frequencies(
                    top=1,
                    bottom=1,
                    listed=SCOPED_ROWS_SCANNED,
                    total=SCOPED_ROWS_SCANNED,
                ),
                range=Range(min="2024-01-01", max=FUTURE_DATED_RANGE_MAX, span_days=27394),
                percentiles={"p50": "2050-01-01"},
                quantized_count=0,
            ),
            "stage": ColumnStats(
                sql_type="text",
                nullable=False,
                null_count=0,
                null_rate=0.0,
                cardinality=2,
                cardinality_ratio=0.008,
                cardinality_method="exact",
                values=(
                    ValueCount(value="sown", count=150),
                    ValueCount(value="harvested", count=100),
                ),
                values_coverage=1.0,
                distribution="imbalanced",
                empty_count=0,
                length=Length(min=4, max=9, avg=6.0, p95=9.0),
            ),
            "updated_at": ColumnStats(
                sql_type="timestamp with time zone",
                nullable=False,
                null_count=0,
                null_rate=0.0,
                cardinality=SCOPED_ROWS_SCANNED,
                cardinality_ratio=1.0,
                cardinality_method="exact",
                values=tuple(ValueCount(value=f"201{i}-03-01", count=1) for i in range(5)),
                distribution="uniform",
                frequencies=Frequencies(top=1, bottom=1, listed=5, total=SCOPED_ROWS_SCANNED),
                range=Range(min="2010-03-01", max="2014-03-01", span_days=1461),
                percentiles={"p01": "2010-04-01", "p50": "2012-03-01", "p99": "2014-02-01"},
                quantized_count=SCOPED_ROWS_SCANNED,
            ),
            "attrs": ColumnStats(
                sql_type="jsonb",
                nullable=False,
                null_count=0,
                null_rate=0.0,
                cardinality=2,
                cardinality_ratio=0.008,
                cardinality_method="exact",
            ),
            SCOPED_BOOLEAN_COLUMN: ColumnStats(
                sql_type="boolean",
                nullable=False,
                null_count=0,
                null_rate=0.0,
                cardinality=1,
                cardinality_ratio=0.004,
                cardinality_method="exact",
                values=(ValueCount(value=False, count=SCOPED_ROWS_SCANNED),),
                values_coverage=1.0,
            ),
            SCOPED_ALL_NULL_COLUMN: ColumnStats(
                sql_type="text",
                nullable=True,
                null_count=SCOPED_ROWS_SCANNED,
                null_rate=1.0,
                cardinality=0,
                cardinality_ratio=0.0,
                cardinality_method="exact",
                values=(),
                values_coverage=1.0,
            ),
        },
        ddl="CREATE TABLE public.sowing_trial (id uuid PRIMARY KEY, cultivar_id uuid, "
        "email text, matures_at timestamp with time zone, stage text, "
        "updated_at timestamp with time zone, attrs jsonb, germinated boolean, "
        "retired_note text);\n",
        parts={SCOPED_PART_COLUMN: _scoped_stage_part()},
        null_patterns=NullPatterns(
            patterns=(NullPattern(columns=(SCOPED_ALL_NULL_COLUMN,), count=SCOPED_ROWS_SCANNED),),
            coverage=1.0,
        ),
        relationships=[
            ForeignKeyMeta(
                column=("cultivar_id",),
                target_table=FK_TARGET_TABLE,
                target_column=("id",),
                on_delete="NO ACTION",
                on_update="NO ACTION",
                constraint_name="sowing_trial_cultivar_fk",
            ),
        ],
        samples={"id": [f"00000000-0000-7000-8000-{i:012d}" for i in range(20)]},
        row_count=SCOPED_ROW_COUNT,
        rows_scanned=SCOPED_ROWS_SCANNED,
    )

    cultivar = mock_table(
        "public.cultivar",
        columns(("id", "uuid")),
        {
            "id": ColumnStats(
                sql_type="uuid",
                nullable=False,
                null_count=0,
                null_rate=0.0,
                cardinality=5,
                cardinality_ratio=1.0,
                cardinality_method="exact",
                values=tuple(
                    ValueCount(value=f"00000000-0000-7000-8000-{i:012d}", count=1) for i in range(5)
                ),
                values_coverage=1.0,
                distribution="uniform",
                empty_count=0,
                length=_UUID_LENGTH,
                inferred=Inferred(candidate_key=True),
            ),
        },
        ddl="CREATE TABLE public.cultivar (id uuid PRIMARY KEY);\n",
        samples={"id": [f"00000000-0000-7000-8000-{i:012d}" for i in range(5)]},
        row_count=5,
    )

    batch = mock_table(
        "public.batch",
        columns(("id", "uuid"), ("cohort", "text")),
        {
            "id": ColumnStats(
                sql_type="uuid",
                nullable=False,
                null_count=0,
                null_rate=0.0,
                cardinality=40000,
                cardinality_ratio=1.0,
                cardinality_method="exact",
                values=tuple(
                    ValueCount(value=f"00000000-0000-7000-8000-{i:012d}", count=1) for i in range(5)
                ),
                values_coverage=0.000125,
                distribution="uniform",
                empty_count=0,
                length=_UUID_LENGTH,
                inferred=Inferred(candidate_key=True),
            ),
            "cohort": ColumnStats(
                sql_type="text",
                nullable=False,
                null_count=0,
                null_rate=0.0,
                cardinality=120,
                cardinality_ratio=0.003,
                cardinality_method="exact",
                values=tuple(ValueCount(value=value, count=count) for value, count in COHORTS),
                values_coverage=0.105,
                distribution="long_tail",
                empty_count=0,
                length=Length(min=4, max=7, avg=5.0, p95=7.0),
            ),
        },
        ddl="CREATE TABLE public.batch (id uuid PRIMARY KEY, cohort text);\n",
        samples={
            "id": [f"00000000-0000-7000-8000-{i:012d}" for i in range(5)],
            "cohort": [value for value, _ in COHORTS],
        },
        row_count=APPROXIMATE_ROW_COUNT,
        row_count_method="approximate",
    )

    active_curators = mock_table(
        "public.active_curators",
        columns(("id", "uuid")),
        {},
        type="view",
        ddl="CREATE VIEW public.active_curators AS SELECT id FROM public.sowing_trial;\n",
    )

    empty_scan = mock_table(
        "public.empty_scan",
        columns(("rank", "text", True)),
        {},
        ddl="CREATE TABLE public.empty_scan (rank text);\n",
        row_count=500,
        rows_scanned=0,
    )

    a, b, c = columns(("a", "text"), ("b", "text"), ("c", "text"))
    wide_lookup = mock_table(
        "public.wide_lookup",
        (a, replace(b, physical_name=SPELLED_NAME), c),
        {
            name: ColumnStats(
                sql_type="text",
                nullable=False,
                null_count=0,
                null_rate=0.0,
                cardinality=1,
                cardinality_ratio=0.01,
                cardinality_method="exact",
                values=(ValueCount(value="x", count=100),),
                values_coverage=1.0,
                distribution="dominant_value",
                empty_count=0,
                length=Length(min=1, max=1, avg=1.0, p95=1.0),
            )
            for name in ("a", "b", "c")
        },
        ddl='CREATE TABLE public.wide_lookup (a text, "B" text, c text);\n',
        row_count=100,
    )

    dropped_statistics = mock_table(
        "public.dropped_statistics",
        columns(("id", "uuid")),
        {
            "id": ColumnStats(
                sql_type="uuid",
                nullable=False,
                null_count=0,
                null_rate=0.0,
                cardinality=3,
                cardinality_ratio=1.0,
                cardinality_method="exact",
                values=tuple(
                    ValueCount(value=f"00000000-0000-7000-8000-{i:012d}", count=1) for i in range(3)
                ),
                values_coverage=1.0,
                distribution="uniform",
                empty_count=0,
                length=_UUID_LENGTH,
                inferred=Inferred(candidate_key=True),
            ),
        },
        ddl="CREATE TABLE public.dropped_statistics (id uuid PRIMARY KEY);\n",
        samples={"id": [f"00000000-0000-7000-8000-{i:012d}" for i in range(3)]},
        row_count=3,
    )

    curation_event = mock_table(
        "public.curation_event",
        columns(("id", "uuid"), ("condition", "text"), ("remark", "text"), ("rank", "text")),
        {
            "id": ColumnStats(
                sql_type="uuid",
                nullable=False,
                null_count=0,
                null_rate=0.0,
                cardinality=100,
                cardinality_ratio=1.0,
                cardinality_method="exact",
                values=tuple(
                    ValueCount(value=f"00000000-0000-7000-8000-{i:012d}", count=1) for i in range(5)
                ),
                values_coverage=0.05,
                distribution="uniform",
                empty_count=0,
                length=_UUID_LENGTH,
                inferred=Inferred(candidate_key=True),
            ),
            "condition": ColumnStats(
                sql_type="text",
                nullable=False,
                null_count=0,
                null_rate=0.0,
                cardinality=3,
                cardinality_ratio=0.03,
                cardinality_method="exact",
                values=(
                    ValueCount(value=DELIMITER_VALUE, count=34),
                    ValueCount(value=LINE_BREAK_VALUE, count=33),
                    ValueCount(value=GRAMMAR_VALUE, count=33),
                ),
                values_coverage=1.0,
                distribution="uniform",
                empty_count=0,
                length=Length(min=9, max=31, avg=18.24, p95=31.0),
            ),
            "remark": ColumnStats(
                sql_type="text",
                nullable=False,
                null_count=0,
                null_rate=0.0,
                cardinality=3,
                cardinality_ratio=0.03,
                cardinality_method="exact",
                values=tuple(
                    ValueCount(value=value, count=count)
                    for value, count in zip(SPELLING_VALUES, (34, 33, 33), strict=True)
                ),
                values_coverage=1.0,
                distribution="uniform",
                empty_count=34,
                length=Length(min=0, max=93, avg=32.01, p95=93.0),
            ),
            "rank": ColumnStats(
                sql_type="text",
                nullable=False,
                null_count=0,
                null_rate=0.0,
                cardinality=3,
                cardinality_ratio=0.03,
                cardinality_method="exact",
                values=(
                    ValueCount(value=OUTRANKED_VALUE, count=45),
                    ValueCount(value=SPELLING_GROUP[0], count=35),
                    ValueCount(value=SPELLING_GROUP[1], count=20),
                ),
                values_coverage=1.0,
                distribution="imbalanced",
                empty_count=0,
                length=Length(min=6, max=6, avg=6.0, p95=6.0),
            ),
        },
        ddl="CREATE TABLE public.curation_event (id uuid PRIMARY KEY, condition text, "
        "remark text, rank text);\n",
        samples={
            "condition": [DELIMITER_VALUE, LINE_BREAK_VALUE, GRAMMAR_VALUE],
            "remark": list(SPELLING_VALUES),
            "rank": [OUTRANKED_VALUE, *SPELLING_GROUP],
        },
        row_count=100,
    )

    gauge = mock_table(
        "public.gauge",
        columns(
            ("wide", "double precision"),
            ("tiny", "double precision"),
            ("sparse", "integer", True),
            ("status", "text"),
        ),
        {
            "wide": ColumnStats(
                sql_type="double precision",
                nullable=False,
                null_count=0,
                null_rate=0.0,
                cardinality=EXTREME_ROW_COUNT,
                cardinality_ratio=1.0,
                cardinality_method="exact",
                range=Range(min=18446744073709541000.0, max=18446744073709552000.0),
                percentiles={"p50": EXTREME_WIDE_P50},
                mean=EXTREME_WIDE_P50,
                sum=184467440737095480000000.0,
                zero_count=0,
                negative_count=0,
                quantized_count=EXTREME_ROW_COUNT,
                values=(ValueCount(value=EXTREME_WIDE_P50, count=1),),
                distribution="uniform",
                frequencies=Frequencies(top=1, bottom=1, listed=1, total=EXTREME_ROW_COUNT),
            ),
            "tiny": ColumnStats(
                sql_type="double precision",
                nullable=False,
                null_count=0,
                null_rate=0.0,
                cardinality=97,
                cardinality_ratio=0.0097,
                cardinality_method="exact",
                range=Range(min=0.000000001, max=0.000000097),
                percentiles={"p50": 0.000000049},
                mean=EXTREME_TINY_MEAN,
                sum=0.00049,
                zero_count=0,
                negative_count=0,
                quantized_count=0,
                values=(ValueCount(value=0.000000049, count=104),),
                distribution="uniform",
                frequencies=Frequencies(top=104, bottom=103, listed=1, total=EXTREME_ROW_COUNT),
            ),
            "sparse": ColumnStats(
                sql_type="integer",
                nullable=True,
                null_count=9996,
                null_rate=EXTREME_NULL_RATE,
                cardinality=4,
                cardinality_ratio=0.0004,
                cardinality_method="exact",
                values=tuple(ValueCount(value=i, count=1) for i in range(1, 5)),
                values_coverage=1.0,
                distribution="uniform",
            ),
            "status": ColumnStats(
                sql_type="text",
                nullable=False,
                null_count=0,
                null_rate=0.0,
                cardinality=30,
                cardinality_ratio=0.003,
                cardinality_method="exact",
                values=(
                    ValueCount(value="ok", count=9994),
                    ValueCount(value="bad", count=2),
                    ValueCount(value="lost", count=2),
                ),
                values_coverage=0.9998,
                distribution="dominant_value",
                empty_count=0,
                length=Length(min=2, max=4, avg=2.0006, p95=2.0),
            ),
        },
        ddl="CREATE TABLE public.gauge (wide double precision, tiny double precision, "
        "sparse integer, status text);\n",
        null_patterns=NullPatterns(
            patterns=(NullPattern(columns=("sparse",), count=9996),),
            coverage=EXTREME_NULL_RATE,
        ),
        row_count=EXTREME_ROW_COUNT,
    )

    return {
        "public.gauge": gauge,
        "public.sowing_trial": sowing_trial,
        "public.cultivar": cultivar,
        "public.batch": batch,
        "public.active_curators": active_curators,
        "public.empty_scan": empty_scan,
        "public.wide_lookup": wide_lookup,
        "public.dropped_statistics": dropped_statistics,
        "public.curation_event": curation_event,
    }


class _MockPostgresAdapter(MockAdapter):
    """MockAdapter with REQUIRED_KEYS to satisfy the CLI's credential-resolution path."""

    REQUIRED_KEYS = ("host", "port", "database", "user", "password")

    def __init__(self, _credentials: dict[str, str], **_options: object) -> None:
        super().__init__(_fixture_tables())


@dataclass(frozen=True)
class AdversarialPrint:
    """The generated print's connection + root, for a consumer surface to render against."""

    conn: ConnectionConfig
    print_root: Path


def _inject_incomplete_grain_search(print_root: Path) -> None:
    """`grain.search.exhausted: false` (SPEC 2.2.12) - a state the mock adapter never produces.

    Hand-patched after generation; the build re-runs the conformance validator, so it cannot
    ship malformed.
    """

    path = print_root / "public" / "wide_lookup" / "statistics.yaml"
    statistics = yaml.safe_load(path.read_text())
    statistics["grain"] = {"keys": [], "search": {"exhausted": False}}
    path.write_text(yaml.safe_dump(statistics))


def _inject_reader_only_states(print_root: Path) -> None:
    """Inject, after the gate, an orphan spelling (SPEC 2.2.4), a grain search with no outcome
    (SPEC 2.2.12) and an unreadable `profiled_at` - shapes the validator refuses.
    """

    path = print_root / "public" / "cultivar" / "statistics.yaml"
    statistics = yaml.safe_load(path.read_text())
    statistics["columns"][ORPHAN_SPELLING_COLUMN]["values"].append(
        {"value": ORPHAN_SPELLING_VALUE, "count": 1, "spelling_of": "Orphan-Spelling"},
    )
    path.write_text(yaml.safe_dump(statistics))
    path = print_root / "public" / "batch" / "statistics.yaml"
    statistics = yaml.safe_load(path.read_text())
    statistics["grain"] = {"keys": [], "search": {}}
    path.write_text(yaml.safe_dump(statistics))
    path = print_root / "public" / "wide_lookup" / "statistics.yaml"
    statistics = yaml.safe_load(path.read_text())
    statistics["profiled_at"] = UNREADABLE_PROFILED_AT
    path.write_text(yaml.safe_dump(statistics))
    path = print_root / MANIFEST_FILENAME
    manifest = yaml.safe_load(path.read_text())
    manifest["tables"][UNREADABLE_PROFILED_TABLE]["profiled_at"] = UNREADABLE_PROFILED_AT
    manifest["tables"][SEVERAL_EDGES_TABLE]["artifacts"]["relationships_annotations"] = (
        "relationships.annotations.yaml"
    )
    path.write_text(yaml.safe_dump(manifest))
    _inject_several_edges(print_root / "public" / "gauge")
    _inject_an_empty_join(print_root)


def _inject_an_empty_join(print_root: Path) -> None:
    observed = {
        "fanout_avg": 0.0,
        "fanout_max": 0,
        "target_coverage": 0.0,
        "containment": 0.0,
        "answerable_count": EMPTY_JOIN_COMPARED,
    }
    sides = (
        (
            EMPTY_JOIN_TABLE,
            "refers_to",
            {"target_table": EMPTY_JOIN_TARGET, "target_column": [EMPTY_JOIN_TARGET_COLUMN]},
        ),
        (
            EMPTY_JOIN_TARGET,
            "referenced_by",
            {"referencer_table": EMPTY_JOIN_TABLE, "referencer_column": [EMPTY_JOIN_COLUMN]},
        ),
    )

    for table, side, other in sides:
        column = EMPTY_JOIN_COLUMN if side == "refers_to" else EMPTY_JOIN_TARGET_COLUMN
        path = print_root / Path(*table.split(".")) / "relationships.yaml"
        relationships = yaml.safe_load(path.read_text())
        relationships[side] = [
            *(relationships.get(side) or []),
            {"column": [column], **other, "detection": "inferred", "observed": observed},
        ]
        path.write_text(yaml.safe_dump(relationships, sort_keys=False))


def _inject_several_edges(table_dir: Path) -> None:
    """Give one column three edges, reject two (the declared one void), add an annotation-only edge.

    Reciprocity forbids these shapes, hence after the gate.
    """

    def edge(target: str, column: str, detection: str) -> dict[str, Any]:
        return {
            "column": [SEVERAL_EDGES_COLUMN],
            "target_table": target,
            "target_column": [column],
            "detection": detection,
        }

    path = table_dir / "relationships.yaml"
    relationships = yaml.safe_load(path.read_text())
    relationships["refers_to"] = [
        edge("public.wide_lookup", "a", "measured"),
        edge(REJECTED_EDGE_TARGET, "id", "inferred"),
        {**edge(FK_TARGET_TABLE, "id", "declared"), "on_delete": "NO ACTION"},
    ]
    path.write_text(yaml.safe_dump(relationships, sort_keys=False))
    rejection = {**edge(REJECTED_EDGE_TARGET, "id", "inferred"), "verdict": "rejected"}
    del rejection["detection"]
    void = {
        **edge(FK_TARGET_TABLE, "id", "declared"),
        "verdict": "rejected",
        "note": VOID_VERDICT_NOTE,
    }
    del void["detection"]
    authored = {
        "column": [HUMAN_EDGE_COLUMN],
        "target_table": HUMAN_EDGE_TARGET,
        "target_column": [HUMAN_EDGE_TARGET_COLUMN],
        "note": HUMAN_EDGE_NOTE,
    }
    (table_dir / "relationships.annotations.yaml").write_text(
        yaml.safe_dump(
            {"format_version": 1, "refers_to": [rejection, void, authored]},
            sort_keys=False,
        ),
    )


def _write_rejected_field(print_root: Path) -> None:
    """Reject a measured candidate key (SPEC 2.7.1) before the run that records the file."""

    table_dir = print_root / Path(*REJECTED_FIELD_TABLE.split("."))
    (table_dir / "statistics.annotations.yaml").write_text(
        yaml.safe_dump(
            {
                "format_version": 1,
                "columns": {
                    REJECTED_FIELD_COLUMN: {
                        "note": REJECTED_FIELD_NOTE,
                        "rejected": ["candidate_key"],
                    },
                },
            },
        ),
    )


def _write_empty_scan_note(print_root: Path) -> None:
    table_dir = print_root / Path(*EMPTY_COLUMNS_TABLE.split("."))
    (table_dir / "statistics.annotations.yaml").write_text(
        yaml.safe_dump(
            {
                "format_version": 1,
                "columns": {EMPTY_COLUMNS_NOTE_COLUMN: {"note": EMPTY_COLUMNS_NOTE}},
            },
        ),
    )


def _write_description(print_root: Path) -> None:
    (print_root / Path(*DOCUMENTED_TABLE.split(".")) / "description.md").write_text(DESCRIPTION)


def _write_unshown_value_note(print_root: Path) -> None:
    table_dir = print_root / Path(*UNSHOWN_NOTE_TABLE.split("."))
    (table_dir / "statistics.annotations.yaml").write_text(
        yaml.safe_dump(
            {
                "format_version": 1,
                "columns": {
                    ROWLESS_NOTE_COLUMN: {
                        "values": [{"value": ROWLESS_NOTE_VALUE, "note": ROWLESS_NOTE}],
                    },
                    UNSHOWN_NOTE_COLUMN: {
                        "values": [{"value": UNSHOWN_NOTE_VALUE, "note": UNSHOWN_NOTE}],
                    },
                },
            },
        ),
    )


def _drop_declared_statistics(print_root: Path) -> None:
    """Delete a declared `statistics.yaml` (SPEC 2.5) - a manifest promise disk no longer keeps.

    `manifest.missing-artifact` forbids this at ERROR, so it is injected after `build()`'s own
    conformance gate, never before.
    """

    path = print_root / "public" / "dropped_statistics" / "statistics.yaml"
    path.unlink()


def _inject_outside_print_entry(print_root: Path) -> None:
    """Declare, after the gate, a table whose `path` climbs to files beside the print (SPEC 2.5)."""

    outside = print_root.parent.parent / "outside_print"
    outside.mkdir()
    (outside / "ddl.sql").write_text(
        f"-- {OUTSIDE_PRINT_SENTINEL}\nCREATE TABLE herbarium (id int);\n",
    )
    (outside / "description.md").write_text(f"# {OUTSIDE_PRINT_SENTINEL}\n")
    path = print_root / "manifest.yaml"
    manifest = yaml.safe_load(path.read_text())
    manifest["tables"][OUTSIDE_PRINT_TABLE] = {
        "type": "table",
        "path": "../../outside_print",
        "artifacts": {"ddl": "ddl.sql", "description": "description.md"},
        "columns": 1,
        "profiled_at": "2026-06-08T00:00:00Z",
    }
    path.write_text(yaml.safe_dump(manifest, sort_keys=False))


def build(project_dir: Path) -> AdversarialPrint:
    """Generate the fixture under `project_dir`; validated by the conformance checker.

    Generates twice against the same, unchanged mock data. The first run has no baseline, so
    every table is `table_added` (EXIT_DRIFT). The second finds every table fresh, so every
    one - including the scoped table - lands in `diff.yaml` as `unevaluated_tables` rather
    than `unchanged_tables` (SPEC 2.6.4/2.6.8): a real flow, not a hand patch.
    """

    (project_dir / ".dbprint.yaml").write_text(PROJECT_YAML)
    runner = CliRunner(env=_CREDENTIAL_ENV)
    old_cwd = Path.cwd()
    os.chdir(project_dir)

    try:
        with patch_registry({"postgres": _MockPostgresAdapter}):
            first = runner.invoke(main, ["generate", "--no-tui"])
            assert first.exit_code == 3, first.output
            _write_rejected_field(project_dir / "prints" / CONN_NAME)
            _write_unshown_value_note(project_dir / "prints" / CONN_NAME)
            _write_empty_scan_note(project_dir / "prints" / CONN_NAME)
            _write_description(project_dir / "prints" / CONN_NAME)

            second = runner.invoke(main, ["generate", "--no-tui"])
            assert second.exit_code == 0, second.output
    finally:
        os.chdir(old_cwd)

    print_root = project_dir / "prints" / CONN_NAME
    _inject_incomplete_grain_search(print_root)
    (print_root / MANIFEST_ANNOTATIONS_FILENAME).write_text(
        yaml.safe_dump({"format_version": 1, "notes": CONNECTION_NOTES}),
    )

    errors = conformance_errors(print_root)
    assert not errors, f"adversarial fixture is not conformant: {errors}"

    _drop_declared_statistics(print_root)
    _inject_reader_only_states(print_root)
    _inject_outside_print_entry(print_root)

    conn = ConnectionConfig(
        name=CONN_NAME,
        adapter="postgres",
        auto=True,
        output=project_dir / "prints",
    )

    return AdversarialPrint(conn=conn, print_root=print_root)


@pytest.fixture(scope="session")
def adversarial_print(tmp_path_factory: pytest.TempPathFactory) -> AdversarialPrint:
    """The shared adversarial print, built once for the whole test session."""

    return build(tmp_path_factory.mktemp("adversarial"))
