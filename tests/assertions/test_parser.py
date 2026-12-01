"""Assertions block parser tests per ASSERTIONS.md 1."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from dbprint.assertions import (
    AssertionSet,
    ParseError,
    TablePredicates,
    parse_block,
)


class TestEmptyForms:
    def test_none_returns_empty(self) -> None:
        result = parse_block(None)
        assert isinstance(result, AssertionSet)
        assert result.is_empty

    def test_non_dict_raises(self) -> None:
        """The one shape nothing else can be extracted from still aborts (ASSERTIONS.md 1.2)."""

        with pytest.raises(ParseError):
            parse_block("not a dict")


class TestTablesParsing:
    def test_simple_row_count_predicate(self) -> None:
        result = parse_block({"tables": {"seedbank.collector": {"row_count": {"min": 1000}}}})
        assert "seedbank.collector" in result.tables
        assert result.tables["seedbank.collector"].row_count == {"min": 1000}

    def test_per_column_predicates(self) -> None:
        result = parse_block(
            {
                "tables": {
                    "seedbank.collector": {
                        "columns": {
                            "email": {"null_rate": 0.0, "cardinality_ratio": {"min": 0.999}},
                            "country_code": {"accepted_values": ["AU", "CA"]},
                        },
                    },
                },
            },
        )
        cols = result.tables["seedbank.collector"].columns
        assert cols["email"] == {"null_rate": 0.0, "cardinality_ratio": {"min": 0.999}}
        assert cols["country_code"] == {"accepted_values": ["AU", "CA"]}

    def test_a_malformed_table_does_not_discard_a_well_formed_sibling(self) -> None:
        """A malformed table's fault does not cost a well-formed sibling its own checks."""

        result = parse_block(
            {
                "tables": {
                    "seedbank.collector": "scalar",
                    "seedbank.accession": {"row_count": {"min": 1}},
                },
            },
        )
        assert "seedbank.accession" in result.tables
        assert "seedbank.collector" not in result.tables
        assert len(result.faults) == 1


class TestQueriesParsing:
    def test_minimal_query(self) -> None:
        result = parse_block(
            {
                "queries": [
                    {"name": "q1", "sql": "SELECT 0", "expect": 0},
                ],
            },
        )
        assert len(result.queries) == 1
        q = result.queries[0]
        assert q.name == "q1"
        assert q.sql == "SELECT 0"
        assert q.expect == "0"
        assert q.severity == "error"  # default
        assert result.faults == ()

    @pytest.mark.parametrize("expect", [False, True])
    def test_a_boolean_expect_becomes_a_fault(self, expect: bool) -> None:
        result = parse_block({"queries": [{"name": "q1", "sql": "x", "expect": expect}]})
        assert result.queries == ()
        assert [f.code for f in result.faults] == ["assertion.malformed-block"]

    def test_a_float_zero_expect_is_accepted(self) -> None:
        result = parse_block({"queries": [{"name": "q1", "sql": "x", "expect": 0.0}]})
        assert result.queries[0].expect == "0"

    def test_a_malformed_query_does_not_discard_a_well_formed_sibling(self) -> None:
        """A bad `expect` alongside valid assertions still evaluates them (ASSERTIONS.md 5.4)."""

        result = parse_block(
            {
                "tables": {"seedbank.collector": {"row_count": {"min": 1}}},
                "queries": [
                    {"name": "bad", "sql": "SELECT 0", "expect": "bogus"},
                    {"name": "good", "sql": "SELECT 0", "expect": 0},
                ],
            },
        )
        assert "seedbank.collector" in result.tables
        assert [q.name for q in result.queries] == ["good"]
        assert [f.code for f in result.faults] == ["assertion.malformed-block"]

    def test_unknown_severity_defaults_to_warning(self) -> None:
        # ASSERTIONS.md 7.
        result = parse_block(
            {"queries": [{"name": "q1", "sql": "x", "expect": 0, "severity": "critical"}]},
        )
        assert result.queries[0].severity == "warning"


_YAML_SCALARS = st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=8)
_YAML_VALUES = st.recursive(
    _YAML_SCALARS,
    lambda inner: (
        st.lists(inner, max_size=3)
        | st.dictionaries(st.text(max_size=8) | st.integers(), inner, max_size=3)
    ),
    max_leaves=15,
)
_ASSERTION_KEYS = st.sampled_from(["tables", "queries"]) | st.text(max_size=8)


class TestParseProperties:
    @given(st.dictionaries(_ASSERTION_KEYS, _YAML_VALUES, max_size=3))
    def test_any_mapping_parses_without_raising(self, raw: dict[object, object]) -> None:
        assert isinstance(parse_block(raw), AssertionSet)

    @given(_YAML_VALUES.filter(lambda value: value is not None and not isinstance(value, dict)))
    def test_a_non_mapping_raises_parse_error_alone(self, raw: object) -> None:
        with pytest.raises(ParseError):
            parse_block(raw)


_QUERY = {"name": "q", "sql": "SELECT 0", "expect": 0}
_MALFORMED = "assertion.malformed-block"
_UNKNOWN_STAT = "assertion.unknown-stat"
_PREDICATE = "assertion.malformed-predicate"
_COLLECTOR = "seedbank.collector"


@pytest.mark.parametrize(
    ("raw", "faults"),
    [
        ({"tables": [1]}, [("tables", _MALFORMED)]),
        (
            {"tables": {"s.a": 1, "s.b": "x", "s.c": {"row_count": 3}}},
            [("tables.s.a", _MALFORMED), ("tables.s.b", _MALFORMED)],
        ),
        ({"tables": {"s.a": {"columns": [1]}}}, [("tables.s.a.columns", _MALFORMED)]),
        (
            {"tables": {"s.a": {"columns": {"x": 1, "y": None, "z": [2], "w": {"null_count": 0}}}}},
            [("tables.s.a.columns.x", _MALFORMED), ("tables.s.a.columns.z", _MALFORMED)],
        ),
        ({"queries": {"q": 1}}, [("queries", _MALFORMED)]),
        ({"queries": ["SELECT 1"]}, [("queries[0]", _MALFORMED)]),
        ({"queries": [{"name": "", "sql": "SELECT 0", "expect": 0}]}, [("queries[0]", _MALFORMED)]),
        ({"queries": [{"name": "q", "sql": " ", "expect": 0}]}, [("queries.q", _MALFORMED)]),
        (
            {"queries": [{"name": "q", "sql": "SELECT 0", "expect": 1}]},
            [("queries.q", _MALFORMED)],
        ),
        (
            {"queries": [_QUERY, _QUERY]},
            [("queries.q", "assertion.duplicate-query-name")],
        ),
        ({"table": {_COLLECTOR: {}}}, [("table", _MALFORMED)]),
        ({"zz": 1}, [("zz", _MALFORMED)]),
        (
            {"tables": {_COLLECTOR: {"row_cont": 1}}},
            [(f"tables.{_COLLECTOR}.row_cont", _MALFORMED)],
        ),
        (
            {"tables": {_COLLECTOR: {"columns": {"email": {"null_cont": 0}}}}},
            [(f"tables.{_COLLECTOR}.columns.email.null_cont", _UNKNOWN_STAT)],
        ),
        (
            {"tables": {_COLLECTOR: {"row_count": {"mx": 0}}}},
            [(f"tables.{_COLLECTOR}.row_count.mx", _PREDICATE)],
        ),
        (
            {"tables": {_COLLECTOR: {"columns": {"email": {"null_rate": {"mx": 0}}}}}},
            [(f"tables.{_COLLECTOR}.columns.email.null_rate.mx", _PREDICATE)],
        ),
        (
            {"tables": {_COLLECTOR: {"row_count": None}}},
            [(f"tables.{_COLLECTOR}.row_count", _PREDICATE)],
        ),
        ({"queries": [{**_QUERY, "sevrity": "warning"}]}, [("queries.q.sevrity", _MALFORMED)]),
        (
            {"queries": [{"sql": "SELECT 0", "expect": 0, "zz": 1}]},
            [("queries[0].zz", _MALFORMED), ("queries[0]", _MALFORMED)],
        ),
    ],
)
def test_a_malformed_entry_is_reported_where_it_sits_never_fatally(
    raw: dict,
    faults: list[tuple[str, str]],
) -> None:
    """ASSERTIONS.md 1.2 and 3.5: each fault names its path and code; the rest still parses."""

    assert [(f.path, f.code) for f in parse_block(raw).faults] == faults


def test_the_root_that_is_not_a_mapping_raises() -> None:
    with pytest.raises(ParseError, match="must be a mapping"):
        parse_block([])


def test_what_a_fault_leaves_out_the_rest_keeps() -> None:
    columns = {"email": {"null_cont": 0, "nullable": True}, "y": None}
    result = parse_block({"tables": {"s.a": {"columns": columns}, "s.b": 1, "s.c": None}})

    assert result.tables == {
        "s.a": TablePredicates(fqn="s.a", columns={"email": {"nullable": True}, "y": {}}),
        "s.c": TablePredicates(fqn="s.c"),
    }

    kept = parse_block(
        {"queries": [{**_QUERY, "sevrity": "warning"}, _QUERY, {**_QUERY, "name": "r"}]},
    )

    assert [(q.name, q.severity) for q in kept.queries] == [("q", "error"), ("r", "error")]


@pytest.mark.parametrize("parent", ["range", "percentiles"])
def test_a_bare_value_bearing_parent_is_left_to_the_evaluator(parent: str) -> None:
    for body in (1, {"min": 0, "mx": 1}):
        result = parse_block({"tables": {_COLLECTOR: {"columns": {"email": {parent: body}}}}})

        assert result.faults == ()
        assert result.tables[_COLLECTOR].columns == {"email": {parent: body}}


@pytest.mark.parametrize(
    ("entry", "field", "expected"),
    [
        ({"expect": "0"}, "expect", "0"),
        ({"expect": "empty"}, "expect", "empty"),
        ({"expect": 0, "severity": "warning"}, "severity", "warning"),
        ({"expect": 0, "severity": "error"}, "severity", "error"),
    ],
)
def test_a_query_field_is_normalized(entry: dict, field: str, expected: str) -> None:
    result = parse_block({"queries": [{"name": "q", "sql": "SELECT 0", **entry}]})

    assert getattr(result.queries[0], field) == expected
