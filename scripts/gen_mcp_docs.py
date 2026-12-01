"""Regenerate docs/MCP.md's per-tool inputSchema blocks and error examples from the code.

The fenced json {"name": ..., "inputSchema": ...} block under each `### 4.N` heading, and the detail
example of each section 8 row a `dbprint.mcp.errors` constructor produces, are generated; the
surrounding prose and each row's trigger stay hand-written. Run via `just docs`; golden-tested by
tests/mcp/test_docs.py so the code and the doc cannot silently diverge.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from dbprint.mcp import errors
from dbprint.mcp.tools import TOOL_DEFINITIONS, ToolDef


DOCS_PATH = Path(__file__).resolve().parents[1] / "docs" / "MCP.md"

# Matches one tool's fenced json block: ```json\n{ ... "name": "<tool>" ... }\n```
_BLOCK_RE = re.compile(r"```json\n(\{.*?\n\})\n```", re.DOTALL)


def render_tool_block(tool: ToolDef) -> str:
    """The fenced ```json block for one tool - name + inputSchema, nothing else."""

    schema = tool.input_schema
    inner: list[str] = [f'    "type": {json.dumps(schema["type"])}']

    if "additionalProperties" in schema:
        inner.append(f'    "additionalProperties": {json.dumps(schema["additionalProperties"])}')

    properties = schema.get("properties")

    if properties:
        prop_lines = [
            f'      "{name}": {_render_compact(value)}' for name, value in properties.items()
        ]
        inner.append('    "properties": {\n' + ",\n".join(prop_lines) + "\n    }")

    if "required" in schema:
        inner.append(f'    "required": {_render_compact(schema["required"])}')

    schema_body = ",\n".join(inner)
    body = f'{{\n  "name": {json.dumps(tool.name)},\n  "inputSchema": {{\n{schema_body}\n  }}\n}}'

    return f"```json\n{body}\n```"


def _render_compact(value: object) -> str:
    """Single-line JSON for one property value or a `required` array, space-padded."""

    if isinstance(value, dict):
        parts = [f"{json.dumps(k)}: {_render_compact(v)}" for k, v in value.items()]

        return "{ " + ", ".join(parts) + " }"

    if isinstance(value, list):
        return "[" + ", ".join(_render_compact(v) for v in value) + "]"

    return json.dumps(value)


_PROFILED_TABLE = "arboretum.seedbank.extra"

# Section 8 row trigger (its opening words) -> the constructor call whose detail the row quotes.
_ERROR_EXAMPLES = {
    "Reading an absent optional file": lambda: errors.missing_optional_artifact(
        "description.md",
        "arboretum.seedbank.accession",
    ),
    "Reading a resource for an unconfigured connection": lambda: errors.unknown_connection(
        "bar",
        ["a", "b", "c"],
    ),
    "Reading a resource for a connection configured": lambda: errors.unserved_connection(
        "staging",
        ["arboretum"],
    ),
    "Reading a resource for an unknown table": lambda: errors.unknown_table("foo", "bar"),
    "Reading a resource for a table the last run": lambda: errors.unprofiled_table(
        _PROFILED_TABLE,
    ),
    "Reading a kind the manifest never declares": lambda: errors.undeclared_artifact_kind(
        "relationships",
        "arboretum.seedbank.v",
    ),
    "Manifest references a file that is absent": lambda: errors.manifest_references_missing_file(
        "statistics.yaml",
        "<path>",
    ),
    "Manifest parses as YAML but is not the shape": lambda: errors.malformed_manifest(
        "<path>",
        "<reason the shape is wrong>",
    ),
    "YAML parse error in a print file": lambda: errors.yaml_parse_error("<path>", "<message>"),
    "Reading `diff` with no committed diff": lambda: errors.no_diff_available("<path>"),
    "Reading `reading` with no reading.md": lambda: errors.no_reading_guide_available("<path>"),
    "Resource requested with malformed URI": lambda: errors.malformed_uri("foo"),
    "`page` outside the resource's pages": lambda: errors.page_out_of_range(
        "dbprint://a/manifest?page=9",
        3,
    ),
    "A page past the first without `version`": lambda: errors.missing_page_version(
        "dbprint://a/manifest?page=2",
    ),
    "`version` the file has moved past": lambda: errors.stale_page_version(
        "dbprint://a/manifest?page=2&version=0f1e",
    ),
    "`resources/list` cursor over a print": lambda: errors.stale_cursor("resources/list"),
    "Unknown `table`": lambda: errors.unknown_table("foo", "bar"),
    "A `table` the last run could not profile": lambda: errors.unprofiled_table(_PROFILED_TABLE),
    "Unknown `connection`": lambda: errors.unknown_connection("bar", ["a", "b", "c"]),
    "`connection` configured but not served": lambda: errors.unserved_connection(
        "staging",
        ["arboretum"],
    ),
    "`resolve_value` called with a `column`": lambda: errors.unknown_column(
        "rnk",
        "arboretum.seedbank.taxon",
        ["rank", "scientific_name", "taxon_id"],
    ),
    "`resolve_value` on a table whose declared": lambda: errors.manifest_references_missing_file(
        "statistics.yaml",
        "<path>",
    ),
    "`resolve_value` on a table whose `statistics.yaml` or": lambda: errors.yaml_parse_error(
        "<path>",
        "<message>",
    ),
    "No `connection` given when no default exists": lambda: errors.no_default_connection(
        ["a", "b"],
        served=True,
    ),
    "`get_diff` with no committed diff": lambda: errors.no_diff_available("<path>"),
    "`cursor` that no reply issued": lambda: errors.malformed_cursor("x"),
    "`cursor` issued by another tool": lambda: errors.foreign_cursor("list_tables"),
    "`cursor` whose print files changed": lambda: errors.stale_cursor("list_tables"),
}

# The two section 8 tables; the second quotes backtick-bearing examples with padded fences.
_ERROR_TABLES = ("### 8.1 ", "### 8.2 ")
_ROW_RE = re.compile(r"^\| (?P<trigger>.*?) \| (?P<middle>.*?)(?P<example>`+ ?\".*?\" ?`+) \|$")


def render_error_example(detail: str, *, spaced: bool) -> str:
    """The detail as a quoted code span, fenced by double backticks when it holds one."""

    quoted = json.dumps(detail, ensure_ascii=False)[1:-1].replace('\\"', '"')

    if "`" not in detail:
        return f'`"{quoted}"`'

    return f'`` "{quoted}" ``' if spaced else f'``"{quoted}"``'


def render_error_rows(text: str) -> str:
    """Replace the detail example of every section 8 row a constructor in `errors` produces."""

    out = []
    section = ""

    for line in text.split("\n"):
        if line.startswith("### "):
            section = line

        match = _ROW_RE.match(line) if section.startswith(_ERROR_TABLES) else None

        if match:
            trigger = match.group("trigger")
            build = next(
                (call for key, call in _ERROR_EXAMPLES.items() if trigger.startswith(key)),
                None,
            )

            if build is not None:
                spaced = section.startswith(_ERROR_TABLES[1])
                example = render_error_example(build().detail, spaced=spaced)
                line = f"| {trigger} | {match.group('middle')}{example} |"

        out.append(line)

    return "\n".join(out)


def build_document() -> str:
    """Return docs/MCP.md's full text with every tool's inputSchema block regenerated.

    Raises `ValueError` for a tool in `TOOL_DEFINITIONS` that the document carries no block for.
    """

    text = DOCS_PATH.read_text()
    by_name = {t.name: t for t in TOOL_DEFINITIONS}
    matches = list(_BLOCK_RE.finditer(text))
    out = []
    cursor = 0
    rendered: set[str] = set()

    for match in matches:
        try:
            parsed = json.loads(match.group(1))
        except json.JSONDecodeError:
            continue

        tool = by_name.get(parsed.get("name") if isinstance(parsed, dict) else None)

        if tool is None:
            continue

        out.extend((text[cursor : match.start()], render_tool_block(tool)))
        cursor = match.end()
        rendered.add(tool.name)

    if missing := sorted(set(by_name) - rendered):
        raise ValueError(f"docs/MCP.md carries no inputSchema block for: {missing}")

    out.append(text[cursor:])

    return render_error_rows("".join(out))


def write_document() -> None:
    """Regenerate and write docs/MCP.md in place."""

    DOCS_PATH.write_text(build_document())


if __name__ == "__main__":
    write_document()
    print(f"wrote {DOCS_PATH}")
