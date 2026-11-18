"""`resolve` answers a phrase from one column's published values (MCP.md 4.7)."""

from __future__ import annotations

from typing import Any

import pytest

from dbprint.engine.value_resolution import DOMAIN_LIMIT, fold, resolve, spelling_groups
from dbprint.spec.scope import scope_of


RANK_ENTRIES: list[Any] = [
    {"value": "species", "count": 288},
    {"value": "genus", "count": 8},
    {"value": "family", "count": 4},
]
MEDIUM_NOTES = {"control": "No growth medium: a no-treatment control group"}
SCOPE = scope_of({"row_count": 900, "scope": {"rows_scanned": 300, "filter": "plot < 4"}})


@pytest.mark.parametrize(
    ("text", "other", "same"),
    [
        ("  ACTIVE ", "active", True),
        ("Credit-Card", "credit-card", True),
        ("José", "josé", True),
        ("  active ", "active", True),
        ("Straße", "STRASSE", False),
        ("\tactive", "active", False),
    ],
)
def test_the_fold_is_lower_and_space_trim_and_no_more(text: str, other: str, same: bool) -> None:
    """SPEC 2.2.4: `LOWER(TRIM(...))`, which `casefold` is not; punctuation and accents stay."""

    assert (fold(text) == fold(other)) is same


def test_a_stored_value_resolves_whatever_its_casing_and_carries_its_note() -> None:
    exact = resolve("genus", RANK_ENTRIES, {}, coverage=1.0)
    recased = resolve("Genus", RANK_ENTRIES, {}, coverage=1.0)
    noted = resolve("control", [{"value": "control", "count": 12}], MEDIUM_NOTES, coverage=1.0)

    assert exact["match"] == "stored"
    assert exact["spellings"] == [{"value": "genus", "count": 8}]
    assert recased["spellings"][0]["value"] == "genus"
    assert noted["spellings"][0]["note"] == "No growth medium: a no-treatment control group"


@pytest.mark.parametrize(
    ("text", "entries", "notes", "defined"),
    [
        pytest.param(
            "no-treatment control group",
            [{"value": "control", "count": 12}, {"value": "peat", "count": 30}],
            MEDIUM_NOTES,
            ["control"],
            id="a phrase from a note finds the value it defines",
        ),
        pytest.param(
            "ontrol grou",
            [{"value": "control", "count": 12}],
            MEDIUM_NOTES,
            None,
            id="a fragment that is not a whole phrase does not match",
        ),
        pytest.param(
            "inactive members",
            [{"value": "A", "count": 5}],
            {"A": "active"},
            None,
            id="a note inside a longer word does not match",
        ),
        pytest.param(
            "the active ones",
            [{"value": "A", "count": 5}],
            {"A": "active"},
            ["A"],
            id="a note that is a whole phrase of the text matches",
        ),
    ],
)
def test_a_definition_matches_on_word_boundaries(
    text: str,
    entries: list[Any],
    notes: dict[str, str],
    defined: list[str] | None,
) -> None:
    reply = resolve(text, entries, notes, coverage=1.0)

    assert (reply["match"] == "definition") is (defined is not None)

    if defined:
        assert [c["value"] for c in reply["candidates"]] == defined


def test_a_misspelling_ranks_the_value_it_resembles_and_a_stranger_matches_nothing() -> None:
    near = resolve("specie", RANK_ENTRIES, {}, coverage=1.0)
    far = resolve("zzzzzzzzzz", RANK_ENTRIES, {}, coverage=1.0)
    many = resolve(
        "rank-07",
        [{"value": f"rank-{i:02d}", "count": 1} for i in range(20)],
        {},
        coverage=1.0,
    )

    assert near["match"] == "nearest"
    assert near["candidates"][0]["value"] == "species"
    assert near["candidates"][0]["score"] > 0
    assert far["match"] == "none"
    assert "candidates" not in far
    assert len(many.get("candidates", [])) <= 5


def test_a_reply_carries_the_domain_only_where_the_list_is_whole_and_short() -> None:
    whole = resolve("genus", RANK_ENTRIES, {}, coverage=1.0)
    long = resolve(
        "v1",
        [{"value": f"v{i}", "count": 1} for i in range(DOMAIN_LIMIT + 1)],
        {},
        coverage=1.0,
    )
    sampled = resolve("genus", RANK_ENTRIES, {}, coverage=0.4)
    unlabelled = resolve(
        "2019",
        [{"value": 2018, "count": 1}, {"value": 2019, "count": 2}],
        {},
        coverage=None,
        complete=True,
    )

    assert [e["value"] for e in whole["domain"]] == ["species", "genus", "family"]
    assert (whole["listed"], whole["exhaustive"]) == (3, True)
    assert "domain" not in long
    assert "not evidence" in sampled["sample_caveat"]
    assert "domain" not in sampled
    assert sampled["exhaustive"] is False
    assert (unlabelled["match"], unlabelled["exhaustive"]) == ("stored", True)
    assert [e["value"] for e in unlabelled["domain"]] == [2018, 2019]
    assert "sample_caveat" not in unlabelled


def test_an_unavailable_column_answers_with_its_reason_and_states_it_is_not_exhaustive() -> None:
    reply = resolve("genus", [], {}, coverage=None, unavailable_reason="column is redacted")
    scoped = resolve(
        "x",
        RANK_ENTRIES,
        {},
        coverage=1.0,
        scope=SCOPE,
        unavailable_reason="column is redacted",
    )

    assert reply == {
        "match": "unavailable",
        "reason": "column is redacted",
        "coverage": None,
        "exhaustive": False,
        "listed": 0,
    }
    assert (scoped["match"], scoped["exhaustive"]) == ("unavailable", False)
    assert scoped["scope"]["filter"] == "plot < 4"
    assert "domain" not in scoped


def test_a_complete_scoped_list_is_not_exhaustive_and_says_why() -> None:
    reply = resolve("cultivar", RANK_ENTRIES, {}, coverage=1.0, scope=SCOPE)

    assert (reply["match"], reply["exhaustive"]) == ("none", False)
    assert reply["scope"] == {"rows_scanned": 300, "filter": "plot < 4"}
    assert reply["row_count"] == 900
    assert "the list is the whole domain over the rows scanned" in reply["sample_caveat"]
    assert [e["value"] for e in reply["domain"]] == ["species", "genus", "family"]


def test_an_answer_is_the_whole_group_of_spellings() -> None:
    grouped = resolve(
        "SAND TRAY",
        [
            {"value": "sand tray", "count": 151},
            {"value": "Sand Tray", "count": 25, "spelling_of": "sand tray"},
        ],
        {},
        coverage=1.0,
    )
    alone = resolve("genus", RANK_ENTRIES, {}, coverage=1.0)

    assert grouped["match"] == "stored"
    assert [s["value"] for s in grouped["spellings"]] == ["sand tray", "Sand Tray"]
    assert [s["value"] for s in alone["spellings"]] == ["genus"]


@pytest.mark.parametrize(
    ("values", "groups"),
    [
        pytest.param(
            [("Active", 90), ("ACTIVE", 10)],
            {1: "Active"},
            id="the most frequent spelling is canonical",
        ),
        pytest.param(
            [("ACTIVE", 10), ("Active", 90)],
            {0: "Active"},
            id="the canonical member can sit anywhere",
        ),
        pytest.param(
            [("Active", 90), ("Retired", 50)],
            {},
            id="an ungrouped value is absent from the map",
        ),
        pytest.param(
            [("Active", 50), ("ACTIVE", 50)],
            {1: "Active"},
            id="a tie goes to the earlier entry",
        ),
        pytest.param(
            [("Active", 90), ("ACTIVE", 10), ("active", 5)],
            {1: "Active", 2: "Active"},
            id="three spellings name the same canonical",
        ),
        pytest.param([(1, 10), (1.0, 5), (True, 2)], {}, id="non-string values never group"),
    ],
)
def test_two_entries_are_one_category_when_their_values_fold_to_one_key(
    values: list[tuple[Any, int]],
    groups: dict[int, str],
) -> None:
    assert spelling_groups(values) == groups
