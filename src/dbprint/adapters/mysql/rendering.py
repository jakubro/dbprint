"""MySQL's one reading of a column type into SQL text, for every statement that renders a value:
SPEC 2.2.4's domain rendering and SPEC 2.2.14's canonical sketch bytes.
"""

from __future__ import annotations

from functools import partial
from typing import assert_never

from dbprint.spec.classification import base_type, is_floating_type
from dbprint.spec.sketch import SketchKind
from ..base import TemporalShape, lookup_operand, lookup_temporal_shape


# TIMESTAMP is stored UTC and read in the session `time_zone`, pinned to UTC; DATETIME is naive.
_SHAPES: dict[str, TemporalShape] = {
    "date": "date",
    "time": "time",
    "datetime": "timestamp",
    "timestamp": "timestamp_tz",
    "year": "year",
}

_INSTANT_PICTURE = "%Y-%m-%dT%H:%i:%s.%f"


# Types with no operator a statistic needs, measured through a lossless comparable form.
_OPERANDS: dict[str, str] = {}


render_operand = partial(lookup_operand, _OPERANDS)


def finite_value(expr: str, sql_type: str) -> str:
    """`expr` unchanged: MySQL's FLOAT and DOUBLE hold no NaN or infinity."""

    del sql_type

    return expr


def sum_expression(expr: str, sql_type: str) -> str:
    """`SUM` over `expr`; MySQL already sums an exact type as `DECIMAL`."""

    del sql_type

    return f"SUM({expr})"


def mean_expression(expr: str, sql_type: str) -> str:
    """The mean of `expr`: `AVG` on a floating type, else the exact sum over the count."""

    if is_floating_type(sql_type):
        return f"AVG({expr})"

    return f"CAST({sum_expression(expr, sql_type)} AS DOUBLE) / NULLIF(COUNT({expr}), 0)"


def render_text(expr: str, sql_type: str) -> str:
    """`expr` as the engine's own text - the string a string-like column's `length` and
    `empty_count` are measured over, and the value it publishes (SPEC 2.2.4).
    """

    # A BIT's driver value is an integer; read as a string, CAST or bare, it is raw bytes.
    return f"CAST({expr} AS UNSIGNED)" if base_type(sql_type) == "bit" else f"CAST({expr} AS CHAR)"


temporal_shape = partial(lookup_temporal_shape, _SHAPES)


def render_domain(expr: str, sql_type: str) -> str:
    """SQL text rendering `expr` per SPEC 2.2.4, which lets MySQL omit a UTC value's `Z`."""

    shape = temporal_shape(sql_type)

    match shape:
        case "date":
            return f"DATE_FORMAT({expr}, '%Y-%m-%d')"
        case "timestamp" | "timestamp_tz":
            return _stripped(f"DATE_FORMAT({expr}, '{_INSTANT_PICTURE}')")
        case "time" | "time_tz":
            return _stripped(f"TIME_FORMAT({expr}, '%H:%i:%s.%f')")
        case "year":
            return f"CAST({expr} AS CHAR)"
        case None:
            raise ValueError(f"not a temporal type: {sql_type!r}")
        case _:
            assert_never(shape)


def render_temporal(expr: str, sql_type: str) -> str:
    """`expr` as SPEC 2.2.4 writes a listed temporal value, exactly as `range` writes it.

    The connector builds every `TIME` and `YEAR` value, so those are read as they come.
    """

    if temporal_shape(sql_type) in (None, "time", "year"):
        return expr

    return render_domain(expr, sql_type)


def render_binary(expr: str) -> str:
    """A binary value as SPEC 2.2.4 spells it: lowercase hex, no prefix."""

    return f"LOWER(HEX({expr}))"


def render_canonical(expr: str, sql_type: str, kind: SketchKind) -> str:
    """SPEC 2.2.14's canonical byte form for one value of `sql_type`, as a SQL expression.

    A TIMESTAMP gains the `Z` its domain rendering may omit, so cross-adapter hashing agrees.
    """

    if kind == "binary":
        return expr

    if kind == "boolean":
        return f"(CASE WHEN {expr} THEN 'true' ELSE 'false' END)"

    if kind != "temporal":
        return f"CAST({expr} AS CHAR)"

    rendered = render_domain(expr, sql_type)

    if temporal_shape(sql_type) != "timestamp_tz":
        return rendered

    return f"CONCAT({rendered}, 'Z')"


def _stripped(rendered: str) -> str:
    return f"REGEXP_REPLACE({rendered}, '\\\\.000000$', '')"
