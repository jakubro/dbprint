"""Postgres's one reading of a column type into SQL text, for every statement that renders a value:
SPEC 2.2.4's domain rendering and SPEC 2.2.14's canonical sketch bytes.
"""

from __future__ import annotations

from functools import partial
from typing import assert_never

from dbprint.spec.classification import base_type, is_floating_type
from dbprint.spec.sketch import SketchKind
from ..base import TemporalShape, lookup_operand, lookup_temporal_shape
from ..sql_layout import indented


_SHAPES: dict[str, TemporalShape] = {
    "date": "date",
    "time": "time",
    "time without time zone": "time",
    "time with time zone": "time_tz",
    "timetz": "time_tz",
    "timestamp": "timestamp",
    "timestamp without time zone": "timestamp",
    "timestamp with time zone": "timestamp_tz",
    "timestamptz": "timestamp_tz",
}

_SUMMED_AS_BIGINT = ("smallint", "integer", "int", "int2", "int4", "smallserial", "serial")
_CLOCK_PICTURE = "HH24:MI:SS.US"
_INSTANT_PICTURE = 'YYYY-MM-DD"T"HH24:MI:SS.US'


# Types with no operator a statistic needs, measured through a lossless comparable form.
_OPERANDS: dict[str, str] = {
    "money": "CAST({} AS NUMERIC)",
    "json": "CAST({} AS TEXT)",
    "jsonpath": "CAST({} AS TEXT)",
}


render_operand = partial(lookup_operand, _OPERANDS)


def finite_value(expr: str, sql_type: str) -> str:
    """`expr` where finite, NULL for NaN and the infinities; unchanged on a type holding neither."""

    if base_type(sql_type) in ("numeric", "decimal"):
        # A numeric literal 'Infinity' is an error before Postgres 14; the text spelling is not.
        finite = f"{expr}::TEXT NOT IN ('NaN', 'Infinity', '-Infinity')"
    elif is_floating_type(sql_type):
        finite = f"{expr} NOT IN ('NaN', 'Infinity', '-Infinity')"
    else:
        return expr

    return f"CASE WHEN {finite} THEN {expr} END"


def sum_expression(expr: str, sql_type: str) -> str:
    """`SUM` over `expr` as `numeric` wherever Postgres would sum it narrower."""

    if base_type(sql_type) in _SUMMED_AS_BIGINT:
        return f"SUM(CAST({expr} AS BIGINT))"

    return f"SUM({expr})"


def mean_expression(expr: str, sql_type: str) -> str:
    """The mean of `expr`: `AVG` on a floating type, else the exact sum over the count."""

    if is_floating_type(sql_type):
        return f"AVG({expr})"

    total = sum_expression(expr, sql_type)

    return f"CAST({total} AS DOUBLE PRECISION) / NULLIF(COUNT({expr}), 0)"


def render_text(expr: str, sql_type: str) -> str:
    """`expr` as the engine's own text - the string a string-like column's `length` and
    `empty_count` are measured over, and the value it publishes (SPEC 2.2.4).
    """

    del sql_type

    return f"CAST({expr} AS TEXT)"


temporal_shape = partial(lookup_temporal_shape, _SHAPES)


def render_domain(expr: str, sql_type: str) -> str:
    """SQL text rendering `expr` per SPEC 2.2.4.

    `AT TIME ZONE 'UTC'` ignores the session TimeZone; `infinity` and the BC era sit outside the picture.
    """

    shape = temporal_shape(sql_type)

    match shape:
        case "date":
            return _calendar(expr, "DATE", f"TO_CHAR({expr}, 'YYYY-MM-DD')")
        case "timestamp":
            return _calendar(expr, "TIMESTAMP", _stripped(f"TO_CHAR({expr}, '{_INSTANT_PICTURE}')"))
        case "timestamp_tz":
            utc = f"{expr} AT TIME ZONE 'UTC'"
            body = _stripped(f"TO_CHAR({utc}, '{_INSTANT_PICTURE}')")

            return _calendar(expr, "TIMESTAMPTZ", f"{body} || 'Z'")
        case "time":
            return _stripped(f"TO_CHAR({expr}::TIME, '{_CLOCK_PICTURE}')")
        case "time_tz":
            utc = f"({expr} AT TIME ZONE 'UTC')::TIME"

            return f"{_stripped(f"TO_CHAR({utc}, '{_CLOCK_PICTURE}')")} || 'Z'"
        case "year":
            return f"{expr}::TEXT"
        case None:
            raise ValueError(f"not a temporal type: {sql_type!r}")
        case _:
            assert_never(shape)


def render_temporal(expr: str, sql_type: str) -> str:
    """`expr` as SPEC 2.2.4 writes a listed temporal value, exactly as `range` writes it.

    `time with time zone` keeps its stored offset, and `24:00:00` survives where psycopg refuses it.
    """

    if temporal_shape(sql_type) is None:
        return expr

    if temporal_shape(sql_type) == "time_tz":
        return _stored_offset_clock(expr)

    return render_domain(expr, sql_type)


def render_binary(expr: str) -> str:
    """A binary value as SPEC 2.2.4 spells it: lowercase hex, no prefix."""

    return f"ENCODE({expr}, 'hex')"


def render_canonical(expr: str, sql_type: str, kind: SketchKind) -> str:
    """SPEC 2.2.14's canonical byte form for one value of `sql_type`, as a SQL expression -
    `::TEXT` matches every non-temporal kind but binary, which hashes its own bytes.
    """

    if kind == "binary":
        return expr

    if kind == "temporal":
        return render_domain(expr, sql_type)

    return f"{expr}::TEXT"


def _calendar(expr: str, cast_type: str, body: str) -> str:
    era = f"CASE WHEN TO_CHAR({expr}, 'BC') = 'BC' THEN ' BC' ELSE '' END"

    return f"""
        CASE
          WHEN {expr} = 'infinity'::{cast_type} THEN 'infinity'
          WHEN {expr} = '-infinity'::{cast_type} THEN '-infinity'
          ELSE
            {indented(body, 12)}
            || {era}
        END
        """


def _stored_offset_clock(expr: str) -> str:
    offset = f"EXTRACT(TIMEZONE FROM {expr})::INTEGER"
    magnitude = f"ABS({offset})"
    clock = _stripped(f"TO_CHAR({expr}::TIME, '{_CLOCK_PICTURE}')")
    zone = (
        f"CASE WHEN {offset} < 0 THEN '-' ELSE '+' END "
        f"|| {_two_digits(f'{magnitude} / 3600')} || ':' || {_two_digits(f'{magnitude} % 3600 / 60')} "
        f"|| CASE WHEN {magnitude} % 60 = 0 THEN '' ELSE ':' || {_two_digits(f'{magnitude} % 60')} END"
    )

    return f"{clock} || CASE WHEN {offset} = 0 THEN 'Z' ELSE ({zone}) END"


def _two_digits(number: str) -> str:
    return f"LPAD(({number})::TEXT, 2, '0')"


def _stripped(rendered: str) -> str:
    return f"REGEXP_REPLACE({rendered}, '\\.000000$', '')"
