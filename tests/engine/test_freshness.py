"""Freshness duration parser + manifest evaluation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from dbprint.config.duration import DurationError, format_threshold, parse_duration
from dbprint.engine.freshness import evaluate, format_age


_NOW = datetime(2026, 6, 10, 12, 0, 0, tzinfo=UTC)


def _manifest_with(*entries: tuple[str, str | None]) -> dict[str, object]:
    return {
        "tables": {fqn: {"profiled_at": pa} for fqn, pa in entries},
    }


def _ts(now: datetime, age_days: float) -> str:
    return (now - timedelta(days=age_days)).isoformat().replace("+00:00", "Z")


@pytest.mark.parametrize(
    ("text", "days"),
    [("7d", 7.0), ("12h", 0.5), ("30m", 30 / (24 * 60)), ("60s", 60 / (24 * 3600)), ("7D", 7.0)],
)
def test_a_duration_reads_as_days_in_any_case(text: str, days: float) -> None:
    assert parse_duration(text) == pytest.approx(days)


@pytest.mark.parametrize("text", ["1d12h", "7x"])
def test_a_compound_or_unknown_unit_is_refused(text: str) -> None:
    with pytest.raises(DurationError):
        parse_duration(text)


@pytest.mark.parametrize(
    ("entries", "max_age_days", "stale"),
    [
        pytest.param([], 7.0, [], id="an empty manifest"),
        pytest.param([("a", 2.0)], 7.0, [], id="a recent entry is not stale"),
        pytest.param([("a", 10.0)], 7.0, [("a", 10.0)], id="an aged entry is flagged"),
        pytest.param(
            [("a", 7.0)],
            7.0,
            [("a", 7.0)],
            id="an entry exactly at its threshold is stale",
        ),
        pytest.param([("a", 0.0)], 0.0, [("a", 0.0)], id="a zero threshold flags a fresh entry"),
        pytest.param(
            [("a", None)],
            7.0,
            [("a", float("inf"))],
            id="a missing profiled_at is unknown",
        ),
    ],
)
def test_an_entry_is_stale_when_its_age_reaches_the_threshold(
    entries: list[tuple[str, float | None]],
    max_age_days: float,
    stale: list[tuple[str, float]],
) -> None:
    manifest = _manifest_with(
        *((fqn, None if age is None else _ts(_NOW, age)) for fqn, age in entries),
    )

    assert [(s.fqn, s.age_days) for s in evaluate(manifest, max_age_days, _NOW)] == [
        (fqn, pytest.approx(age)) for fqn, age in stale
    ]


@pytest.mark.parametrize(
    ("entries", "thresholds", "judged"),
    [
        pytest.param(
            [("a", 3.0), ("b", 3.0)],
            {"a": 1.0, "b": 30.0},
            [("a", 1.0)],
            id="each entry is judged against its own threshold",
        ),
        pytest.param(
            [("a", 10.0)],
            {"a": 2.0},
            [("a", 2.0)],
            id="the entry carries the threshold that judged it",
        ),
        pytest.param([("a", 10.0)], {"a": 30.0}, [], id="a resolver overrides the run-level value"),
        pytest.param(
            [("a", None)],
            {"a": 2.0},
            [("a", 2.0)],
            id="an unknown age still carries its threshold",
        ),
        pytest.param(
            [("a", 10.0), ("b", 10.0)],
            None,
            [("a", 7.0), ("b", 7.0)],
            id="without a resolver every entry takes the run-level value",
        ),
    ],
)
def test_a_per_table_threshold_reaches_evaluate_through_the_resolver(
    entries: list[tuple[str, float | None]],
    thresholds: dict[str, float] | None,
    judged: list[tuple[str, float]],
) -> None:
    manifest = _manifest_with(
        *((fqn, None if age is None else _ts(_NOW, age)) for fqn, age in entries),
    )
    resolver = None if thresholds is None else thresholds.__getitem__
    stale = evaluate(manifest, 7.0, _NOW, threshold_for=resolver)

    assert [(s.fqn, s.max_age_days) for s in stale] == judged


@pytest.mark.parametrize(
    ("age", "text"),
    [(2.5, "2d 12h"), (0.25, "6.0h"), (float("inf"), "unknown")],
    ids=["days and hours", "sub-day in hours", "infinity reads unknown"],
)
def test_an_age_reads_as_days_hours_or_unknown(age: float, text: str) -> None:
    assert format_age(age) == text


@pytest.mark.parametrize(
    ("days", "text"),
    [(7.0, "7d"), (0.5, "12h"), (30 / (24 * 60), "30m"), (45 / (24 * 3600), "45s"), (2.0, "2d")],
)
def test_a_configured_threshold_renders_back_in_the_finest_exact_unit(
    days: float,
    text: str,
) -> None:
    """`--max-age 12h` must render back as `12h`, not the compound shape a measured age uses."""

    assert format_threshold(days) == text
