"""Per-column invariants of statistics.yaml the validator alone enforces, through `check`.

Each rule's negative case is `test_negative_cases.py`'s; what lives here is the numeric and
secret-safety contract that table has no room for.
"""

from __future__ import annotations

import base64
import struct
from typing import Any

import pytest

from dbprint.conformance import statistics as st
from tests._secrets import FORMATS


_P = "p.yaml"
_C = "p.yaml::columns.c"
_BIG = 2.0**60
_JAN_1 = "2026-01-01T00:00:00Z"
_JAN_11 = "2026-01-11T00:00:00Z"
_PAST_MIDNIGHT = "2026-03-04T00:00:00.000000600"
_SHORT_OF_A_DAY = "2026-03-05T00:00:00.000000400"


def _codes(col: dict[str, Any], rows: int = 10, profiled_at: str | None = None) -> list[str]:
    table = {"row_count": rows, "columns": {"c": col}}

    if profiled_at is not None:
        table["profiled_at"] = profiled_at

    return [i.code for i in st.check(table, _P, "s.t")]


class TestRedactedLiterals:
    """A marker promises its primitive was applied to every literal it governs (SPEC 2.2.9)."""

    DIGEST = "0f3a9c51d2e7b846"
    LEAKED = "p0@seedbank.example"

    def _found(self, col: dict[str, Any], *, part: bool = False) -> list[Any]:
        column = {"parts": {".contact": {"occurrences": 10, **col}}} if part else col
        issues = st.check({"row_count": 10, "columns": {"c": column}}, _P, "s.t")

        return [i for i in issues if i.code == "stats.redacted-literal-published"]

    @pytest.mark.parametrize(
        "col",
        [
            {
                "redacted": "mask",
                "values": [{"value": "[redacted]", "count": 4}],
                "range": {"min": "[redacted]", "max": "[redacted]", "span_days": 90},
                "percentiles": {"p50": "[redacted]", "p99": None},
            },
            {
                "redacted": "hash",
                "values": [{"value": DIGEST, "count": 4}, {"value": "4501238876543210"}],
                "range": {"min": DIGEST, "max": None},
            },
            {"redacted": "drop", "values": [{"count": 4}, {"count": 1}]},
            {"redacted": "mask"},
            {"values": [{"value": LEAKED, "count": 4}], "range": {"min": 1, "max": 9}},
            {"redacted": "shred", "values": [{"value": LEAKED, "count": 4}]},
        ],
    )
    def test_a_marker_its_literals_keep_is_clean(self, col: dict[str, Any]) -> None:
        assert self._found(col) == []

    @pytest.mark.parametrize(
        ("col", "field", "count"),
        [
            (
                {"redacted": "mask", "range": {"min": 40000, "max": 62586.5}},
                "range",
                2,
            ),
            (
                {"redacted": "mask", "percentiles": {"p01": 40100, "p50": "[redacted]"}},
                "percentiles",
                1,
            ),
            (
                {"redacted": "mask", "values": [{"value": "Kew"}, {"value": "Wakehurst"}]},
                "values",
                2,
            ),
            (
                {"redacted": "hash", "values": [{"value": LEAKED}, {"value": DIGEST}]},
                "values",
                1,
            ),
            ({"redacted": "hash", "range": {"min": 3, "max": DIGEST}}, "range", 1),
            ({"redacted": "hash", "values": [{"value": "[redacted]"}]}, "values", 1),
            ({"redacted": "hash", "values": [{"value": DIGEST.upper()}]}, "values", 1),
            ({"redacted": "hash", "values": [{"value": DIGEST[:15]}]}, "values", 1),
            ({"redacted": "drop", "values": [{"value": "GB", "count": 3}]}, "values", 1),
        ],
    )
    def test_a_literal_the_primitive_withholds_is_reported_per_field(
        self,
        col: dict[str, Any],
        field: str,
        count: int,
    ) -> None:
        for part in (False, True):
            found = self._found(dict(col), part=part)

            assert [i.path for i in found] == [f"{_C}.parts[.contact]" if part else _C]
            assert found[0].detail.startswith(f"{field} carries {count} literal(s) a redacted=")
            assert found[0].spec_ref == "§2.2.9"

    def test_one_issue_per_field(self) -> None:
        col = {
            "redacted": "mask",
            "values": [{"value": "Kew"}],
            "range": {"min": 40000, "max": 62586.5},
            "percentiles": {"p50": 51000},
        }

        assert [i.detail.split(" ", 1)[0] for i in self._found(col)] == [
            "percentiles",
            "range",
            "values",
        ]

    def test_the_detail_never_carries_the_literal(self) -> None:
        found = self._found({"redacted": "hash", "values": [{"value": self.LEAKED}]})

        assert found
        assert self.LEAKED not in found[0].detail

    def test_a_spelling_of_on_a_marked_column_is_this_code_alone(self) -> None:
        col = {
            "redacted": "mask",
            "values": [{"value": "[redacted]"}, {"value": "[redacted]", "spelling_of": "Kew"}],
        }
        issues = [
            i
            for i in st.check({"row_count": 10, "columns": {"c": col}}, _P, "s.t")
            if "spelling" in i.code or "redacted" in i.code
        ]

        assert [i.code for i in issues] == ["stats.redacted-literal-published"]
        assert "Kew" not in issues[0].detail


class TestValuesContainment:
    def _issues(self, listed: list[Any], lo: Any, hi: Any, **col: Any) -> list[Any]:
        full = {
            "classification": "numeric",
            "values": [{"value": value, "count": 1} for value in listed],
            "range": {"min": lo, "max": hi},
            **col,
        }

        return [
            i
            for i in st.check({"row_count": 9, "columns": {"c": full}}, _P, "s.t")
            if i.code == "stats.value-outside-range"
        ]

    def test_a_value_below_the_minimum_and_one_above_the_maximum_each_warn(self) -> None:
        issues = self._issues([1.12345678, 50, 100.98765412], 1.123457, 100.987654)

        assert [(i.severity, i.spec_ref) for i in issues] == [("warning", "§2.2.4")] * 2
        assert [
            repr(v) in i.detail for v, i in zip((1.12345678, 100.98765412), issues, strict=True)
        ] == [
            True,
        ] * 2

    @pytest.mark.parametrize(
        ("listed", "lo", "hi", "n"),
        [
            ([1.123456, 1.1234565, 1.123457], 1.123456, 1.123457, 0),
            ([1.1234559], 1.123456, 2, 1),
            ([_BIG + 256], 0, _BIG, 0),
            ([_BIG + 1048576], 0, _BIG, 1),
            ([2.0**52 + 2], 0, 2.0**52, 1),
            ([float("nan"), float("inf"), "x", True, None], 0, 1, 0),
        ],
    )
    def test_the_bounds_are_inclusive_and_exact_below_2_53(
        self,
        listed: list[Any],
        lo: Any,
        hi: Any,
        n: int,
    ) -> None:
        assert len(self._issues(listed, lo, hi)) == n

    @pytest.mark.parametrize(
        "col",
        [{"redacted": "mask"}, {"classification": "temporal"}, {"range": {"min": "x", "max": 1}}],
    )
    def test_a_column_that_is_not_compared(self, col: dict[str, Any]) -> None:
        assert self._issues([5], 0, 1, **col) == []

    def test_a_part_is_checked_as_a_column_is(self) -> None:
        part = {"classification": "numeric", "occurrences": 9, "range": {"min": 0, "max": 1}}
        part["values"] = [{"value": 5, "count": 1}]
        col = {"parts": {".a": part}, "parts_found": 1}
        issues = st.check({"row_count": 9, "columns": {"c": col}}, _P, "s.t")

        assert [i.path for i in issues if i.code == "stats.value-outside-range"] == [
            f"{_C}.parts[.a]",
        ]


class TestUnflaggedSecret:
    _KEY = FORMATS["sk_live"]()

    def _flagged(self, col: dict[str, Any]) -> list[Any]:
        table = {"row_count": 10, "columns": {"c": col}}

        return [i for i in st.check(table, _P, "s.t") if i.code == "privacy.unflagged-secret"]

    @pytest.mark.parametrize(
        ("col", "field"),
        [
            ({"values": [{"value": "ok", "count": 2}, {"value": _KEY, "count": 1}]}, "values"),
            ({"range": {"min": "a", "max": _KEY}}, "range"),
            ({"percentiles": {"p50": "a", "p99": _KEY}}, "percentiles"),
        ],
    )
    def test_a_key_in_a_published_literal_is_an_error_that_never_repeats_it(
        self,
        col: dict[str, Any],
        field: str,
    ) -> None:
        issues = self._flagged(col)

        assert [(i.path, i.severity, i.spec_ref) for i in issues] == [(_C, "error", "§4.4.3")]
        assert field in issues[0].detail
        assert self._KEY not in issues[0].detail

    @pytest.mark.parametrize(
        "col",
        [
            {"inferred": {"sensitivity": "credential"}, "values": [{"value": _KEY}]},
            {"values": [{"value": "[redacted]"}, {"value": "0123456789abcdef"}]},
            {"values": [{"value": 7}], "range": {"min": 1, "max": 9}},
            {"redacted": "drop", "values": [{"count": 3}]},
        ],
    )
    def test_a_declared_or_secret_free_block_is_clean(self, col: dict[str, Any]) -> None:
        assert self._flagged(col) == []

    @pytest.mark.parametrize(
        ("key_set", "flagged_column", "reported"),
        [
            ({"occurrences": 4}, False, True),
            ({"occurrences": 4, "inferred": {"sensitivity": "credential"}}, False, False),
            (None, False, False),
            ({"occurrences": 4}, True, False),
        ],
    )
    def test_a_key_spelled_by_a_member_path_is_found_on_its_key_set(
        self,
        key_set: dict[str, Any] | None,
        flagged_column: bool,
        reported: bool,
    ) -> None:
        parts: dict[str, Any] = {f".{self._KEY}": {"occurrences": 1}}

        if key_set is not None:
            parts["[keys]"] = key_set

        col: dict[str, Any] = {"classification": "json", "parts": parts}

        if flagged_column:
            col["inferred"] = {"sensitivity": "credential"}

        issues = self._flagged(col)

        assert [i.path for i in issues] == ([f"{_C}.parts[[keys]]"] if reported else [])
        assert all(self._KEY not in i.detail and self._KEY not in i.path for i in issues)


class TestDistributionAgainstFrequencies:
    """SPEC 2.2.5's priority order, recomputed from the four `frequencies` integers."""

    @pytest.mark.parametrize(
        ("counts", "col", "expected"),
        [
            ((95, 1, 3, 97), {}, "dominant_value"),
            ((10, 1, 3, 20), {}, "long_tail"),
            ((10, 1, 3, 30), {}, "imbalanced"),
            ((10, 5, 3, 30), {}, "uniform"),
            ((11, 5, 3, 30), {}, "imbalanced"),
            ((10, 0, 3, 30), {}, "uniform"),
            ((50, 50, 1, 50), {"cardinality": 1}, "dominant_value"),
            ((10, 1, 3, 20), {"cardinality": 3}, "imbalanced"),
            ((96, 48, 3, 101), {}, "uniform"),
            ((96, 1, 3, 101), {}, "imbalanced"),
            ((5, 1, 0, 5), {}, "uniform"),
            ((5, 1, 3, 5), {"null_count": 100}, "uniform"),
        ],
    )
    def test_only_the_expected_verdict_is_accepted(
        self,
        counts: tuple[int, ...],
        col: dict[str, Any],
        expected: str,
    ) -> None:
        def codes(verdict: str) -> list[str]:
            column = {
                "distribution": verdict,
                "frequencies": dict(zip(("top", "bottom", "listed", "total"), counts, strict=True)),
                "cardinality_method": "exact",
                "null_count": 0,
                "cardinality": 50,
                **col,
            }

            return _codes(column, rows=100)

        assert "stats.distribution-contradicts-frequencies" in codes("wrong")
        assert "stats.distribution-contradicts-frequencies" not in codes(expected)

    @pytest.mark.parametrize(
        "col",
        [
            {"cardinality_method": "approximate"},
            {"null_count": True},
            {"cardinality": "50"},
            {"frequencies": "x"},
        ],
    )
    def test_an_unverifiable_summary_decides_nothing(self, col: dict[str, Any]) -> None:
        column = {
            "distribution": "wrong",
            "frequencies": {"top": 10, "bottom": 1, "listed": 3, "total": 20},
            "cardinality_method": "exact",
            "null_count": 0,
            "cardinality": 50,
            **col,
        }

        assert "stats.distribution-contradicts-frequencies" not in _codes(column, rows=100)


class TestRedactionMarkerAndNonFinite:
    @pytest.mark.parametrize(
        ("col", "flagged"),
        [
            ({"values": ["x", {"value": "a"}, {"count": 1}]}, True),
            ({"values": [{"count": 1}], "redacted": "mask"}, False),
            ({"values": [{"value": "a"}, "x"]}, False),
        ],
    )
    def test_a_value_less_entry_needs_its_primitive(
        self,
        col: dict[str, Any],
        flagged: bool,
    ) -> None:
        assert ("stats.redacted-without-marker" in _codes(col)) is flagged

    def test_each_non_finite_numeric_statistic_is_an_error_and_a_nan_mean_is_not_also_misplaced(
        self,
    ) -> None:
        col = {
            "classification": "numeric",
            "range": {"min": 0, "max": 9},
            "percentiles": {"p50": 1.0, "p99": float("inf")},
            "mean": float("nan"),
            "sum": float("inf"),
        }
        codes = _codes(col, rows=5)

        assert codes.count("stats.non-finite-statistic") == 3
        assert "stats.mean-outside-range" not in codes

    def test_finite_or_non_numeric_statistics_pass(self) -> None:
        numeric = {"classification": "numeric", "range": {"min": 0, "max": 9.5}, "mean": 2}
        categorical = {"classification": "categorical", "range": {"min": 0, "max": float("nan")}}

        assert "stats.non-finite-statistic" not in _codes(numeric)
        assert "stats.non-finite-statistic" not in _codes(categorical)


def _packed(*hashes: int) -> str:
    return base64.b64encode(struct.pack(f">{len(hashes)}Q", *hashes)).decode()


class TestSketchSize:
    @pytest.mark.parametrize(("count", "flagged"), [(1024, False), (1025, True)])
    def test_a_sketch_holds_at_most_k_values(self, count: int, flagged: bool) -> None:
        col = {"sketch": {"method": "kmv_md5_lo64", "values": _packed(*range(count))}}

        assert ("stats.sketch-oversized" in _codes(col)) is flagged


_SHARE_CODES = {
    "timeline": "stats.timeline-coverage-mismatch",
    "null_patterns": "stats.null-patterns-coverage-mismatch",
    "null_rate": "stats.null-rate-mismatch",
    "cardinality_ratio": "stats.cardinality-ratio-mismatch",
    "values_coverage": "stats.values-coverage-mismatch",
}


def _share_codes(share: str, counted: int, rows: int, published: float) -> set[str]:
    columns: dict[str, Any] = {}
    blocks: dict[str, Any] = {}

    if share == "timeline":
        columns["at"] = {"classification": "temporal"}
        blocks["timeline"] = {
            "column": "at",
            "buckets": [{"start": "2026-01-01", "count": counted}],
            "coverage": published,
        }
    elif share == "null_patterns":
        columns["a"] = {"null_count": counted}
        blocks["null_patterns"] = {
            "patterns": [{"columns": ["a"], "count": counted}],
            "coverage": published,
        }
    else:
        columns["c"] = {
            "null_rate": {"null_count": counted, "null_rate": published},
            "cardinality_ratio": {"cardinality": counted, "cardinality_ratio": published},
            "values_coverage": {
                "null_count": 0,
                "values": [{"value": "v0", "count": counted}],
                "values_coverage": published,
            },
        }[share]

    codes = {i.code for i in st.check({"row_count": rows, "columns": columns, **blocks}, _P, "s.t")}

    return codes & set(_SHARE_CODES.values())


class TestNumericContracts:
    @pytest.mark.parametrize(
        "bounds",
        [
            {"min": 7.12345e-07, "max": 0.000001},
            {"min": -0.000001, "max": -7.12345e-07},
            {"min": 1.123456, "max": 100.987655},
            {"min": 1.123457, "max": 100.987654},
        ],
    )
    def test_a_range_bound_is_read_in_its_own_direction(self, bounds: dict[str, float]) -> None:
        assert "stats.excess-precision" not in _codes({"range": bounds})

    @pytest.mark.parametrize(
        ("strength", "flagged"),
        [(0.9523811, True), (0.99999996, True), (0.952381, False), (1.0, False)],
    )
    def test_a_dependency_strength_is_a_share(self, strength: float, flagged: bool) -> None:
        table = {
            "row_count": 10,
            "dependencies": [{"determinant": "a", "dependent": "b", "strength": strength}],
            "columns": {"a": {"cardinality": 5}, "b": {"cardinality": 5}},
        }
        codes = [i.code for i in st.check(table, _P, "s.t")]

        assert ("stats.excess-precision" in codes) is flagged

    @pytest.mark.parametrize("share", list(_SHARE_CODES))
    @pytest.mark.parametrize(
        ("counted", "rows", "published", "flagged"),
        [
            pytest.param(1, 3_000_000, 0.0, True, id="zero_where_the_floor_is_due"),
            pytest.param(1, 3_000_000, 0.000001, False, id="the_floor"),
            pytest.param(2_999_999, 3_000_000, 0.999999, False, id="the_ceiling"),
            pytest.param(0, 3_000_000, 0.000001, True, id="the_floor_over_a_zero_count"),
            pytest.param(1, 1_000_000, 0.000002, False, id="a_tolerance_off_the_bounds"),
        ],
    )
    def test_a_published_share_agrees_with_its_counts_exactly_at_the_bounds(
        self,
        share: str,
        counted: int,
        rows: int,
        published: float,
        flagged: bool,
    ) -> None:
        assert (_SHARE_CODES[share] in _share_codes(share, counted, rows, published)) is flagged

    @pytest.mark.parametrize("share", ["timeline", "null_rate", "cardinality_ratio"])
    def test_one_is_not_accepted_where_the_ceiling_is_due(self, share: str) -> None:
        assert _SHARE_CODES[share] in _share_codes(share, 2_999_999, 3_000_000, 1.0)

    def test_a_duplicate_hidden_by_rounding_still_needs_its_exception(self) -> None:
        col = {
            "cardinality": 2_999_999,
            "cardinality_ratio": 1.0,
            "cardinality_method": "exact",
            "null_count": 0,
            "inferred": {"candidate_key": True},
        }

        assert "stats.candidate-key-exception-mismatch" in _codes(col, rows=3_000_000)

    @pytest.mark.parametrize(
        ("exception", "flagged"),
        [("estimated", False), (None, True)],
    )
    def test_an_approximate_key_at_one_is_estimated(
        self,
        exception: str | None,
        flagged: bool,
    ) -> None:
        col = {
            "cardinality": 10,
            "cardinality_method": "approximate",
            "null_count": 0,
            "cardinality_ratio": 1.0,
            "inferred": {"candidate_key": True, "candidate_key_exception": exception},
        }

        assert ("stats.candidate-key-exception-mismatch" in _codes(col)) is flagged


class TestDayCounts:
    @pytest.mark.parametrize(
        ("col", "flagged"),
        [
            ({"range": {"min": _JAN_1, "max": _JAN_11, "span_days": 9}}, True),
            ({"range": {"min": _JAN_1, "max": _JAN_11, "span_days": 10}}, False),
            ({"range": {"min": _PAST_MIDNIGHT, "max": _SHORT_OF_A_DAY, "span_days": 1}}, True),
            ({"range": {"min": _PAST_MIDNIGHT, "max": _SHORT_OF_A_DAY, "span_days": 0}}, False),
            ({"redacted": "mask", "range": {"min": _JAN_1, "max": _JAN_11, "span_days": 9}}, False),
            ({"range": {"min": _JAN_1, "max": "infinity", "span_days": 0}}, True),
            ({"range": {"min": _JAN_1, "max": "2026-02-30", "span_days": 0}}, True),
            ({"range": {"min": _JAN_1, "max": "infinity"}}, False),
            (
                {
                    "range": {
                        "min": "2019-01-03T00:00:00Z",
                        "max": "9999-12-31T23:59:59.999999Z",
                        "span_days": 2914997,
                    },
                },
                False,
            ),
            (
                {
                    "range": {
                        "min": "2024-01-01T00:00:00.500000Z",
                        "max": "2024-03-01T00:00:00.250000Z",
                        "span_days": 59,
                    },
                },
                False,
            ),
            ({"range": {"min": "2025-01-01", "max": "2032-01-07", "span_days": 2562}}, False),
            ({"range": {"min": "2025-01-01", "max": "2032-01-07", "span_days": 1}}, True),
            (
                {
                    "unrepresentable": ["min", "max"],
                    "range": {"min": "0199-03-15 BC", "max": "0100-03-15 BC", "span_days": 36159},
                },
                False,
            ),
            ({"range": {"min": "0199-03-15 BC", "max": "0100-03-15 BC", "span_days": 0}}, True),
            (
                {
                    "sql_type": "TIME",
                    "range": {"min": "08:00:00", "max": "17:00:00", "span_days": 0},
                },
                False,
            ),
            (
                {
                    "sql_type": "TIME",
                    "range": {"min": "08:00:00", "max": "17:00:00", "span_days": 2},
                },
                True,
            ),
        ],
    )
    def test_a_span_agrees_with_the_day_count_between_its_bounds(
        self,
        col: dict[str, Any],
        flagged: bool,
    ) -> None:
        assert ("stats.span-days-mismatch" in _codes(col)) is flagged

    @pytest.mark.parametrize(
        ("observed", "maximum", "extra", "flagged"),
        [
            (10, _JAN_1, {}, False),
            (9, _JAN_1, {}, True),
            (0, "infinity", {"unrepresentable": ["max"]}, False),
            (5, "infinity", {}, True),
            (0, "2024-05-00", {}, True),
            (0, "08:00:00", {"sql_type": "TIME"}, False),
            (3, "08:00:00", {"sql_type": "TIME"}, True),
        ],
    )
    def test_a_maximum_age_agrees_with_the_day_count_to_the_profile_time(
        self,
        observed: int,
        maximum: str,
        extra: dict[str, Any],
        flagged: bool,
    ) -> None:
        col = {"freshness": {"max_age_days": observed}, "range": {"max": maximum}, **extra}

        assert ("stats.max-age-days-mismatch" in _codes(col, profiled_at=_JAN_11)) is flagged
