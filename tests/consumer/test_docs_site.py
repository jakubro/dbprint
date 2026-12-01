"""The docs site's rendering layer (`dbprint.docs.view`) against the adversarial print's states.

The view functions are the rendering rules the site must get right, so a claim against them
is a claim against the site; the Context tab's fragment is `dbprint context`'s, asserted there.
"""

from __future__ import annotations

import html
import re

import pytest
import yaml

from dbprint.config import ConnectionConfig
from dbprint.docs import catalogue, view, web
from tests.fixtures.adversarial import (
    CONNECTION_NOTE,
    DECLARED_MISSING_KIND,
    DECLARED_MISSING_TABLE,
    DELIMITER_COLUMN,
    DELIMITER_TABLE,
    DELIMITER_VALUE,
    EMPTY_COLUMNS_NOTE,
    EMPTY_COLUMNS_TABLE,
    EMPTY_JOIN_COLUMN,
    EMPTY_JOIN_TABLE,
    EMPTY_JOIN_TARGET,
    EMPTY_JOIN_TARGET_COLUMN,
    EXPONENT_FORM,
    EXTREME_TABLE,
    GRAIN_NO_OUTCOME_TABLE,
    GRAMMAR_VALUE,
    HUMAN_EDGE_COLUMN,
    HUMAN_EDGE_NOTE,
    HUMAN_EDGE_TARGET,
    INCOMPLETE_GRAIN_TABLE,
    LINE_BREAK_VALUE,
    NEVER_DECLARED_KIND,
    ORPHAN_SPELLING_COLUMN,
    ORPHAN_SPELLING_TABLE,
    ORPHAN_SPELLING_VALUE,
    OUTRANKED_VALUE,
    OUTSIDE_PRINT_TABLE,
    PERCENTILE_INSIDE_RANGE_COLUMN,
    REJECTED_FIELD_NOTE,
    REJECTED_FIELD_TABLE,
    SCOPED_COMPLETE_LIST_COLUMN,
    SCOPED_KEY_COLUMN,
    SCOPED_LATEST_COLUMN,
    SCOPED_PART_COLUMN,
    SCOPED_PART_PATH,
    SCOPED_TABLE,
    SEVERAL_EDGES_COLUMN,
    SEVERAL_EDGES_TABLE,
    SPELLING_COLUMN,
    SPELLING_GROUP,
    SPELLING_GROUP_COLUMN,
    SPELLING_GROUP_TABLE,
    SPELLING_VALUES,
    UNEVALUATED_TABLE,
    UNREADABLE_PROFILED_AT,
    UNREADABLE_PROFILED_TABLE,
    VOID_VERDICT_NOTE,
    AdversarialPrint,
)


def _conn(adversarial_print: AdversarialPrint) -> ConnectionConfig:
    return adversarial_print.conn


def _artifacts(adversarial_print: AdversarialPrint, table: str) -> catalogue.TableArtifacts:
    found = catalogue.load_connections([_conn(adversarial_print)])[0]
    artifacts = catalogue.load_table(found, table)
    assert artifacts is not None

    return artifacts


def _statistics(adversarial_print: AdversarialPrint, table: str) -> dict | None:
    return _artifacts(adversarial_print, table).statistics


def test_scoped_table_states_the_population(adversarial_print: AdversarialPrint) -> None:
    statistics = _statistics(adversarial_print, SCOPED_TABLE)
    assert statistics is not None

    scope = view.scope_view(statistics)

    assert scope is not None
    assert scope["rows_scanned"] == 250
    assert scope["row_count"] == 1000
    assert scope["share"] == 0.25  # noqa: RUF069 - the expected value is an exact literal


def test_empty_columns_map_says_the_scan_read_nothing(adversarial_print: AdversarialPrint) -> None:
    statistics = _statistics(adversarial_print, EMPTY_COLUMNS_TABLE)

    assert view.columns_empty_notice(statistics)
    assert view.columns_empty_notice(_statistics(adversarial_print, SCOPED_TABLE)) is None
    assert EMPTY_COLUMNS_NOTE in _page_text(adversarial_print, EMPTY_COLUMNS_TABLE)


def test_catalog_only_table_renders_no_dependency_or_layout_claim(
    adversarial_print: AdversarialPrint,
) -> None:
    """Neither field was queried; rendering an empty one would claim a measurement."""

    statistics = _statistics(adversarial_print, UNEVALUATED_TABLE)
    assert statistics is not None
    assert statistics["catalog_only"] is True

    assert view.physical_layout_view(statistics) is None
    assert view.dependencies_view(statistics) == []


def test_declared_missing_artifact_is_named_and_distinguished(
    adversarial_print: AdversarialPrint,
) -> None:
    artifacts = _artifacts(adversarial_print, DECLARED_MISSING_TABLE)

    assert artifacts.missing == (DECLARED_MISSING_KIND,)

    notice = view.missing_artifacts_notice(artifacts.missing)

    assert notice is not None
    assert DECLARED_MISSING_KIND in notice
    assert NEVER_DECLARED_KIND not in notice


def test_a_delimiter_in_a_value_survives_the_view(adversarial_print: AdversarialPrint) -> None:
    """Each bar is spelled on one line and loads back to exactly the stored literal."""

    statistics = _statistics(adversarial_print, DELIMITER_TABLE)
    assert statistics is not None

    values = view.values_view(statistics["columns"][DELIMITER_COLUMN])

    assert values is not None
    assert all("\n" not in bar["value"] for bar in values["bars"])
    assert {yaml.safe_load(bar["value"]) for bar in values["bars"]} == {
        DELIMITER_VALUE,
        LINE_BREAK_VALUE,
        GRAMMAR_VALUE,
    }


def test_a_scoped_page_carries_the_scanned_set_clause_beside_each_claim(
    adversarial_print: AdversarialPrint,
) -> None:
    page = _page(adversarial_print, SCOPED_TABLE)
    columns = {c["name"]: c for c in page["columns"]}
    complete = columns[SCOPED_COMPLETE_LIST_COLUMN]["value_list"]["coverage_text"]

    assert complete == "100% covered over the rows scanned"
    assert "candidate key over the rows scanned" in columns[SCOPED_KEY_COLUMN]["notes"]
    assert page["cards"]["freshest"]["clause"] == "over the rows scanned"
    assert columns[SCOPED_LATEST_COLUMN]["range"]["freshness_clause"] == "over the rows scanned"

    assert "true: 0 over the rows scanned; false: 250" in page["context"]["profile"]
    assert "nulls: 100% over the rows scanned" in page["context"]["profile"]


def test_an_unscoped_page_carries_no_clause(adversarial_print: AdversarialPrint) -> None:
    page = _page(adversarial_print, "public.cultivar")
    [column] = page["columns"]

    assert column["value_list"]["coverage_text"] == "100% covered"
    assert "over the rows scanned" not in column["notes"]


def _page(adversarial_print: AdversarialPrint, table: str) -> dict:
    found = catalogue.load_connections([_conn(adversarial_print)])[0]

    return view.build_table_view(found, _artifacts(adversarial_print, table))


def test_a_bar_is_spelled_so_it_reads_back_as_itself(adversarial_print: AdversarialPrint) -> None:
    statistics = _statistics(adversarial_print, DELIMITER_TABLE)
    assert statistics is not None

    values = view.values_view(statistics["columns"][SPELLING_COLUMN])

    assert values is not None
    assert [yaml.safe_load(bar["value"]) for bar in values["bars"]] == list(SPELLING_VALUES)
    assert all("\n" not in bar["value"] for bar in values["bars"])


def _page_html(adversarial_print: AdversarialPrint, table: str) -> str:
    client = web.create_app([_conn(adversarial_print)]).test_client()

    return client.get(f"/t/{_conn(adversarial_print).name}/{table}").data.decode()


def _page_text(adversarial_print: AdversarialPrint, table: str) -> str:
    page = re.sub(
        r"<(script|style)\b.*?</\1>|style=\"[^\"]*\"",
        " ",
        _page_html(adversarial_print, table),
        flags=re.DOTALL,
    )

    return html.unescape(re.sub(r"<[^>]+>", " ", page))


def test_a_statistic_is_spelled_as_the_artifact_spells_it_and_a_share_is_not_rounded_onto_a_bound(
    adversarial_print: AdversarialPrint,
) -> None:
    text = _page_text(adversarial_print, EXTREME_TABLE)

    assert EXPONENT_FORM.findall(text) == []
    assert "mean 18446744073709548000.0" in text
    assert "sum 0.00049" in text
    assert "99.98% covered" in text
    assert "99.96% of scanned rows" in text


@pytest.mark.parametrize(
    ("table", "state"),
    [(INCOMPLETE_GRAIN_TABLE, "bounded"), (GRAIN_NO_OUTCOME_TABLE, "not_determined")],
)
def test_a_grain_search_that_found_nothing_reads_as_its_own_state(
    adversarial_print: AdversarialPrint,
    table: str,
    state: str,
) -> None:
    grain = _page(adversarial_print, table)["grain"]

    assert (grain["state"], grain["key_list"]) == (state, [])


def test_an_orphan_spelling_stays_its_own_value(adversarial_print: AdversarialPrint) -> None:
    column = next(
        c
        for c in _page(adversarial_print, ORPHAN_SPELLING_TABLE)["columns"]
        if c["name"] == ORPHAN_SPELLING_COLUMN
    )

    assert ORPHAN_SPELLING_VALUE in [bar["value"] for bar in column["value_list"]["bars"]]


def test_an_unreadable_profiled_at_is_shown_as_written(adversarial_print: AdversarialPrint) -> None:
    text = " ".join(_page_text(adversarial_print, UNREADABLE_PROFILED_TABLE).split())

    assert f"profiled {UNREADABLE_PROFILED_AT}" in text
    assert " ago" not in text


def test_the_bounds_are_the_range_not_a_percentile(adversarial_print: AdversarialPrint) -> None:
    statistics = _statistics(adversarial_print, SCOPED_TABLE)
    assert statistics is not None

    rng = view.range_view(statistics["columns"][PERCENTILE_INSIDE_RANGE_COLUMN])

    assert rng is not None
    assert (rng["bounds"]["min"], rng["bounds"]["max"]) == ("2010-03-01", "2014-03-01")
    assert ("p01", "2010-04-01") in rng["percentiles"]


def test_the_notes_name_every_standing_edge(adversarial_print: AdversarialPrint) -> None:
    page = _page_html(adversarial_print, SEVERAL_EDGES_TABLE)
    start = page.index(f'<tr id="col-{SEVERAL_EDGES_COLUMN}"')
    row = html.unescape(page[start : page.index("</tr>", start)])

    assert "FK: public.cultivar.id (declared), public.wide_lookup.a (measured)" in row
    assert "public.batch.id (inferred)" not in row


def test_a_verdict_on_a_declared_edge_marks_nothing(adversarial_print: AdversarialPrint) -> None:
    page = _page_html(adversarial_print, SEVERAL_EDGES_TABLE)

    assert VOID_VERDICT_NOTE not in html.unescape(page)
    assert page.count("REJECTED by human annotation") == 1


def test_a_human_authored_edge_reaches_both_tables_tagged_annotated(
    adversarial_print: AdversarialPrint,
) -> None:
    source = _page_text(adversarial_print, SEVERAL_EDGES_TABLE)
    target = _page_text(adversarial_print, HUMAN_EDGE_TARGET)
    row = re.compile(rf"refers to\s+{HUMAN_EDGE_COLUMN}\s+{re.escape(HUMAN_EDGE_TARGET)}\s+")

    assert row.search(source)
    assert HUMAN_EDGE_NOTE in source
    assert re.search(rf"referenced by\s+\S+\s+{re.escape(SEVERAL_EDGES_TABLE)}\s+", target)
    assert "annotated" in target.split("referenced by", 1)[1]


def test_connection_notes_are_reachable_from_a_table_page(
    adversarial_print: AdversarialPrint,
) -> None:
    client = web.create_app([_conn(adversarial_print)]).test_client()
    index = client.get("/").data.decode()
    page = client.get(f"/t/{_conn(adversarial_print).name}/{SEVERAL_EDGES_TABLE}").data.decode()
    anchor = f"notes-{_conn(adversarial_print).name}"

    assert f'id="{anchor}"' in index
    assert html.unescape(index).count(CONNECTION_NOTE) == 1
    assert f'#{anchor}"' in page


def test_scoped_part_list_carries_the_clause(adversarial_print: AdversarialPrint) -> None:
    page = _page(adversarial_print, SCOPED_TABLE)
    column = next(c for c in page["columns"] if c["name"] == SCOPED_PART_COLUMN)
    part = next(p for p in column["parts"] if p["label"] == SCOPED_PART_COLUMN + SCOPED_PART_PATH)

    assert "values (complete over the rows scanned)" in part["notes"]


def test_an_entry_outside_the_print_reads_as_absent(adversarial_print: AdversarialPrint) -> None:
    found = catalogue.load_connections([_conn(adversarial_print)])[0]

    assert catalogue.load_table(found, OUTSIDE_PRINT_TABLE) is None
    assert OUTSIDE_PRINT_TABLE not in found.tables


def test_a_rejected_inferred_field_is_shown_marked_rejected(
    adversarial_print: AdversarialPrint,
) -> None:
    text = _page_text(adversarial_print, REJECTED_FIELD_TABLE)

    assert "REJECTED by human annotation: candidate key" in text
    assert REJECTED_FIELD_NOTE in text


@pytest.mark.parametrize(
    ("table", "other"),
    [(EMPTY_JOIN_TABLE, EMPTY_JOIN_TARGET), (EMPTY_JOIN_TARGET, EMPTY_JOIN_TABLE)],
)
def test_a_join_measured_empty_reads_no_match_on_every_tab_of_both_tables(
    adversarial_print: AdversarialPrint,
    table: str,
    other: str,
) -> None:
    page = _page(adversarial_print, table)
    rows = [*page["relationships"]["refers_to"], *page["relationships"]["referenced_by"]]
    row = next(r for r in rows if other in (r.get("target_table"), r.get("referencer_table")))

    assert "(inferred, no match)" in page["context"]["profile"]
    assert row["no_match"] is True
    assert "no match" in _relationships_row(adversarial_print, table, other)


def _relationships_row(adversarial_print: AdversarialPrint, table: str, other: str) -> str:
    page = _page_html(adversarial_print, table)
    panel = page.split('data-tab-panel="relationships"', 1)[1].split("</table>", 1)[0]
    row = next(r for r in panel.split("<tr>") if f">{other}</a>" in r)

    return html.unescape(re.sub(r"<[^>]+>", " ", row))


def test_the_columns_tab_fk_label_reads_no_match(adversarial_print: AdversarialPrint) -> None:
    columns = {c["name"]: c for c in _page(adversarial_print, EMPTY_JOIN_TABLE)["columns"]}
    target = f"{EMPTY_JOIN_TARGET}.{EMPTY_JOIN_TARGET_COLUMN}"

    assert f"FK: {target} (inferred, no match)" in columns[EMPTY_JOIN_COLUMN]["notes"]


def test_the_values_bars_rank_the_spelling_group_first(adversarial_print: AdversarialPrint) -> None:
    statistics = _statistics(adversarial_print, SPELLING_GROUP_TABLE)
    assert statistics is not None

    values = view.values_view(statistics["columns"][SPELLING_GROUP_COLUMN])

    assert values is not None
    assert [(b["value"], b["count"]) for b in values["bars"]] == [
        (SPELLING_GROUP[0], 55),
        (OUTRANKED_VALUE, 45),
    ]
