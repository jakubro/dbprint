"""docs/MCP.md's per-tool inputSchema blocks are generated from TOOL_DEFINITIONS.

Golden: the committed file must equal a fresh build, so schema and doc cannot drift.
"""

from __future__ import annotations

from tests._scripts import load_script


gen = load_script("gen_mcp_docs")


def test_committed_doc_matches_a_fresh_build() -> None:
    assert gen.DOCS_PATH.read_text() == gen.build_document()
