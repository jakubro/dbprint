"""docs/reference/conformance.md is the committed render of SPEC 6.3."""

from __future__ import annotations

from tests._scripts import load_script


gen = load_script("gen_conformance_index")


def test_committed_index_matches_a_fresh_render() -> None:
    committed = gen.DOCS_PATH.read_text()

    assert committed == gen.build_document(), (
        "docs/reference/conformance.md is out of date with SPEC 6.3. "
        "Run `just docs` and commit the result."
    )
