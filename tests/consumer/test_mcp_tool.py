"""MCP tool channel (`dispatch`): replies equal `dbprint context`'s, and what only a tool does.

In-process dispatch, not wire framing, which tests/mcp/test_server.py owns.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from click.testing import CliRunner

from dbprint.cli.main import main
from dbprint.mcp import McpError, ServedConnections, dispatch
from tests import _mcp_pages
from tests.fixtures.adversarial import (
    OUTSIDE_PRINT_SENTINEL,
    OUTSIDE_PRINT_TABLE,
    REDACTED_COLUMN,
    REJECTED_FIELD_COLUMN,
    REJECTED_FIELD_TABLE,
    SCOPED_COMPLETE_LIST_COLUMN,
    SCOPED_KEY_COLUMN,
    SCOPED_PART_COLUMN,
    SCOPED_PART_PATH,
    SCOPED_TABLE,
    SPELLED_COLUMN,
    SPELLED_NAME,
    SPELLED_TABLE,
    UNREADABLE_PROFILED_TABLE,
    AdversarialPrint,
)


def _state(adversarial_print: AdversarialPrint) -> ServedConnections:
    return ServedConnections(
        served={adversarial_print.conn.name: adversarial_print.conn},
        default=adversarial_print.conn.name,
    )


def _dict_result(adversarial_print: AdversarialPrint, name: str, arguments: dict) -> dict:
    """Dict-returning `dispatch`; md `get_table_context` is the only string (MCP.md 4.1)."""

    result = dispatch(_state(adversarial_print), name, arguments)
    assert isinstance(result, dict)

    return result


def _statistics(adversarial_print: AdversarialPrint, table: str) -> dict:
    arguments = {"table": table, "format": "json"}

    return _mcp_pages.merged(
        _mcp_pages.pages(_state(adversarial_print), "get_table_context", arguments),
    )["statistics"]


def _diff(adversarial_print: AdversarialPrint) -> dict:
    return _dict_result(adversarial_print, "get_diff", {})


def _md(adversarial_print: AdversarialPrint, table: str) -> str:
    arguments = {"table": table, "format": "md"}

    return _mcp_pages.joined(
        _mcp_pages.pages(_state(adversarial_print), "get_table_context", arguments),
    )


def test_resolve_value_refuses_a_redacted_column(adversarial_print: AdversarialPrint) -> None:
    """The lookup reads the same value list; a redacted one has no literal to resolve against."""

    result = _dict_result(
        adversarial_print,
        "resolve_value",
        {"table": SCOPED_TABLE, "column": REDACTED_COLUMN, "text": "a@example.com"},
    )

    assert (result["match"], result["exhaustive"]) == ("unavailable", False)
    assert "redacted" in result["reason"]
    assert (result["scope"]["rows_scanned"], result["row_count"]) == (250, 1000)
    assert "domain" not in result
    assert "a@example.com" not in repr({k: v for k, v in result.items() if k != "text"})


def test_scoped_complete_list_resolves_as_the_scanned_domain(
    adversarial_print: AdversarialPrint,
) -> None:
    reply = _dict_result(
        adversarial_print,
        "resolve_value",
        {"table": SCOPED_TABLE, "column": SCOPED_COMPLETE_LIST_COLUMN, "text": "abandoned"},
    )

    assert reply["match"] == "none"
    assert reply["exhaustive"] is False
    assert reply["scope"]["rows_scanned"] == 250
    assert "the list is the whole domain over the rows scanned" in reply["sample_caveat"]


def test_a_scoped_stored_phrase_resolves_over_the_scanned_domain(
    adversarial_print: AdversarialPrint,
) -> None:
    reply = _dict_result(
        adversarial_print,
        "resolve_value",
        {"table": SCOPED_TABLE, "column": SCOPED_COMPLETE_LIST_COLUMN, "text": "SOWN"},
    )

    assert (reply["match"], reply["exhaustive"]) == ("stored", False)
    assert [s["value"] for s in reply["spellings"]] == ["sown"]
    assert (reply["scope"]["rows_scanned"], reply["row_count"]) == (250, 1000)
    assert "the list is the whole domain over the rows scanned" in reply["sample_caveat"]


def test_scoped_candidate_key_match_carries_the_scope(adversarial_print: AdversarialPrint) -> None:
    matches = _dict_result(adversarial_print, "search_columns", {"candidate_key": True})["matches"]
    key = next(m for m in matches if (m["table"], m["column"]) == (SCOPED_TABLE, SCOPED_KEY_COLUMN))

    assert key["scope"]["sample"] == 0.25  # noqa: RUF069 - the expected value is an exact literal
    assert "candidate key over the rows scanned" in _md(adversarial_print, SCOPED_TABLE)


@pytest.mark.parametrize("fmt", ["md", "json"])
def test_the_tool_serves_what_the_context_command_prints(
    adversarial_print: AdversarialPrint,
    fmt: str,
) -> None:
    runner = CliRunner()
    old_cwd = Path.cwd()
    os.chdir(adversarial_print.conn.output.parent)

    try:
        result = runner.invoke(main, ["context", SCOPED_TABLE, "--format", fmt])
    finally:
        os.chdir(old_cwd)

    arguments = {"table": SCOPED_TABLE, "format": fmt}
    pages = _mcp_pages.pages(_state(adversarial_print), "get_table_context", arguments)

    assert result.exit_code == 0, result.output

    if fmt == "md":
        assert [page + "\n" for page in pages] == [result.output]
    else:
        assert _mcp_pages.merged(pages) == json.loads(result.output)


def test_an_unreadable_profiled_at_reads_as_dormant(adversarial_print: AdversarialPrint) -> None:
    tables = _dict_result(adversarial_print, "list_tables", {"detail": True})["tables"]
    [entry] = [t for t in tables if t["table"] == UNREADABLE_PROFILED_TABLE]

    assert (entry["freshness"], entry["age_days"]) == ("dormant", None)


def test_scoped_part_list_resolves_as_the_scanned_domain(
    adversarial_print: AdversarialPrint,
) -> None:
    reply = _dict_result(
        adversarial_print,
        "resolve_value",
        {
            "table": SCOPED_TABLE,
            "column": SCOPED_PART_COLUMN,
            "part": SCOPED_PART_PATH,
            "text": "abandoned",
        },
    )

    assert reply["match"] == "none"
    assert reply["exhaustive"] is False
    assert (reply["scope"]["rows_scanned"], reply["row_count"]) == (250, 1000)
    assert "the list is the whole domain over the rows scanned" in reply["sample_caveat"]


def test_scoped_part_match_carries_the_scope(adversarial_print: AdversarialPrint) -> None:
    matches = _dict_result(
        adversarial_print,
        "search_columns",
        {"pattern": SCOPED_PART_COLUMN + SCOPED_PART_PATH},
    )["matches"]
    part = next(
        m for m in matches if (m["table"], m.get("part")) == (SCOPED_TABLE, SCOPED_PART_PATH)
    )

    assert part["scope"]["rows_scanned"] == 250
    assert part["rows_scanned"] == 250


def test_an_entry_outside_the_print_reads_as_absent(adversarial_print: AdversarialPrint) -> None:
    with pytest.raises(McpError) as caught:
        dispatch(_state(adversarial_print), "get_table_context", {"table": OUTSIDE_PRINT_TABLE})

    assert OUTSIDE_PRINT_SENTINEL not in caught.value.detail
    listed = _dict_result(adversarial_print, "list_tables", {})

    assert OUTSIDE_PRINT_SENTINEL not in str(listed)
    assert OUTSIDE_PRINT_TABLE not in str(listed)


def test_a_rejected_inferred_field_is_left_out(adversarial_print: AdversarialPrint) -> None:
    arguments = {"candidate_key": True, "pattern": REJECTED_FIELD_COLUMN}
    unique = _dict_result(adversarial_print, "search_columns", arguments)["matches"]
    column = _statistics(adversarial_print, REJECTED_FIELD_TABLE)["columns"][REJECTED_FIELD_COLUMN]

    assert REJECTED_FIELD_TABLE not in [m["table"] for m in unique]
    assert "candidate_key" not in (column.get("inferred") or {})
    assert (
        "candidate key"
        not in _md(adversarial_print, REJECTED_FIELD_TABLE)
        .split(
            f"| {REJECTED_FIELD_COLUMN} |",
            1,
        )[1]
        .splitlines()[0]
    )


def test_a_column_is_named_and_resolved_by_its_database_spelling(
    adversarial_print: AdversarialPrint,
) -> None:
    state = _state(adversarial_print)
    arguments = {"table": SPELLED_TABLE, "purpose": "query"}
    md = _mcp_pages.joined(_mcp_pages.pages(state, "get_table_context", arguments))
    payload = _mcp_pages.merged(
        _mcp_pages.pages(state, "get_table_context", arguments | {"format": "json"}),
    )
    resolved = _dict_result(
        adversarial_print,
        "resolve_value",
        {"table": SPELLED_TABLE, "column": SPELLED_NAME, "text": "x"},
    )

    assert f"| {SPELLED_NAME} | " in md
    assert f"| {SPELLED_COLUMN} | " not in md
    assert payload["physical_names"] == {SPELLED_TABLE: {SPELLED_COLUMN: SPELLED_NAME}}
    assert (resolved["column"], resolved["match"]) == (SPELLED_COLUMN, "stored")


def _pages(adversarial_print: AdversarialPrint, table: str, **arguments: str) -> tuple[str, dict]:
    state = _state(adversarial_print)
    query = {"table": table, **arguments}
    md = _mcp_pages.joined(_mcp_pages.pages(state, "get_table_context", query))
    payload = _mcp_pages.merged(
        _mcp_pages.pages(state, "get_table_context", query | {"format": "json"}),
    )

    return md, payload


def _md_row(text: str, column: str) -> str:
    return next(line for line in text.splitlines() if line.startswith(f"| {column} |"))
