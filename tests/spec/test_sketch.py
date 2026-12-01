"""`spec/sketch.py` - the KMV sketch hash, packing and type-mapping (SPEC 2.2.14).

`TestVectors` locks SPEC.md's vectors; every adapter's in-database hash is checked on them.
"""

from __future__ import annotations

import datetime as dt
import time
from typing import Any
from unittest.mock import patch

import pytest

from dbprint.spec import sketch as sketch_module
from dbprint.spec.sketch import (
    answerable_subset_containment,
    canonical_form,
    contains_value,
    decode_sketch,
    low64_md5,
    pack_sketch,
    sketch_kind,
)


class TestVectors:
    """SPEC 2.2.14's published test vectors - MD5, low 64 bits, unsigned big-endian."""

    @pytest.mark.parametrize(
        ("canonical", "expected"),
        [
            pytest.param("42", 15584161582054922406, id="integer"),
            pytest.param("-7", 5585573698858288085, id="negative_integer"),
            pytest.param("4.00", 10071140874863616590, id="exact_decimal"),
            pytest.param("hello", 13362634815750784402, id="text"),
            pytest.param("true", 317521853213362953, id="boolean"),
            pytest.param("2026-03-09T14:27:36Z", 9552359349123505343, id="temporal"),
            pytest.param(
                "2026-03-04T06:00:00.000000100Z",
                2655136246489926217,
                id="temporal_below_a_microsecond",
            ),
            pytest.param("00:00:37", 10604805012337869669, id="time_of_day"),
            pytest.param(b"\x0a\xff", 8458408032758825719, id="binary"),
        ],
    )
    def test_low64_md5_matches_the_published_vector(
        self,
        canonical: str | bytes,
        expected: int,
    ) -> None:
        assert low64_md5(canonical) == expected


# Numeric but excluded from every kind by name (SPEC 2.2.14): floating-point and `money` have no
# canonical encoding, and the wide decimals wait on a scale-preserving string cast.
_FLOAT_AND_MONEY_TYPES = frozenset(
    {"real", "double precision", "double", "float", "money", "float32", "float64"},
)
_WIDE_DECIMAL_TYPES = frozenset(
    {"decimal32", "decimal64", "decimal128", "decimal256", "bignumeric"},
)


class TestAnswerableSubsetContainment:
    """SPEC 2.3.10: containment as matched over compared hashes, at any child size."""

    def test_full_containment_within_the_answerable_subset(self) -> None:
        with patch.object(sketch_module, "K", 3):
            # parent is truncated (3 = k), theta = max(parent) = 30; both child hashes
            # sit below it, and both are members of the parent.
            assert answerable_subset_containment([10, 20], [10, 20, 30]) == (1.0, 2)

    def test_disjoint_within_the_answerable_subset_reads_zero(self) -> None:
        with patch.object(sketch_module, "K", 3):
            assert answerable_subset_containment([5, 15], [100, 200, 300]) == (0.0, 2)

    def test_partial_overlap_reads_the_true_share(self) -> None:
        with patch.object(sketch_module, "K", 3):
            # A child holding exactly k hashes is truncated: its own maximum is not compared.
            assert answerable_subset_containment([5, 15, 25], [5, 20, 25, 30]) == (0.5, 2)

    def test_a_truncated_child_is_measured_the_same_way(self) -> None:
        with patch.object(sketch_module, "K", 3):
            assert answerable_subset_containment([10, 20, 30], [10, 20]) == (1.0, 2)
            assert answerable_subset_containment([20, 30, 40], [5, 10, 15]) is None

    def test_no_answerable_hash_returns_none(self) -> None:
        """Every child hash sits above the parent's threshold - zero evidence, not zero overlap."""

        with patch.object(sketch_module, "K", 3):
            assert answerable_subset_containment([20, 30], [5, 10, 15]) is None


class TestContainsValue:
    """SPEC 2.2.14's membership predicate - exact below k, refuses rather than guesses at it."""

    def test_truncated_sketch_refuses_rather_than_guesses(self) -> None:
        with patch.object(sketch_module, "K", 2):
            encoded = pack_sketch([1, 2])

            assert contains_value(encoded, 42, "integer") is None

    def test_a_decoded_length_of_exactly_k_reads_as_truncated(self) -> None:
        """The same boundary `_theta` already resolves conservatively (SPEC 2.2.14)."""

        with patch.object(sketch_module, "K", 1):
            encoded = pack_sketch([15584161582054922406])

            assert contains_value(encoded, 42, "integer") is None

    def test_a_malformed_payload_raises_rather_than_reading_as_unanswerable(self) -> None:
        with pytest.raises(ValueError):
            contains_value("not valid base64!!!", 42, "integer")


class TestDatelessTemporalForms:
    """SPEC 2.2.14's time-of-day and year bytes - no fabricated date, UTC with `Z` when aware."""

    def test_a_one_digit_tinyint_sketches_as_the_boolean_it_classifies_as(self) -> None:
        assert (sketch_kind("tinyint(1)"), sketch_kind("tinyint")) == ("boolean", "integer")


def test_an_aware_time_is_moved_to_utc_whatever_the_host_zone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    time.tzset()
    value = dt.time(14, 0, tzinfo=dt.timezone(dt.timedelta(hours=2)))

    try:
        assert canonical_form(value, "temporal") == "12:00:00Z"
    finally:
        monkeypatch.undo()
        time.tzset()


def test_a_malformed_payload_is_named_in_the_error() -> None:
    with pytest.raises(ValueError, match=r"^not a valid sketch payload: '!!!'$"):
        contains_value("!!!", 1, "integer")


class TestBinaryCanonicalForm:
    def test_the_published_hex_spelling_hashes_as_its_bytes(self) -> None:
        assert low64_md5(canonical_form("0aff", "binary")) == 8458408032758825719


_EQUALS = [
    pytest.param(
        lambda: sketch_kind("integer"),
        "integer",
        id="TestSketchKind.test_a_covered_type_resolves_its_kind",
    ),
    pytest.param(
        lambda: sketch_kind("bigint unsigned"),
        "integer",
        id="TestSketchKind.test_a_covered_type_resolves_its_kind",
    ),
    pytest.param(
        lambda: sketch_kind("NUMBER(38,0)"),
        "decimal",
        id="TestSketchKind.test_a_covered_type_resolves_its_kind",
    ),
    pytest.param(
        lambda: sketch_kind("numeric(10,2)"),
        "decimal",
        id="TestSketchKind.test_a_covered_type_resolves_its_kind",
    ),
    pytest.param(
        lambda: sketch_kind("varchar(255)"),
        "text",
        id="TestSketchKind.test_a_covered_type_resolves_its_kind",
    ),
    pytest.param(
        lambda: sketch_kind("uuid"),
        "text",
        id="TestSketchKind.test_a_covered_type_resolves_its_kind",
    ),
    pytest.param(
        lambda: sketch_kind("boolean"),
        "boolean",
        id="TestSketchKind.test_a_covered_type_resolves_its_kind",
    ),
    pytest.param(
        lambda: sketch_kind("timestamp with time zone"),
        "temporal",
        id="TestSketchKind.test_a_covered_type_resolves_its_kind",
    ),
    pytest.param(
        lambda: sketch_kind("Nullable(Int32)"),
        "integer",
        id="TestSketchKind.test_a_covered_type_resolves_its_kind",
    ),
    pytest.param(
        lambda: sketch_kind("UInt64"),
        "integer",
        id="TestSketchKind.test_a_covered_type_resolves_its_kind",
    ),
    pytest.param(
        lambda: sketch_kind("HUGEINT"),
        "integer",
        id="TestSketchKind.test_a_covered_type_resolves_its_kind",
    ),
    pytest.param(
        lambda: sketch_kind("UBIGINT"),
        "integer",
        id="TestSketchKind.test_a_covered_type_resolves_its_kind",
    ),
    pytest.param(
        lambda: sketch_kind("INT64"),
        "integer",
        id="TestSketchKind.test_a_covered_type_resolves_its_kind",
    ),
    pytest.param(
        lambda: sketch_kind("BOOL"),
        "boolean",
        id="TestSketchKind.test_a_covered_type_resolves_its_kind",
    ),
    pytest.param(
        lambda: sketch_kind("Bool"),
        "boolean",
        id="TestSketchKind.test_a_covered_type_resolves_its_kind",
    ),
    pytest.param(
        lambda: sketch_kind("Date32"),
        "temporal",
        id="TestSketchKind.test_a_covered_type_resolves_its_kind",
    ),
    pytest.param(
        lambda: sketch_kind("DateTime64(6)"),
        "temporal",
        id="TestSketchKind.test_a_covered_type_resolves_its_kind",
    ),
    pytest.param(
        lambda: sketch_kind("FixedString(10)"),
        "text",
        id="TestSketchKind.test_a_covered_type_resolves_its_kind",
    ),
    pytest.param(
        lambda: sketch_kind("bytea"),
        "binary",
        id="TestSketchKind.test_a_covered_type_resolves_its_kind",
    ),
    pytest.param(
        lambda: sketch_kind("VARBINARY(16)"),
        "binary",
        id="TestSketchKind.test_a_covered_type_resolves_its_kind",
    ),
    pytest.param(
        lambda: canonical_form(dt.time(0, 0, 37), "temporal"),
        "00:00:37",
        id="TestDatelessTemporalForms.test_the_canonical_form_carries_no_date",
    ),
    pytest.param(
        lambda: canonical_form(dt.time(12, 30, 0, 250000), "temporal"),
        "12:30:00.250000",
        id="TestDatelessTemporalForms.test_the_canonical_form_carries_no_date",
    ),
    pytest.param(
        lambda: canonical_form(
            dt.time(1, 0, 0, 250000, tzinfo=dt.timezone(dt.timedelta(hours=2))),
            "temporal",
        ),
        "23:00:00.250000Z",
        id="TestDatelessTemporalForms.test_the_canonical_form_carries_no_date",
    ),
    pytest.param(
        lambda: canonical_form(1990, "temporal"),
        "1990",
        id="TestDatelessTemporalForms.test_the_canonical_form_carries_no_date",
    ),
    pytest.param(
        lambda: canonical_form(True, "boolean"),
        "true",
        id="test_the_canonical_form_of_a_boolean_and_a_temporal",
    ),
    pytest.param(
        lambda: canonical_form(False, "boolean"),
        "false",
        id="test_the_canonical_form_of_a_boolean_and_a_temporal",
    ),
    pytest.param(
        lambda: canonical_form(0, "boolean"),
        "false",
        id="test_the_canonical_form_of_a_boolean_and_a_temporal",
    ),
    pytest.param(
        lambda: canonical_form(dt.datetime(2024, 1, 2, 3, 4, 5, tzinfo=dt.UTC), "temporal"),
        "2024-01-02T03:04:05Z",
        id="test_the_canonical_form_of_a_boolean_and_a_temporal",
    ),
    pytest.param(
        lambda: canonical_form(dt.date(2024, 1, 2), "temporal"),
        "2024-01-02",
        id="test_the_canonical_form_of_a_boolean_and_a_temporal",
    ),
    pytest.param(
        lambda: canonical_form("2024-01-02", "temporal"),
        "2024-01-02",
        id="test_the_canonical_form_of_a_boolean_and_a_temporal",
    ),
    pytest.param(
        lambda: canonical_form(memoryview(b"\n\xff"), "binary"),
        b"\n\xff",
        id="TestBinaryCanonicalForm.test_a_driver_bytes_value_hashes_unencoded",
    ),
    pytest.param(
        lambda: decode_sketch(pack_sketch([500, 1, 999, 250])),
        [1, 250, 500, 999],
        id="TestPackAndDecode.test_round_trips_in_ascending_order_regardless_of_input_order",
    ),
    pytest.param(
        lambda: decode_sketch(pack_sketch([])),
        [],
        id="TestPackAndDecode.test_an_empty_sketch_round_trips_to_an_empty_list",
    ),
    pytest.param(
        lambda: decode_sketch(pack_sketch([2**64 - 1])),
        [2**64 - 1],
        id="TestPackAndDecode.test_a_value_at_the_unsigned_64_bit_ceiling_round_trips",
    ),
    pytest.param(
        lambda: answerable_subset_containment([1, 2, 3], [1, 2, 3, 4, 5]),
        (1.0, 3),
        id="TestAnswerableSubsetContainment.test_an_untruncated_parent_needs_no_threshold",
    ),
    pytest.param(
        lambda: answerable_subset_containment([1, 3], [1, 2]),
        (0.5, 2),
        id="test_an_exact_parent_answers_for_every_child_hash",
    ),
]
_IS = [
    pytest.param(
        lambda: sketch_kind("double precision"),
        None,
        id="TestSketchKind.test_a_type_with_no_canonical_encoding_resolves_nothing",
    ),
    pytest.param(
        lambda: sketch_kind("money"),
        None,
        id="TestSketchKind.test_a_type_with_no_canonical_encoding_resolves_nothing",
    ),
    pytest.param(
        lambda: sketch_kind("json"),
        None,
        id="TestSketchKind.test_a_type_with_no_canonical_encoding_resolves_nothing",
    ),
    pytest.param(
        lambda: sketch_kind("integer[]"),
        None,
        id="TestSketchKind.test_a_type_with_no_canonical_encoding_resolves_nothing",
    ),
    pytest.param(
        lambda: sketch_kind("Decimal256(4)"),
        None,
        id="TestSketchKind.test_a_type_with_no_canonical_encoding_resolves_nothing",
    ),
    pytest.param(
        lambda: sketch_kind("BIGNUMERIC"),
        None,
        id="TestSketchKind.test_a_type_with_no_canonical_encoding_resolves_nothing",
    ),
    pytest.param(
        lambda: contains_value(pack_sketch([15584161582054922406]), 42, "integer"),
        True,
        id="TestContainsValue.test_exact_membership_uses_the_published_test_vectors",
    ),
    pytest.param(
        lambda: contains_value(pack_sketch([15584161582054922406]), -7, "integer"),
        False,
        id="TestContainsValue.test_exact_membership_uses_the_published_test_vectors",
    ),
    pytest.param(
        lambda: contains_value(pack_sketch([low64_md5("true")]), True, "boolean"),
        True,
        id="test_membership_hashes_the_value_under_its_kind",
    ),
    pytest.param(
        lambda: decode_sketch("not valid base64!!!"),
        None,
        id="TestPackAndDecode.test_invalid_base64_decodes_to_none",
    ),
    pytest.param(
        lambda: decode_sketch("QQ=="),
        None,
        id="TestPackAndDecode.test_a_length_not_a_multiple_of_eight_decodes_to_none",
    ),
    pytest.param(
        lambda: decode_sketch("AAAA AAAA AAA="),
        None,
        id="test_a_payload_with_characters_outside_the_alphabet_is_refused",
    ),
    pytest.param(
        lambda: answerable_subset_containment([1024, 5000], list(range(1, 1025))),
        None,
        id="test_a_child_hash_at_the_parents_threshold_is_not_answerable",
    ),
]


@pytest.mark.parametrize(("call", "expected"), _EQUALS)
def test_each_value_reads_as_expected(call: Any, expected: Any) -> None:
    assert call() == expected


@pytest.mark.parametrize(("call", "expected"), _IS)
def test_each_value_reads_as_a_flag(call: Any, expected: Any) -> None:
    assert call() is expected
