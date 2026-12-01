"""The two array-entry annotation schemas must match what scripts/gen_annotation_schemas.py
derives from the producer schemas they layer over (SPEC 2.7.1 grain, 2.7.2 refers_to).
"""

from __future__ import annotations

import json

from tests._scripts import load_script


gen = load_script("gen_annotation_schemas")


class TestGoldenReference:
    def test_statistics_annotations_schema_matches_derivation(self) -> None:
        committed = json.loads(gen.STATISTICS_ANNOTATIONS_PATH.read_text())
        assert committed == gen.build_statistics_annotations(), (
            "statistics_annotations.schema.json is out of date. Run `just docs` and commit."
        )

    def test_relationships_annotations_schema_matches_derivation(self) -> None:
        committed = json.loads(gen.RELATIONSHIPS_ANNOTATIONS_PATH.read_text())
        assert committed == gen.build_relationships_annotations(), (
            "relationships_annotations.schema.json is out of date. Run `just docs` and commit."
        )
