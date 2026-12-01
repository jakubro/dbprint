"""The one committed print that carries `unmeasured`, and the gate holding it to the producer.

Both shipped examples come from healthy runs, so no `statistics.yaml` on disk shows the marker.
"""

from __future__ import annotations

from pathlib import Path

from dbprint.conformance import validate_print
from tests.conftest import normalize_print_tree
from tests.fixtures import unmeasured_print


COMMITTED = unmeasured_print.COMMITTED / unmeasured_print.CONNECTION


class TestTheCommittedPrintIsWhatTheProducerWrites:
    def test_it_matches_a_fresh_build(self, tmp_path: Path) -> None:
        """Regenerate with `python -m tests.fixtures.unmeasured_print` when this fails."""

        fresh = unmeasured_print.build(tmp_path)

        assert normalize_print_tree(COMMITTED) == normalize_print_tree(fresh)

    def test_it_validates_through_both_conformance_layers(self) -> None:
        """`validate_print` runs the JSON Schemas and the semantic checks over one tree."""

        assert validate_print(COMMITTED) == []
