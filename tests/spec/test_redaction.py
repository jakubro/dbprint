"""SPEC 2.2.9's substitution primitives: a stable salted digest, a mask, and the 90-day floor."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from dbprint.spec.normalization import fold
from dbprint.spec.redaction import (
    apply_redaction_rule,
    coarsen_day_count,
    governed_literals,
    is_digest,
    redact_value,
)


@pytest.mark.parametrize(("days", "expected"), [(0, 0), (89, 0), (90, 90), (179, 90), (180, 180)])
def test_a_day_count_floors_to_ninety(days: int, expected: int) -> None:
    assert coarsen_day_count(days) == expected


def test_a_digest_depends_on_the_salt_and_the_value() -> None:
    digests = {
        redact_value("alice", "hash", "pepper"),
        redact_value("alice", "hash", "salt"),
        redact_value("bob", "hash", "pepper"),
    }

    assert len(digests) == 3


@pytest.mark.parametrize("salt", [None, "", "   "])
def test_a_digest_without_a_salt_is_refused(salt: str | None) -> None:
    with pytest.raises(
        ValueError,
        match=r"^hash redaction requires a redaction_salt carrying a value$",
    ):
        redact_value("alice", "hash", salt)


@pytest.mark.parametrize("value", ["alice", 7, Decimal("1.50"), True, "", "[redacted]"])
def test_every_digest_has_the_digest_form(value: object) -> None:
    assert is_digest(redact_value(value, "hash", "pepper"))


@pytest.mark.parametrize(
    "value",
    [
        "[redacted]",
        "62d0a49769945fd",
        "62d0a49769945fd4a",
        "62D0A49769945FD4",
        6200049769945004,
        None,
    ],
)
def test_anything_else_is_not_a_digest(value: object) -> None:
    assert not is_digest(value)


def test_withholding_tolerates_a_field_already_absent() -> None:
    column = {"redacted": "mask", "mean": 1.5}

    apply_redaction_rule(column)

    assert column == {"redacted": "mask"}


_EQUALS = [
    pytest.param(lambda: fold("  Ab C "), "ab c", id="test_fold_trims_spaces_only_then_lowercases"),
    pytest.param(
        lambda: fold("\tAb\t"),
        "\tab\t",
        id="test_fold_trims_spaces_only_then_lowercases",
    ),
    pytest.param(lambda: fold("XY "), "xy", id="test_fold_trims_spaces_only_then_lowercases"),
    pytest.param(
        lambda: governed_literals(
            {
                "values": [{"value": "a", "count": 2}, {"value": 7, "count": 1}],
                "range": {"min": "a", "max": "z"},
                "percentiles": {"p50": "m", "p99": "y"},
                "cardinality": 3,
            },
        ),
        {"values": ["a", 7], "range": ["a", "z"], "percentiles": ["m", "y"]},
        id="test_governed_literals_lists_every_published_literal_per_field",
    ),
    pytest.param(
        lambda: governed_literals({"values": [{"count": 2}], "redacted": "drop"}),
        {"values": [], "range": [], "percentiles": []},
        id="test_governed_literals_reads_nothing_from_a_dropped_or_malformed_block",
    ),
    pytest.param(
        lambda: governed_literals({"values": "x", "range": ["a"], "percentiles": 3}),
        {"values": [], "range": [], "percentiles": []},
        id="test_governed_literals_reads_nothing_from_a_dropped_or_malformed_block",
    ),
    pytest.param(
        lambda: governed_literals({"values": ["x", None, {"count": 1}], "range": {}}),
        {"values": [], "range": [], "percentiles": []},
        id="test_governed_literals_reads_nothing_from_a_dropped_or_malformed_block",
    ),
    pytest.param(
        lambda: governed_literals({}),
        {"values": [], "range": [], "percentiles": []},
        id="test_governed_literals_reads_nothing_from_a_dropped_or_malformed_block",
    ),
    pytest.param(
        lambda: redact_value("alice", "hash", "pepper"),
        "62d0a49769945fd4",
        id="test_a_digest_is_stable_across_releases",
    ),
    pytest.param(
        lambda: redact_value(Decimal("1.50"), "hash", "pepper"),
        redact_value(Decimal("1.5"), "hash", "pepper"),
        id="test_an_exact_number_is_digested_as_the_artifact_spells_it",
    ),
    pytest.param(
        lambda: redact_value("alice", "mask", None),
        "[redacted]",
        id="test_a_mask_substitutes_the_placeholder",
    ),
]


@pytest.mark.parametrize(("call", "expected"), _EQUALS)
def test_each_value_reads_as_expected(call: Any, expected: Any) -> None:
    assert call() == expected
