"""docs/reference/statistics-matrix.md must agree with `spec/statistics_matrix.py` cell for
cell - a comparison against the module, never a restatement that can silently drift.
"""

from __future__ import annotations

from tests._scripts import load_script


gen = load_script("gen_statistics_matrix")


def test_committed_page_matches_a_fresh_render() -> None:
    committed = gen.DOCS_PATH.read_text()

    assert committed == gen.build_document(), (
        "docs/reference/statistics-matrix.md is out of date with spec/statistics_matrix.py. "
        "Run `just docs` and commit the result."
    )
