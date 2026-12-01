"""Error constructors per MCP.md 8: each carries its JSON-RPC code and names its subject."""

from __future__ import annotations

import pytest

from dbprint.mcp import errors


@pytest.mark.parametrize(
    ("error", "code", "subjects"),
    [
        (errors.unknown_table("foo", "primary"), -32602, ["foo", "primary"]),
        (errors.unprofiled_table("arboretum.seedbank.extra"), -32602, ["arboretum.seedbank.extra"]),
        (errors.unknown_connection("zzz", ["a", "b"]), -32602, ["zzz", "a", "b"]),
        (errors.no_default_connection(["a", "b"], served=False), -32602, ["Configured", "a", "b"]),
        (errors.no_default_connection(["a", "b"], served=True), -32602, ["Served", "a", "b"]),
        (
            errors.missing_optional_artifact("description.md", "s.t"),
            -32602,
            ["description.md", "s.t"],
        ),
        (
            errors.manifest_references_missing_file("statistics.yaml", "/p/statistics.yaml"),
            -32603,
            ["statistics.yaml", "/p/statistics.yaml"],
        ),
        (errors.no_diff_available("/p/diff.yaml"), -32603, ["/p/diff.yaml"]),
        (errors.no_reading_guide_available("/p/reading.md"), -32603, ["/p/reading.md"]),
        (errors.unknown_tool("nope", ["a", "b"]), -32601, ["nope", "a", "b"]),
    ],
)
def test_an_error_has_its_code_and_names_its_subject(
    error: errors.McpError,
    code: int,
    subjects: list[str],
) -> None:
    assert error.code == code
    assert all(subject in error.detail for subject in subjects)
