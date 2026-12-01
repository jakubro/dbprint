"""KMV key sketch per SPEC 2.2.14.

`low64_md5` and the pack/decode pair are one definition shared by the engine, conformance and
the adapter test suites, so none of the three can silently disagree on a sketch's values.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
from collections.abc import Sequence
from typing import Literal

from .classification import base_type, is_binary_type, is_boolean_type


SketchKind = Literal["integer", "decimal", "text", "boolean", "temporal", "binary"]

METHOD = "kmv_md5_lo64"
K = 1024

_INTEGER_TYPES = (
    "smallint",
    "integer",
    "bigint",
    "int",
    "tinyint",
    "mediumint",
    "int8",
    "int16",
    "int32",
    "int64",
    "int128",
    "int256",
    "uint8",
    "uint16",
    "uint32",
    "uint64",
    "uint128",
    "uint256",
    "hugeint",
    "uhugeint",
    "bignum",
    "ubigint",
    "uinteger",
    "usmallint",
    "utinyint",
)
# The wide decimals (ClickHouse's decimal32..decimal256, BigQuery's bignumeric) are deliberately
# absent: both engines' string cast drops the trailing zero SPEC 2.2.14's canonical form requires.
_DECIMAL_TYPES = ("decimal", "numeric", "number", "dec", "fixed")
_TEXT_TYPES = (
    "varchar",
    "text",
    "char",
    "character varying",
    "character",
    "string",
    "uuid",
    "fixedstring",
    "tinytext",
    "mediumtext",
    "longtext",
)
_BOOLEAN_TYPES = ("boolean", "bool")
_TEMPORAL_TYPES = (
    "date",
    "date32",
    "time",
    "timestamp",
    "timestamp with time zone",
    "timestamp without time zone",
    "time with time zone",
    "time without time zone",
    "timestamp_ntz",
    "timestamp_ltz",
    "timestamp_tz",
    "timestamp_ns",
    "timestamptz_ns",
    "timestamp_ms",
    "timestamp_s",
    "datetime",
    "datetime64",
    "year",
)

_KIND_BY_TYPE: dict[str, SketchKind] = {
    **dict.fromkeys(_INTEGER_TYPES, "integer"),
    **dict.fromkeys(_DECIMAL_TYPES, "decimal"),
    **dict.fromkeys(_TEXT_TYPES, "text"),
    **dict.fromkeys(_BOOLEAN_TYPES, "boolean"),
    **dict.fromkeys(_TEMPORAL_TYPES, "temporal"),
}


def sketch_kind(sql_type: str) -> SketchKind | None:
    """The canonical encoding `sql_type` uses, or None when SPEC 2.2.14 defines none.

    Shares `classification.base_type`'s dialect normalization, so MySQL's `bigint unsigned`
    and Postgres's plain `bigint` resolve to the same kind. Floating-point types and every
    type outside the six SPEC 2.2.14 rows return None and are never sketched.
    """

    if is_boolean_type(sql_type):
        return "boolean"

    if is_binary_type(sql_type):
        return "binary"

    return _KIND_BY_TYPE.get(base_type(sql_type))


def canonical_form(value: object, kind: SketchKind) -> str | bytes:
    """SPEC 2.2.14's canonical byte string for one Python value under `kind`.

    The Python-side mirror of each adapter's SQL canonical-cast expression, used only where no
    database is in reach; a real adapter hashes in-database (SPEC 2.2.14). A `temporal` `value`
    MUST carry a `tzinfo` iff the column's type is timezone-aware, which `kind` cannot say.
    """

    if kind == "boolean":
        return "true" if value else "false"

    if kind == "temporal":
        return _canonical_temporal(value)

    if kind == "binary":
        return _canonical_binary(value)

    return str(value)


def _canonical_binary(value: object) -> bytes:
    """The value's own bytes; a `str` is the hex spelling a print publishes (SPEC 2.2.4)."""

    if isinstance(value, str):
        return bytes.fromhex(value)

    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value)

    raise TypeError(f"not a binary value: {value!r}")


def _canonical_temporal(value: object) -> str:
    if isinstance(value, dt.time) and value.tzinfo is not None:
        value = dt.datetime.combine(dt.date(2000, 1, 1), value).astimezone(dt.UTC).timetz()

    isoformat = getattr(value, "isoformat", None)
    iso = isoformat() if callable(isoformat) else str(value)

    if getattr(value, "tzinfo", None) is not None:
        return iso.replace("+00:00", "Z")

    return iso


def low64_md5(canonical: str | bytes) -> int:
    """The low 64 bits of `canonical`'s MD5 digest, read big-endian, unsigned.

    Unkeyed and deterministic - no salt, no seed. Every adapter's in-database hash expression
    MUST reproduce this exact value for the same canonical bytes (SPEC 2.2.14's test vectors).
    """

    raw = canonical if isinstance(canonical, bytes) else canonical.encode("utf-8")
    digest = hashlib.md5(raw).digest()

    return int.from_bytes(digest[8:], "big")


def pack_sketch(hashes: list[int]) -> str:
    """Ascending 64-bit big-endian unsigned integers, packed and base64-encoded (SPEC 2.2.14)."""

    ordered = sorted(hashes)
    raw = b"".join(h.to_bytes(8, "big", signed=False) for h in ordered)

    return base64.b64encode(raw).decode("ascii")


def decode_sketch(encoded: str) -> list[int] | None:
    """The reverse of `pack_sketch`, or None when `encoded` is not base64 of the right shape."""

    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError):
        return None

    if len(raw) % 8 != 0:
        return None

    return [int.from_bytes(raw[i : i + 8], "big") for i in range(0, len(raw), 8)]


def contains_value(encoded: str, value: object, kind: SketchKind) -> bool | None:
    """SPEC 2.2.14: whether `value` is a member of the sketched column's distinct set.

    Exact only below the sketch's retained size (`K`); at or above it membership is not
    answerable and this returns None. Raises ValueError on a malformed payload.
    """

    hashes = decode_sketch(encoded)

    if hashes is None:
        raise ValueError(f"not a valid sketch payload: {encoded!r}")

    if len(hashes) >= K:
        return None

    return low64_md5(canonical_form(value, kind)) in set(hashes)


_HASH_SPACE = 2**64  # sketch values are unsigned 64-bit hashes


def retained_threshold(sketch: Sequence[int]) -> int:
    """The bound below which `sketch` holds every hash of its column (SPEC 2.2.14/2.3.10).

    A sketch retaining fewer than `k` values is exact, so its horizon is the whole hash space
    rather than its own maximum.
    """

    return max(sketch) if len(sketch) >= K else _HASH_SPACE


def _theta(child_sketch: Sequence[int], parent_sketch: Sequence[int]) -> int:
    return min(retained_threshold(child_sketch), retained_threshold(parent_sketch))


def answerable_subset_containment(
    child_sketch: Sequence[int],
    parent_sketch: Sequence[int],
) -> tuple[float, int] | None:
    """SPEC 2.3.10: the child's match rate over its compared hashes, at any child size.

    The compared hashes are the child's own retained hashes below `_theta`. The rate is exact only
    where both sketches are exhaustive, else it carries SPEC 2.2.14's margin over the count. Returns
    `(match rate, compared count)`, or None when nothing is compared - no evidence, not no overlap.
    """

    theta = _theta(child_sketch, parent_sketch)
    parent_set = set(parent_sketch)
    compared = [h for h in child_sketch if h < theta]

    if not compared:
        return None

    matched = sum(1 for h in compared if h in parent_set)

    return matched / len(compared), len(compared)
