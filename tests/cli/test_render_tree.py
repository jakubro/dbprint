"""Header emission on path change, right-anchored alignment, direction-correct truncation."""

from __future__ import annotations

import pytest

from dbprint.cli.rendering import tree


class TestHeaderPath:
    def test_two_part_fqn_groups_under_connection_and_schema(self) -> None:
        assert tree.header_path("acme", "seedbank.accession") == ("acme", "seedbank")
        assert tree.leaf_name("seedbank.accession") == "accession"

    def test_three_part_fqn_nests_database_then_schema(self) -> None:
        assert tree.header_path("wh", "fixture.fieldwork.sowing_trial") == (
            "wh",
            "fixture",
            "fieldwork",
        )
        assert tree.leaf_name("fixture.fieldwork.sowing_trial") == "sowing_trial"


class TestDivergentHeaders:
    def test_unchanged_path_emits_nothing(self) -> None:
        # consecutive siblings share (connection, schema) -> no header re-emit
        assert tree.divergent_headers(("acme", "seedbank"), ("acme", "seedbank")) == []

    def test_schema_change_emits_only_the_new_schema(self) -> None:
        assert tree.divergent_headers(("acme", "seedbank"), ("acme", "fixture")) == [(1, "fixture")]

    def test_connection_change_reemits_the_whole_path(self) -> None:
        assert tree.divergent_headers(("acme", "seedbank"), ("other", "seedbank")) == [
            (0, "other"),
            (1, "seedbank"),
        ]

    def test_initial_path_emits_every_level(self) -> None:
        assert tree.divergent_headers((), ("acme", "fixture", "fieldwork")) == [
            (0, "acme"),
            (1, "fixture"),
            (2, "fieldwork"),
        ]


class TestResolveCap:
    @pytest.mark.parametrize("width,expected", [(200, 120), (80, 80), (None, 120)])
    def test_caps_at_120(self, width: int | None, expected: int) -> None:
        assert tree.resolve_cap(width) == expected


class TestLeafWidthInvariant:
    """Below the floor where name and block cannot both fit, the block is shed - `cap` is an
    invariant, and the name takes the full remaining width.
    """

    def test_narrow_cap_sheds_the_block_and_stays_within_cap(self) -> None:
        cap = 40
        line = tree.leaf_metrics(
            2,
            "germination_trial",
            cap=cap,
            rows=tree.rows_text(120),
            elapsed=tree.duration_text(100),
        )

        assert len(line) <= cap
        assert "germination_trial" in line
        assert "rows" not in line  # the block was shed, not squeezed into an unreadable stub
