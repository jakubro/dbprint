"""SPEC 2.2.4 / 2.2.1's `unmeasured` marker - the absence SPEC 7.2 cannot otherwise explain.

Every other cause SPEC 7.2 lists is a property of the column; a query issued and unanswered is not.
"""

from __future__ import annotations

from typing import Any

from dbprint.conformance.schema_validation import check_statistics
from dbprint.conformance.statistics import check


def _column(**overrides: Any) -> dict[str, Any]:
    """A conformant `temporal` column - the classification with the most REQUIRED fields."""

    col: dict[str, Any] = {
        "sql_type": "TIMESTAMP",
        "nullable": True,
        "classification": "temporal",
        "null_count": 0,
        "null_rate": 0.0,
        "cardinality": 30,
        "cardinality_ratio": 0.5,
        "cardinality_method": "exact",
        "values": [{"value": "2025-12-31T00:00:00Z", "count": 40}],
        "distribution": "uniform",
        "frequencies": {"top": 40, "bottom": 40, "listed": 1, "total": 40},
        "range": {"min": "2025-11-01T00:00:00Z", "max": "2025-12-31T00:00:00Z", "span_days": 60},
        "percentiles": {"p50": "2025-12-01T00:00:00Z"},
        "quantized_count": 60,
        "freshness": {"max_age_days": 1, "classification": "live"},
    }
    col.update(overrides)

    return col


def _file(col: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "format_version": 1,
        "table": "seedbank.accession",
        "type": "table",
        "profiled_at": "2026-01-01T00:00:00Z",
        "row_count": 60,
        "row_count_method": "exact",
        "grain": {"keys": []},
        "columns": {"logged_at": col},
    }
    data.update(overrides)

    return data


def _codes(data: dict[str, Any]) -> list[str]:
    return [i.code for i in check(data, "statistics.yaml", "seedbank.accession")]


def _schema_codes(data: dict[str, Any]) -> list[str]:
    return [i.code for i in check_statistics(data, "statistics.yaml")]


_LOST = [
    "cardinality_method",
    "distribution",
    "frequencies",
    "freshness",
    "percentiles",
    "quantized_count",
    "range",
    "values",
]


_UNSAMPLED: dict[str, Any] = {
    "sql_type": "VARCHAR",
    "nullable": True,
    "classification": "categorical",
    "null_count": 0,
    "null_rate": 0.0,
    "cardinality": 2,
    "cardinality_ratio": 0.033333,
    "cardinality_method": "exact",
    "length": {"min": 4, "max": 4, "avg": 4.0, "p95": 4.0},
    "unmeasured": [
        "distribution",
        "inferred.epoch_unit",
        "inferred.looks_like",
        "values",
        "values_coverage",
    ],
}


class TestADegradedColumnValidates:
    def test_naming_what_a_failed_query_cost_replaces_eight_errors_with_none(self) -> None:
        """Without the marker, eight required-field errors on a print whose producer did nothing."""

        stripped = {k: v for k, v in _column().items() if k not in _LOST}

        assert (
            sorted(_codes(_file(stripped)))
            == ["stats.missing-required-field-for-classification"] * 8
        )

        assert _codes(_file({**stripped, "unmeasured": _LOST})) == []


class TestTheMarkerCannotBeUsedToLie:
    """Every case asserts the whole code list, not membership in it.

    `conformance/statistics.py` keeps a named field out of `forbidden`, so one misuse is one error.
    """

    def test_naming_a_field_the_column_also_emits_is_one_error(self) -> None:
        """A measurement and its own absence are contradictory claims."""

        assert _codes(_file(_column(unmeasured=["distribution"]))) == [
            "stats.unmeasured-names-emitted-field",
        ]

    def test_naming_a_field_the_classification_never_required_is_one_error(self) -> None:
        """`mean` is forbidden outside `numeric`, so its absence is already structural - naming it
        would turn the marker into a place to dump every absent field.
        """

        assert _codes(_file(_column(unmeasured=["mean"]))) == [
            "stats.unmeasured-names-unrequired-field",
        ]

    def test_a_forbidden_field_stays_forbidden_when_named(self) -> None:
        """Naming it must not smuggle it past `forbidden`, nor be charged twice for one absence."""

        assert _codes(_file(_column(mean=1.0, unmeasured=["mean"]))) == [
            "stats.forbidden-field-for-classification",
            "stats.unmeasured-names-emitted-field",
        ]


class TestTheTableLevelTwin:
    def test_naming_a_block_the_file_also_emits_is_an_error(self) -> None:
        data = _file(
            _column(),
            physical_layout={"mechanism": "partition", "keys": [{"expression": "logged_at"}]},
            unmeasured=["physical_layout"],
        )

        assert "stats.unmeasured-names-emitted-block" in _codes(data)

    def test_a_failed_null_census_validates_where_an_unmarked_absence_would_not(self) -> None:
        """SPEC 2.2.10 reads an absent block as "no column carries a null", so a file whose
        census failed needs the marker to say otherwise - and gets the same error without it.
        """

        with_nulls = _file(_column(null_count=3, null_rate=0.05, quantized_count=57))

        assert _codes(with_nulls) == ["stats.null-patterns-absent-with-nulls"]
        assert _codes({**with_nulls, "unmeasured": ["null_patterns"]}) == []


class TestAFailedSampleDraw:
    """A sampled classification may name the two verdicts the sample decides (SPEC 2.2.4)."""

    def test_naming_a_verdict_the_column_also_emits_is_one_error(self) -> None:
        data = _file({**_UNSAMPLED, "inferred": {"looks_like": "uuid"}})

        assert _codes(data) == ["stats.unmeasured-names-emitted-field"]

    def test_a_classification_that_draws_no_sample_may_not_name_one(self) -> None:
        assert _codes(_file(_column(unmeasured=["inferred.looks_like"]))) == [
            "stats.unmeasured-names-unrequired-field",
        ]


class TestBothValidatorsAgree:
    """The JSON Schema and the semantic checks run over the same file in one `dbprint check`, so
    a degraded column either passes both or the producer has no shape it can legally write.
    """

    def test_a_field_absent_without_being_named_is_still_caught(self) -> None:
        """The schema relaxes the whole classification list wherever the marker is present, since
        no keyword can read a name list - so the semantic half is what still catches this.
        """

        stripped = {k: v for k, v in _column().items() if k not in ("range", "distribution")}
        data = _file({**stripped, "unmeasured": ["distribution"]})

        assert _schema_codes(data) == []
        assert _codes(data) == ["stats.missing-required-field-for-classification"]
