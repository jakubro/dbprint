"""`dbprint context --format json`: the statistics object is the file's, and the derived fields.

A derived field is asserted where the command adds it.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import yaml
from click.testing import CliRunner

from dbprint.cli.main import main
from tests.fixtures.adversarial import (
    COHORTS,
    CONNECTION_NOTES,
    DECLARED_MISSING_KIND,
    DECLARED_MISSING_TABLE,
    DOCUMENTED_COLUMN,
    DOCUMENTED_TABLE,
    EMPTY_COLUMNS_TABLE,
    EMPTY_JOIN_COMPARED,
    EMPTY_JOIN_TABLE,
    EMPTY_JOIN_TARGET,
    EXTREME_TABLE,
    HUMAN_EDGE_COLUMN,
    HUMAN_EDGE_NOTE,
    HUMAN_EDGE_TARGET,
    HUMAN_EDGE_TARGET_COLUMN,
    NEVER_DECLARED_KIND,
    OUTRANKED_VALUE,
    OUTSIDE_PRINT_SENTINEL,
    OUTSIDE_PRINT_TABLE,
    REJECTED_FIELD_COLUMN,
    REJECTED_FIELD_NOTE,
    REJECTED_FIELD_TABLE,
    ROWLESS_NOTE,
    ROWLESS_NOTE_COLUMN,
    ROWLESS_NOTE_TABLE,
    ROWLESS_NOTE_VALUE,
    SCOPED_TABLE,
    SEVERAL_EDGES_COLUMN,
    SEVERAL_EDGES_TABLE,
    SPELLED_COLUMN,
    SPELLED_NAME,
    SPELLED_TABLE,
    SPELLING_GROUP,
    SPELLING_GROUP_COLUMN,
    SPELLING_GROUP_TABLE,
    UNDOCUMENTED_COLUMN,
    UNSHOWN_NOTE,
    UNSHOWN_NOTE_COLUMN,
    UNSHOWN_NOTE_TABLE,
    UNSHOWN_NOTE_VALUE,
    VOID_VERDICT_NOTE,
    AdversarialPrint,
)


def _payload(adversarial_print: AdversarialPrint, table: str) -> dict:
    """The full structured object `dbprint context --format json` returns for `table`."""

    runner = CliRunner()
    old_cwd = Path.cwd()
    os.chdir(adversarial_print.conn.output.parent)

    try:
        result = runner.invoke(main, ["context", table, "--format", "json"])
    finally:
        os.chdir(old_cwd)

    assert result.exit_code == 0, result.output

    return json.loads(result.output)


def _statistics(adversarial_print: AdversarialPrint, table: str) -> dict:
    """The `statistics` object `dbprint context --format json` returns for `table`."""

    return _payload(adversarial_print, table)["statistics"]


def test_declared_missing_artifact_is_named_not_conflated_with_never_declared(
    adversarial_print: AdversarialPrint,
) -> None:
    payload = _payload(adversarial_print, DECLARED_MISSING_TABLE)

    assert payload.get("_missing") == [DECLARED_MISSING_KIND]
    assert NEVER_DECLARED_KIND not in payload.get("_missing", [])


def test_the_statistics_object_is_statistics_yaml_less_each_columns_sketch(
    adversarial_print: AdversarialPrint,
) -> None:
    for table in (SCOPED_TABLE, EXTREME_TABLE, EMPTY_COLUMNS_TABLE):
        on_disk = yaml.safe_load(
            (
                adversarial_print.print_root / table.replace(".", "/") / "statistics.yaml"
            ).read_text(),
        )

        for column in on_disk.get("columns", {}).values():
            column.pop("sketch", None)

        assert _statistics(adversarial_print, table) == on_disk, table


def test_a_scoped_table_carries_its_population_beside_the_statistics(
    adversarial_print: AdversarialPrint,
) -> None:
    payload = _payload(adversarial_print, SCOPED_TABLE)

    assert payload["scope"]["rows_scanned"] == 250
    assert payload["scope"]["sample"] == 0.25  # noqa: RUF069 - the expected value is an exact literal
    assert payload["row_count"] == 1000


def test_an_unscoped_payload_carries_no_scope(adversarial_print: AdversarialPrint) -> None:
    assert "scope" not in _payload(adversarial_print, "public.cultivar")


def test_a_columns_edges_are_carried_less_the_rejected_one(
    adversarial_print: AdversarialPrint,
) -> None:
    payload = _payload(adversarial_print, SEVERAL_EDGES_TABLE)
    targets = [
        e["target_table"]
        for e in payload["relationships"]["refers_to"]
        if e["column"] == [SEVERAL_EDGES_COLUMN]
    ]

    assert sorted(targets) == ["public.cultivar", "public.wide_lookup"]
    assert VOID_VERDICT_NOTE not in json.dumps(payload["relationships"])


def test_a_human_authored_edge_reaches_both_tables_tagged_annotated(
    adversarial_print: AdversarialPrint,
) -> None:
    source = _payload(adversarial_print, SEVERAL_EDGES_TABLE)["relationships"]["refers_to"]
    target = _payload(adversarial_print, HUMAN_EDGE_TARGET)["relationships"]["referenced_by"]

    assert {
        "column": [HUMAN_EDGE_COLUMN],
        "target_table": HUMAN_EDGE_TARGET,
        "target_column": [HUMAN_EDGE_TARGET_COLUMN],
        "detection": "annotated",
        "note": HUMAN_EDGE_NOTE,
    } in source
    assert [e["detection"] for e in target if e["referencer_table"] == SEVERAL_EDGES_TABLE] == [
        "annotated",
    ]


def test_connection_notes_reach_a_single_table_reader(adversarial_print: AdversarialPrint) -> None:
    assert _payload(adversarial_print, SEVERAL_EDGES_TABLE)["connection_notes"] == CONNECTION_NOTES


def test_an_entry_outside_the_print_reads_as_absent(adversarial_print: AdversarialPrint) -> None:
    runner = CliRunner()
    old_cwd = Path.cwd()
    os.chdir(adversarial_print.conn.output.parent)

    try:
        result = runner.invoke(main, ["context", OUTSIDE_PRINT_TABLE, "--format", "json"])
    finally:
        os.chdir(old_cwd)

    assert result.exit_code != 0
    assert OUTSIDE_PRINT_SENTINEL not in result.output


def test_a_rejected_inferred_field_is_left_out(adversarial_print: AdversarialPrint) -> None:
    payload = _payload(adversarial_print, REJECTED_FIELD_TABLE)
    column = payload["statistics"]["columns"][REJECTED_FIELD_COLUMN]

    assert "candidate_key" not in (column.get("inferred") or {})
    assert payload["annotations"][REJECTED_FIELD_COLUMN] == {"note": REJECTED_FIELD_NOTE}


def test_a_note_on_an_unshown_value_is_carried_under_value_notes(
    adversarial_print: AdversarialPrint,
) -> None:
    runner = CliRunner()
    old_cwd = Path.cwd()
    os.chdir(adversarial_print.conn.output.parent)

    try:
        args = ["context", UNSHOWN_NOTE_TABLE, "--purpose", "query", "--format", "json"]
        result = runner.invoke(main, args)
    finally:
        os.chdir(old_cwd)

    assert result.exit_code == 0, result.output

    payload = json.loads(result.output)
    shown = [entry["value"] for entry in payload["values"][UNSHOWN_NOTE_COLUMN]["entries"]]

    assert {"value": UNSHOWN_NOTE_VALUE, "note": UNSHOWN_NOTE} in payload["value_notes"][
        UNSHOWN_NOTE_COLUMN
    ]
    assert shown == [value for value, _ in COHORTS[:5]]
    assert UNSHOWN_NOTE_VALUE not in shown


def test_a_note_on_a_column_with_no_values_block_is_carried_under_value_notes(
    adversarial_print: AdversarialPrint,
) -> None:
    payload = _query_payload(adversarial_print, ROWLESS_NOTE_TABLE)

    assert ROWLESS_NOTE_COLUMN not in payload["values"]
    assert {"value": ROWLESS_NOTE_VALUE, "note": ROWLESS_NOTE} in payload["value_notes"][
        ROWLESS_NOTE_COLUMN
    ]


def test_a_columns_spelling_is_carried_under_physical_names(
    adversarial_print: AdversarialPrint,
) -> None:
    runner = CliRunner()
    old_cwd = Path.cwd()
    os.chdir(adversarial_print.conn.output.parent)

    try:
        args = ["context", SPELLED_TABLE, "--purpose", "query", "--format", "json"]
        result = runner.invoke(main, args)
    finally:
        os.chdir(old_cwd)

    assert result.exit_code == 0, result.output

    payload = json.loads(result.output)

    assert payload["physical_names"] == {SPELLED_TABLE: {SPELLED_COLUMN: SPELLED_NAME}}
    assert SPELLED_COLUMN in payload["values"]


def _query_payload(adversarial_print: AdversarialPrint, table: str) -> dict:
    runner = CliRunner()
    old_cwd = Path.cwd()
    os.chdir(adversarial_print.conn.output.parent)

    try:
        result = runner.invoke(main, ["context", table, "--purpose", "query", "--format", "json"])
    finally:
        os.chdir(old_cwd)

    assert result.exit_code == 0, result.output

    return json.loads(result.output)


def test_a_coded_column_a_code_span_documents_reads_as_documented(
    adversarial_print: AdversarialPrint,
) -> None:
    values = _query_payload(adversarial_print, DOCUMENTED_TABLE)["values"]

    assert "meanings_documented" not in values[DOCUMENTED_COLUMN]
    assert values[UNDOCUMENTED_COLUMN]["meanings_documented"] is False


def test_a_join_measured_empty_carries_no_match_on_both_tables(
    adversarial_print: AdversarialPrint,
) -> None:
    outgoing = _query_payload(adversarial_print, EMPTY_JOIN_TABLE)["joins"]["refers_to"]
    incoming = _query_payload(adversarial_print, EMPTY_JOIN_TARGET)["joins"]["referenced_by"]
    profile = _payload(adversarial_print, EMPTY_JOIN_TABLE)["relationships"]["refers_to"]
    edge = next(e for e in profile if e["target_table"] == EMPTY_JOIN_TARGET)

    assert next(e for e in outgoing if e["target_table"] == EMPTY_JOIN_TARGET)["no_match"] is True
    assert (
        next(e for e in incoming if e["referencer_table"] == EMPTY_JOIN_TABLE)["no_match"] is True
    )
    assert edge["observed"]["containment"] == 0
    assert edge["observed"]["answerable_count"] == EMPTY_JOIN_COMPARED


def test_a_spelling_group_lists_its_spellings_first(adversarial_print: AdversarialPrint) -> None:
    values = _query_payload(adversarial_print, SPELLING_GROUP_TABLE)["values"]
    entries = values[SPELLING_GROUP_COLUMN]["entries"]

    assert [e["value"] for e in entries] == [*SPELLING_GROUP, OUTRANKED_VALUE]
