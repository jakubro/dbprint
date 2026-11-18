"""The shipped consumer guide is generated, not hand-written (SPEC 1.2.1).

Golden-tests the shipped copy against a fresh run of the generator, since a hand-edited copy
drifts from SPEC invisibly. The example skill is hand-written and pinned separately, by
tests/test_skill_claims_agreement.py.
"""

from __future__ import annotations

from tests._scripts import REPO_ROOT, load_script


GUIDE_PATH = REPO_ROOT / "src/dbprint/engine/reading_guide.md"

gen = load_script("gen_reading_guide")


def test_the_shipped_package_copy_matches_the_generator() -> None:
    assert GUIDE_PATH.read_text() == gen.build_document()
