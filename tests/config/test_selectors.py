"""Selector unit tests - fnmatch semantics + intersect/union rules."""

from __future__ import annotations

from typing import ClassVar

import pytest

from dbprint.config import expand, match, selectors


@pytest.mark.parametrize(
    ("fqn", "include", "exclude", "matches"),
    [
        ("garden.seedbank.accession", ["garden.seedbank.accession"], [], True),
        ("garden.seedbank.accession", ["garden.seedbank.germination_trial"], [], False),
        ("garden.seedbank.accession", ["garden.seedbank.*"], [], True),
        # fnmatch * is greedy and crosses dot separators.
        ("garden.seedbank.accession", ["garden.*"], [], True),
        ("a.b.c", ["a.?.c"], [], True),
        ("a.bb.c", ["a.?.c"], [], False),
        ("a.b.c", [], [], False),
        ("a.b.c", ["a.*"], ["a.b.c"], False),
        ("garden.seedbank.storage_reading", ["garden.*"], ["*.storage_*"], False),
        # Only the pattern is folded; an adapter owes a lowercased FQN (ARCHITECTURE 6).
        ("Garden.Seedbank.Accession", ["garden.seedbank.*"], [], False),
        ("garden.seedbank.accession", ["GARDEN.SEEDBANK.ACCESSION"], [], True),
        ("garden.seedbank.accession", ["Garden.Seedbank.Accession"], [], True),
        ("garden.seedbank.accession", ["GARDEN.*"], [], True),
        ("garden.seedbank.accession", ["*"], ["GARDEN.SEEDBANK.ACCESSION"], False),
        ("garden.seedbank.storage_reading", ["*"], ["*.STORAGE_*"], False),
        ("a.b.c", ["a.[A-Z].c"], [], True),
    ],
)
def test_a_name_matches_by_fnmatch_with_the_pattern_folded_and_exclude_winning(
    fqn: str,
    include: list[str],
    exclude: list[str],
    matches: bool,
) -> None:
    assert match(fqn, include, exclude) is matches


class TestExpand:
    FQNS: ClassVar[list[str]] = [
        "garden.seedbank.accession",
        "garden.seedbank.germination_trial",
        "garden.seedbank.storage_reading",
        "garden.fieldwork.collector",
        "fixture.staging.active_curators",
    ]

    def test_config_include_only(self) -> None:
        result = expand(self.FQNS, ["garden.seedbank.*"], [])
        assert result == [
            "garden.seedbank.accession",
            "garden.seedbank.germination_trial",
            "garden.seedbank.storage_reading",
        ]

    def test_config_include_plus_exclude(self) -> None:
        result = expand(self.FQNS, ["garden.*"], ["*.storage_*"])
        assert result == [
            "garden.seedbank.accession",
            "garden.seedbank.germination_trial",
            "garden.fieldwork.collector",
        ]

    def test_cli_include_narrows_config_include(self) -> None:
        # CLI include intersects with config include - narrowing only.
        result = expand(
            self.FQNS,
            config_include=["garden.*"],
            config_exclude=[],
            cli_include=["garden.seedbank.*"],
        )
        assert result == [
            "garden.seedbank.accession",
            "garden.seedbank.germination_trial",
            "garden.seedbank.storage_reading",
        ]

    def test_cli_include_cannot_widen_beyond_config(self) -> None:
        # fixture.* would match cli_include but config restricts to garden.*
        result = expand(
            self.FQNS,
            config_include=["garden.*"],
            config_exclude=[],
            cli_include=["fixture.*"],
        )
        assert result == []

    def test_cli_exclude_unions_with_config_exclude(self) -> None:
        result = expand(
            self.FQNS,
            config_include=["garden.*"],
            config_exclude=["*.storage_*"],
            cli_exclude=["garden.fieldwork.*"],
        )
        assert result == [
            "garden.seedbank.accession",
            "garden.seedbank.germination_trial",
        ]

    def test_preserves_input_order(self) -> None:
        scrambled = list(reversed(self.FQNS))
        result = expand(scrambled, ["*"], [])
        assert result == scrambled

    def test_empty_input(self) -> None:
        assert expand([], ["*"], []) == []


class TestMayHold:
    @pytest.mark.parametrize(
        ("include", "held"),
        [
            (["orchard.*"], True),
            (["grove.*"], False),
            (["*.public.bed"], True),
            (["orch*"], True),
            (["Orchard.public.*"], True),
            (["orchardx.*", "grove.*"], False),
        ],
    )
    def test_a_namespace_no_pattern_can_reach_is_skippable(
        self,
        include: list[str],
        held: bool,
    ) -> None:
        assert selectors.may_hold("orchard", include) is held
