"""Source expressions each adapter builds for a narrowed read (SPEC 2.2.8).

A scope carries a predicate or a fraction, never both, so each adapter has exactly two
shapes; where the fraction may bind differs per dialect, hence no shared query builder.
"""

from __future__ import annotations

import pytest

from dbprint.adapters import TableScope
from dbprint.adapters.base import seed_from_fqn
from dbprint.adapters.statements import scoped_estimate


class TestSeededSample:
    """Every statement in one table's profile reads the same rows, or none do."""

    SEED = 12345

    def test_two_tables_draw_independently(self) -> None:
        left = seed_from_fqn("garden.seedbank.accession", 2**31)
        right = seed_from_fqn("garden.seedbank.germination_trial", 2**31)

        assert left != right

    @pytest.mark.parametrize("modulus", [2**31])
    def test_the_seed_lands_inside_the_engines_accepted_range(self, modulus: int) -> None:
        """A value outside it is truncated or rejected, depending on the vendor."""

        seed = seed_from_fqn("garden.seedbank.accession", modulus)

        assert 0 <= seed < modulus


class TestTheTwoNarrowingsAreExclusive:
    """SPEC 2.2.8: a table is narrowed by a predicate or by a fraction, never both."""

    def test_a_scope_carrying_both_is_refused(self) -> None:
        with pytest.raises(ValueError, match="never both"):
            TableScope(sample=0.1, filter="a > 1")


class TestLooksLikePathEstimate:
    """The path decision reads the scoped size, not the table's."""

    @pytest.mark.parametrize(
        ("estimate", "scope", "scoped"),
        [
            (1_000_000, TableScope(sample=0.001), 1_000.0),
            (1_000_000, TableScope(filter="a > 1"), 1_000_000.0),
            (1_000_000, None, 1_000_000.0),
        ],
        ids=["a-sample-scales-it", "a-filter-leaves-it-alone", "an-unscoped-read-keeps-the-table"],
    )
    def test_the_path_decision_reads_the_scoped_size_not_the_tables(
        self,
        estimate: int,
        scope: TableScope | None,
        scoped: float,
    ) -> None:
        """A fraction is arithmetic; nothing here estimates a predicate's selectivity."""

        assert scoped_estimate(estimate, scope) == scoped

    def test_no_catalog_estimate_routes_to_the_direct_read(self) -> None:
        assert scoped_estimate(None, TableScope(sample=0.5)) < 0
