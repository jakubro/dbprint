"""The adapter/engine convergence contract: mismatched type spellings produce non-conformant
prints, and an unnamed type still classifies by what the adapter measured (SPEC 3.1).
"""

from __future__ import annotations

from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from dbprint.spec.classification import (
    base_type,
    classify,
    compute_candidate_key_exception,
    compute_cardinality_ratio,
    compute_fanout_avg,
    has_calendar_component,
    has_day_resolution,
    is_array_type,
    is_boolean_type,
    is_candidate_key,
    is_integer_type,
    is_nullable_type,
    is_recognised_type,
    is_string_like_type,
    is_temporal_type,
    is_time_of_day_type,
    map_types,
    record_members,
)


_THRESHOLD = 50


def test_duckdbs_unsigned_and_hugeint_family_is_numeric() -> None:
    for sql_type in ("hugeint", "ubigint", "uinteger", "usmallint", "utinyint"):
        result = classify(sql_type, 1000, False, _THRESHOLD)
        assert result == "numeric", (sql_type, result)


def test_mysqls_dec_and_fixed_synonyms_are_numeric() -> None:
    """Both are pure DDL synonyms for DECIMAL; MariaDB's information_schema normalizes them
    away before an adapter ever sees the string, but the adapter's own tuple names them.
    """

    for sql_type in ("dec", "fixed"):
        result = classify(sql_type, 1000, False, _THRESHOLD)
        assert result == "numeric", (sql_type, result)


def test_an_unqueried_column_never_classifies_categorical() -> None:
    """`categorical` needs a `cardinality` the marker forbids - unreachable, not just unlikely."""

    result = classify(
        "integer",
        cardinality=None,
        has_declared_fk=False,
        enumeration_threshold=_THRESHOLD,
        catalog_only=True,
    )
    assert result != "categorical"


_COMPOSITE_SPELLINGS = (
    "STRUCT(email VARCHAR, address STRUCT(city VARCHAR))",
    "STRUCT(a DECIMAL(10,2))",
    "STRUCT(tier VARCHAR, box STRUCT(n INTEGER))",
    "MAP(VARCHAR, DECIMAL(10,2))",
    "FLOAT[3]",
    "DECIMAL(10,2)[2]",
    "INTEGER[2][2]",
    "INTEGER[][2]",
    "UNION(n INTEGER, s VARCHAR)",
    "Array(Nullable(String))",
    "Array(Decimal(10, 2))",
    "Map(String, Array(String))",
    "Tuple(String, Nullable(UInt8))",
    "Nested(a Nullable(String))",
    "AggregateFunction(quantiles(0.5, 0.9), UInt64)",
    "array<string>",
    "map<string,int>",
    "struct<a:int>",
    "array<decimal(10,2)>",
    "ARRAY<STRING>",
    "STRUCT<a INT64, b STRUCT<c STRING>>",
    'STRUCT("a(b" INTEGER)',
)

_UNCHANGED = {
    "STRUCT(a INTEGER)": "unsupported",
    "INTEGER[]": "unsupported",
    "MAP(VARCHAR, INTEGER)": "unsupported",
    "DECIMAL(10,2)": "numeric",
    "TIMESTAMP WITH TIME ZONE": "temporal",
    "LowCardinality(Nullable(String))": "text",
    "DateTime64(3, 'UTC')": "temporal",
    "character varying(20)": "text",
    "timestamp(3) with time zone": "temporal",
    "bigint unsigned": "numeric",
}


def test_a_composite_whatever_its_nesting_is_unsupported_when_measured() -> None:
    for spelling in _COMPOSITE_SPELLINGS:
        assert classify(spelling, 3, False, _THRESHOLD) == "unsupported", spelling
        assert classify(spelling, 500, False, _THRESHOLD) == "unsupported", spelling


def test_a_composite_whatever_its_nesting_is_unsupported_from_the_catalog_alone() -> None:
    for spelling in _COMPOSITE_SPELLINGS:
        assert classify(spelling, None, False, _THRESHOLD, catalog_only=True) == "unsupported", (
            spelling
        )


def test_scalar_spellings_classify_as_before() -> None:
    for spelling, expected in _UNCHANGED.items():
        assert classify(spelling, 500, False, _THRESHOLD) == expected, spelling


def test_mysqls_one_digit_tinyint_is_the_only_boolean_width() -> None:
    assert (is_boolean_type("tinyint(1)"), is_boolean_type("tinyint(4)")) == (True, False)


def test_a_spelling_no_shared_table_names_is_not_recognised() -> None:
    assert not is_recognised_type("seedtag")
    assert is_recognised_type("STRUCT(a INTEGER)")


def test_nanosecond_clock_types_take_the_clock_path() -> None:
    assert is_temporal_type("TIME_NS") and not has_calendar_component("TIME_NS")
    assert not has_day_resolution("Time64(3)")


@pytest.mark.parametrize(
    ("sql_type", "expected"),
    [
        ("TIME", True),
        ("time(3)", True),
        ("TIME WITH TIME ZONE", True),
        ("Time64(3)", True),
        ("YEAR", False),
        ("DATE", False),
        ("TIMESTAMP", False),
    ],
)
def test_a_time_of_day_is_the_date_less_type(sql_type: str, expected: bool) -> None:
    assert is_time_of_day_type(sql_type) is expected


class TestCandidateKeyEdges:
    def test_no_rows_scanned_is_a_zero_ratio(self) -> None:
        assert compute_cardinality_ratio(0, 0) == 0.0  # noqa: RUF069 - the expected value is an exact literal

    def test_a_single_distinct_value_can_clear_the_threshold(self) -> None:
        assert is_candidate_key(1, 1.0) is True
        assert is_candidate_key(0, 1.0) is False

    @pytest.mark.parametrize(
        ("cardinality", "method", "rows_scanned", "null_count", "expected"),
        [
            (10, "exact", 10, 0, None),
            (9, "exact", 10, 1, None),
            (9, "exact", 10, 0, "measured_duplicates"),
            (1_999_999, "exact", 2_000_000, 0, "measured_duplicates"),
            (5, "approximate", 5, 0, "estimated"),
            (9, "approximate", 10, 1, "estimated"),
        ],
    )
    def test_the_exception_marker(
        self,
        cardinality: int,
        method: str,
        rows_scanned: int,
        null_count: int,
        expected: str | None,
    ) -> None:
        got = compute_candidate_key_exception(cardinality, method, rows_scanned, null_count)

        assert got == expected

    def test_a_duplicate_hidden_by_rounding_still_earns_the_exception(self) -> None:
        assert compute_cardinality_ratio(2_999_999, 3_000_000) == 0.999999  # noqa: RUF069 - the expected value is an exact literal
        assert (
            compute_candidate_key_exception(2_999_999, "exact", 3_000_000, 0)
            == "measured_duplicates"
        )


class TestTypeFamilies:
    @pytest.mark.parametrize(
        ("sql_type", "day", "calendar"),
        [
            ("timestamp", True, True),
            ("date", False, True),
            ("time", False, False),
            ("text", False, False),
        ],
    )
    def test_day_and_calendar_components(self, sql_type: str, day: bool, calendar: bool) -> None:
        assert (has_day_resolution(sql_type), has_calendar_component(sql_type)) == (day, calendar)

    @pytest.mark.parametrize(
        ("sql_type", "string_like"),
        [
            ("VARCHAR(20)", True),
            ("mystery_type", True),
            ("INTEGER", False),
            ("BOOLEAN", False),
            ("tinyint(1)", False),
            ("JSONB", False),
            ("TIMESTAMP", False),
            ("TEXT[]", False),
            ("BYTEA", False),
        ],
    )
    def test_string_like_is_decided_by_elimination(self, sql_type: str, string_like: bool) -> None:
        assert is_string_like_type(sql_type) is string_like

    @pytest.mark.parametrize(
        ("sql_type", "recognised"),
        [("BOOLEAN", True), ("tinyint(1)", True), ("TEXT[]", True), ("mystery_type", False)],
    )
    def test_recognised_by_some_table(self, sql_type: str, recognised: bool) -> None:
        assert is_recognised_type(sql_type) is recognised
        assert is_boolean_type("BOOLEAN") is True


def test_a_binary_type_is_not_string_like() -> None:
    assert not is_string_like_type("bytea")


@pytest.mark.parametrize(
    ("sql_type", "expected"),
    [
        (
            'STRUCT(a VARCHAR, "b c" STRUCT(d INTEGER, e DECIMAL(9, 2)))',
            ("struct", [("a", "VARCHAR"), ("b c", "STRUCT(d INTEGER, e DECIMAL(9, 2))")]),
        ),
        ("UNION(n INTEGER, s VARCHAR)", ("union", [("n", "INTEGER"), ("s", "VARCHAR")])),
        ("STRUCT<a STRING, b ARRAY<INT64>>", ("struct", [("a", "STRING"), ("b", "ARRAY<INT64>")])),
        (
            "struct<a:string,b:map<string,int>>",
            ("struct", [("a", "string"), ("b", "map<string,int>")]),
        ),
        ("Nullable(Tuple(a String, b UInt8))", ("struct", [("a", "String"), ("b", "UInt8")])),
        ("Tuple(String, Array(UInt8))", ("struct", [("1", "String"), ("2", "Array(UInt8)")])),
        (
            "Variant(String, Array(UInt64))",
            ("union", [("String", "String"), ("Array(UInt64)", "Array(UInt64)")]),
        ),
        ("STRUCT(a INTEGER)[]", None),
        ("VARCHAR", None),
    ],
)
def test_a_declared_record_names_its_members_in_its_own_spelling(
    sql_type: str,
    expected: tuple[str, list[tuple[str, str]]] | None,
) -> None:
    assert record_members(sql_type) == expected


@pytest.mark.parametrize(
    ("sql_type", "expected"),
    [
        ("MAP(VARCHAR, MAP(VARCHAR, INTEGER))", ("VARCHAR", "MAP(VARCHAR, INTEGER)")),
        ("map<string,array<int>>", ("string", "array<int>")),
        ("Map(String, Tuple(a UInt8, b String))", ("String", "Tuple(a UInt8, b String)")),
        ("map(VARCHAR(16777216), NUMBER(38,0))", ("VARCHAR(16777216)", "NUMBER(38,0)")),
        ("MAP(VARCHAR, INTEGER)[]", None),
        ("MAP", None),
        ("hstore", None),
    ],
)
def test_a_declared_map_names_its_key_and_value_types(
    sql_type: str,
    expected: tuple[str, str] | None,
) -> None:
    assert map_types(sql_type) == expected


class TestComputeFanoutAvg:
    """Rows per distinct key among the referencing rows that carry one (SPEC 2.3.10)."""

    @given(st.integers(1, 10**9), st.integers(0, 10**9), st.integers(1, 10**6))
    def test_it_never_falls_below_one_row_per_key(
        self,
        row_count: int,
        null_count: int,
        cardinality: int,
    ) -> None:
        assert compute_fanout_avg(row_count, null_count, cardinality) >= 1.0

    @given(st.integers(1, 10**6), st.integers(0, 10**9), st.integers(0, 10**9))
    def test_it_never_exceeds_the_ratio_that_counts_every_row(
        self,
        cardinality: int,
        keyed: int,
        nulls: int,
    ) -> None:
        row_count = cardinality + keyed + nulls

        assert compute_fanout_avg(row_count, nulls, cardinality) <= round(
            row_count / cardinality,
            6,
        )


class TestIsIntegerType:
    @pytest.mark.parametrize(
        "sql_type",
        [
            "integer",
            "BIGINT",
            "int(11) unsigned",
            "Nullable(Int64)",
            "UInt8",
            "HUGEINT",
            "NUMBER(38,0)",
            "numeric(10)",
            "DECIMAL(12, 0)",
            "Decimal32(0)",
        ],
    )
    def test_a_type_holding_only_whole_numbers(self, sql_type: str) -> None:
        assert is_integer_type(sql_type)

    @pytest.mark.parametrize(
        "sql_type",
        [
            "decimal",
            "numeric",
            "NUMBER",
            "NUMBER(38,2)",
            "Decimal32(2)",
            "double precision",
            "real",
        ],
    )
    def test_a_type_that_can_hold_a_fraction(self, sql_type: str) -> None:
        assert not is_integer_type(sql_type)


_EQUALS = [
    pytest.param(
        lambda: compute_fanout_avg(1000, 990, 2),
        5.0,
        id="TestComputeFanoutAvg.test_null_referencing_rows_are_not_counted",
    ),
    pytest.param(
        lambda: compute_fanout_avg(300, 4, 12),
        24.666667,
        id="TestComputeFanoutAvg.test_it_rounds_to_six_places",
    ),
    pytest.param(
        lambda: compute_fanout_avg(10, 4, 8),
        1.0,
        id="TestComputeFanoutAvg.test_an_estimated_row_count_below_the_keys_floors_at_one",
    ),
    pytest.param(
        lambda: base_type("bigint unsigned"),
        "bigint",
        id="test_base_type_strips_mysql_unsigned",
    ),
    pytest.param(
        lambda: base_type("int(10) unsigned zerofill"),
        "int",
        id="test_base_type_strips_mysql_unsigned_zerofill",
    ),
    pytest.param(
        lambda: base_type("timestamp(3) with time zone"),
        "timestamp with time zone",
        id="test_base_type_strips_precision_wherever_it_falls",
    ),
    pytest.param(
        lambda: base_type("numeric(10,2)"),
        "numeric",
        id="test_base_type_strips_trailing_precision",
    ),
    pytest.param(
        lambda: base_type("double precision"),
        "double precision",
        id="test_base_type_does_not_confuse_precision_for_a_qualifier",
    ),
    pytest.param(
        lambda: base_type("STRUCT(a STRUCT(b INTEGER))"),
        "struct",
        id="test_base_type_strips_every_nesting_level_and_keeps_the_qualifier",
    ),
    pytest.param(
        lambda: base_type("array<struct<a:int>>"),
        "array",
        id="test_base_type_strips_every_nesting_level_and_keeps_the_qualifier",
    ),
    pytest.param(
        lambda: base_type("SimpleAggregateFunction(sum, UInt64)"),
        "uint64",
        id="test_a_simple_aggregate_function_reads_as_the_type_it_stores",
    ),
    pytest.param(
        lambda: base_type("SimpleAggregateFunction(anyLast, LowCardinality(Nullable(String)))"),
        "string",
        id="test_a_simple_aggregate_function_reads_as_the_type_it_stores",
    ),
    pytest.param(
        lambda: base_type("SimpleAggregateFunction(max, DateTime64(3, 'UTC'))"),
        "datetime64",
        id="test_a_simple_aggregate_function_reads_as_the_type_it_stores",
    ),
    pytest.param(
        lambda: base_type("SimpleAggregateFunction(sumMap, Array(UInt8), Array(UInt64))"),
        "array",
        id="test_a_simple_aggregate_function_reads_as_the_type_it_stores",
    ),
    pytest.param(
        lambda: base_type("SimpleAggregateFunction(sum)"),
        "simpleaggregatefunction",
        id="test_a_simple_aggregate_function_reads_as_the_type_it_stores",
    ),
    pytest.param(
        lambda: base_type("AggregateFunction(uniq, UInt64)"),
        "aggregatefunction",
        id="test_a_simple_aggregate_function_reads_as_the_type_it_stores",
    ),
    pytest.param(
        lambda: classify(
            "datetime",
            cardinality=60,
            has_declared_fk=False,
            enumeration_threshold=_THRESHOLD,
        ),
        "temporal",
        id="test_datetime_mid_cardinality_is_temporal",
    ),
    pytest.param(
        lambda: classify(
            "year",
            cardinality=60,
            has_declared_fk=False,
            enumeration_threshold=_THRESHOLD,
        ),
        "temporal",
        id="test_year_mid_cardinality_is_temporal",
    ),
    pytest.param(
        lambda: classify(
            "datetime",
            cardinality=1000,
            has_declared_fk=False,
            enumeration_threshold=_THRESHOLD,
        ),
        "temporal",
        id="test_datetime_full_cardinality_is_temporal",
    ),
    pytest.param(
        lambda: classify(
            "datetime",
            cardinality=5,
            has_declared_fk=False,
            enumeration_threshold=_THRESHOLD,
        ),
        "categorical",
        id="test_datetime_low_cardinality_is_categorical",
    ),
    pytest.param(
        lambda: classify(
            "timestamp without time zone",
            cardinality=60,
            has_declared_fk=False,
            enumeration_threshold=_THRESHOLD,
        ),
        "temporal",
        id="test_postgres_timestamp_unaffected",
    ),
    pytest.param(
        lambda: classify(
            "bigint unsigned",
            cardinality=1000,
            has_declared_fk=False,
            enumeration_threshold=_THRESHOLD,
        ),
        "numeric",
        id="test_mysql_unsigned_integer_is_numeric",
    ),
    pytest.param(
        lambda: classify(
            "int unsigned zerofill",
            cardinality=1000,
            has_declared_fk=False,
            enumeration_threshold=_THRESHOLD,
        ),
        "numeric",
        id="test_mysql_unsigned_zerofill_integer_is_numeric",
    ),
    pytest.param(
        lambda: classify("BIGNUMERIC", 1000, False, _THRESHOLD),
        "numeric",
        id="test_bigquerys_bignumeric_is_numeric",
    ),
    pytest.param(
        lambda: classify("super", 1000, False, _THRESHOLD),
        "json",
        id="test_redshifts_super_is_json",
    ),
    pytest.param(
        lambda: classify(
            "inet",
            cardinality=1000,
            has_declared_fk=False,
            enumeration_threshold=_THRESHOLD,
        ),
        "text",
        id="test_a_measured_column_of_an_unnamed_type_is_text",
    ),
    pytest.param(
        lambda: classify(
            "inet",
            cardinality=None,
            has_declared_fk=False,
            enumeration_threshold=_THRESHOLD,
        ),
        "unsupported",
        id="test_an_unmeasured_column_of_an_unnamed_type_is_unsupported",
    ),
    pytest.param(
        lambda: classify(
            "map(varchar, integer)",
            cardinality=1000,
            has_declared_fk=False,
            enumeration_threshold=_THRESHOLD,
        ),
        "unsupported",
        id="test_a_genuinely_unsupported_type_stays_unsupported_even_if_measured",
    ),
    pytest.param(
        lambda: classify(
            "inet",
            cardinality=None,
            has_declared_fk=False,
            enumeration_threshold=_THRESHOLD,
            catalog_only=True,
        ),
        "text",
        id="test_an_unqueried_column_of_an_unnamed_type_is_text",
    ),
    pytest.param(
        lambda: classify(
            "struct(a integer)",
            cardinality=None,
            has_declared_fk=False,
            enumeration_threshold=_THRESHOLD,
            catalog_only=True,
        ),
        "unsupported",
        id="test_an_unqueried_composite_column_still_reaches_unsupported",
    ),
    pytest.param(
        lambda: classify(
            "bigint",
            cardinality=None,
            has_declared_fk=True,
            enumeration_threshold=_THRESHOLD,
            catalog_only=True,
        ),
        "foreign_key_candidate",
        id="test_an_unqueried_declared_fk_column_is_foreign_key_candidate",
    ),
    pytest.param(
        lambda: classify("BOOLEAN", 2, False, 50, catalog_only=False),
        "boolean",
        id="TestTypeFamilies.test_classify_at_its_boundaries",
    ),
    pytest.param(
        lambda: classify("VARCHAR", 50, False, 50, catalog_only=False),
        "categorical",
        id="TestTypeFamilies.test_classify_at_its_boundaries",
    ),
    pytest.param(
        lambda: classify("VARCHAR", 51, False, 50, catalog_only=False),
        "text",
        id="TestTypeFamilies.test_classify_at_its_boundaries",
    ),
    pytest.param(
        lambda: classify("VARCHAR", None, False, 50, catalog_only=False),
        "text",
        id="TestTypeFamilies.test_classify_at_its_boundaries",
    ),
    pytest.param(
        lambda: classify("mystery_type", None, False, 50, catalog_only=True),
        "text",
        id="TestTypeFamilies.test_classify_at_its_boundaries",
    ),
    pytest.param(
        lambda: classify("mystery_type", None, False, 50, catalog_only=False),
        "unsupported",
        id="TestTypeFamilies.test_classify_at_its_boundaries",
    ),
    pytest.param(
        lambda: classify(
            "bytea",
            cardinality=1000,
            has_declared_fk=False,
            enumeration_threshold=_THRESHOLD,
            catalog_only=False,
        ),
        "binary",
        id="test_a_binary_type_is_measured_and_lands_on_its_own_branch",
    ),
    pytest.param(
        lambda: classify(
            "BINARY(16)",
            cardinality=1000,
            has_declared_fk=True,
            enumeration_threshold=_THRESHOLD,
            catalog_only=False,
        ),
        "foreign_key_candidate",
        id="test_a_binary_type_is_measured_and_lands_on_its_own_branch",
    ),
    pytest.param(
        lambda: classify(
            "longblob",
            cardinality=3,
            has_declared_fk=False,
            enumeration_threshold=_THRESHOLD,
            catalog_only=False,
        ),
        "categorical",
        id="test_a_binary_type_is_measured_and_lands_on_its_own_branch",
    ),
    pytest.param(
        lambda: classify(
            "VARBYTE(64)",
            cardinality=None,
            has_declared_fk=False,
            enumeration_threshold=_THRESHOLD,
            catalog_only=True,
        ),
        "binary",
        id="test_a_binary_type_is_measured_and_lands_on_its_own_branch",
    ),
]


@pytest.mark.parametrize(("call", "expected"), _EQUALS)
def test_classify_reads_each_value_as_expected(call: Any, expected: Any) -> None:
    assert call() == expected


_IS = [
    pytest.param(
        lambda: is_array_type("INTEGER[2][2]"),
        True,
        id="test_an_array_suffix_is_read_at_depth_zero_only",
    ),
    pytest.param(
        lambda: is_array_type("character varying(20)[]"),
        True,
        id="test_an_array_suffix_is_read_at_depth_zero_only",
    ),
    pytest.param(
        lambda: is_array_type("STRUCT(a INTEGER[3])"),
        False,
        id="test_an_array_suffix_is_read_at_depth_zero_only",
    ),
    pytest.param(
        lambda: is_array_type("INTEGER"),
        False,
        id="test_an_array_suffix_is_read_at_depth_zero_only",
    ),
    pytest.param(
        lambda: is_array_type("TEXT[]"),
        True,
        id="TestTypeFamilies.test_an_array_suffix_is_read_at_depth_zero",
    ),
    pytest.param(
        lambda: is_array_type("integer[] "),
        True,
        id="TestTypeFamilies.test_an_array_suffix_is_read_at_depth_zero",
    ),
    pytest.param(
        lambda: is_array_type('ROW("a(b" INT)[]'),
        True,
        id="TestTypeFamilies.test_an_array_suffix_is_read_at_depth_zero",
    ),
    pytest.param(
        lambda: is_array_type("STRUCT<x INT[]>"),
        False,
        id="TestTypeFamilies.test_an_array_suffix_is_read_at_depth_zero",
    ),
    pytest.param(
        lambda: is_nullable_type("Nullable(Int32)"),
        True,
        id="test_is_nullable_type_matches_a_bare_wrapper",
    ),
    pytest.param(
        lambda: is_nullable_type("LowCardinality(Nullable(String))"),
        True,
        id="test_is_nullable_type_matches_nullable_nested_under_another_wrapper",
    ),
    pytest.param(
        lambda: is_nullable_type("LowCardinality(String)"),
        False,
        id="test_is_nullable_type_is_false_for_a_non_nullable_wrapped_type",
    ),
    pytest.param(
        lambda: is_nullable_type("String"),
        False,
        id="test_is_nullable_type_is_false_for_an_unwrapped_type",
    ),
    pytest.param(
        lambda: is_nullable_type("SimpleAggregateFunction(anyLast, Nullable(String))"),
        True,
        id="test_nullability_follows_the_stored_type_not_an_aggregate_state",
    ),
    pytest.param(
        lambda: is_nullable_type(
            "SimpleAggregateFunction(anyLast, LowCardinality(Nullable(String)))",
        ),
        True,
        id="test_nullability_follows_the_stored_type_not_an_aggregate_state",
    ),
    pytest.param(
        lambda: is_nullable_type("SimpleAggregateFunction(anyLast, String)"),
        False,
        id="test_nullability_follows_the_stored_type_not_an_aggregate_state",
    ),
    pytest.param(
        lambda: is_nullable_type("AggregateFunction(anyLast, Nullable(String))"),
        False,
        id="test_nullability_follows_the_stored_type_not_an_aggregate_state",
    ),
]


@pytest.mark.parametrize(("call", "expected"), _IS)
def test_each_value_reads_as_a_flag(call: Any, expected: Any) -> None:
    assert call() is expected
