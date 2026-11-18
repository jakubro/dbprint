"""The naming rule for inferred foreign keys, a pure function over a catalog inventory -
`TestValueDerivedEdges` covers the second kind, proposing from measured value containment.
"""

from __future__ import annotations

import random

import pytest
from hypothesis import given
from hypothesis import strategies as st

from dbprint.adapters.base import ColumnMeta, ForeignKeyMeta, TableType, UniqueKeyMeta
from dbprint.engine.inference import (
    SketchCandidate,
    TableInventory,
    can_be_target,
    infer_foreign_keys,
    infer_value_derived_edges,
)
from dbprint.spec.sketch import K as SKETCH_K
from dbprint.spec.sketch import (
    answerable_count,
    answerable_subset_containment,
    estimate_intersection,
)


def _col(name: str, sql_type: str = "uuid") -> ColumnMeta:
    return ColumnMeta(name=name, sql_type=sql_type, nullable=True, default=None, ordinal=1)


def _table(
    fqn: str,
    columns: list[ColumnMeta],
    primary: str | None = None,
    unique: tuple[str, ...] = (),
    table_type: TableType = "table",
    keys_known: bool = True,
) -> TableInventory:
    return TableInventory(
        fqn=fqn,
        type=table_type,
        columns=tuple(columns),
        primary_key=primary,
        unique_columns=unique,
        keys_known=keys_known,
    )


def _from_keys(
    fqn: str,
    columns: list[ColumnMeta],
    keys: list[UniqueKeyMeta],
    table_type: TableType = "table",
) -> TableInventory:
    """Build an entry the way the orchestrator does, from declared-key groups."""

    return TableInventory.from_catalog(fqn, table_type, columns, keys)


def _inventory(*tables: TableInventory) -> dict[str, TableInventory]:
    return {t.fqn: t for t in tables}


def _table_edges(inventory: dict[str, TableInventory]) -> dict[str, list[tuple]]:
    """Every table's outgoing edges in a comparable shape: a same-named object that cannot
    be a target must not change what any other table infers.
    """

    return {
        fqn: [
            (edge.column, edge.target_table, edge.target_column)
            for edge in infer_foreign_keys(inv, inventory, [])
        ]
        for fqn, inv in inventory.items()
        if inv.type == "table"
    }


_USER = _table("public.curator", [_col("id"), _col("email", "text")], primary="id")


def _loan(*names: str, sql_type: str = "uuid", fqn: str = "public.specimen_loan") -> TableInventory:
    return _table(fqn, [_col(name, sql_type) for name in names])


def _keyed(fqn: str, sql_type: str = "uuid") -> TableInventory:
    return _table(fqn, [_col("id", sql_type)], primary="id")


_DECLARED_FK = ForeignKeyMeta(
    column=("curator_id",),
    target_table="public.curator",
    target_column=("id",),
    on_delete="CASCADE",
    on_update="NO ACTION",
    constraint_name="specimen_loan_curator_fk",
)
_PAIR = _from_keys(
    "public.pair",
    [_col("a"), _col("b")],
    [UniqueKeyMeta(columns=("a", "b"), primary=True)],
)


@pytest.mark.parametrize(
    ("source", "others", "declared", "targets"),
    [
        pytest.param(
            _loan("curator_id"),
            [_USER],
            [],
            ["public.curator"],
            id="a name-matching pair infers an edge",
        ),
        pytest.param(
            _table("public.curator", [_col("id"), _col("curator_id")], primary="id"),
            [],
            [],
            ["public.curator"],
            id="a self-reference is allowed",
        ),
        pytest.param(
            _from_keys(
                "public.curators",
                [_col("curator_id", "text")],
                [UniqueKeyMeta(columns=("curator_id",), primary=True)],
            ),
            [],
            [],
            [],
            id="a column never references itself",
        ),
        pytest.param(
            _loan("curator_id"),
            [_USER],
            [_DECLARED_FK],
            [],
            id="a declared key is never duplicated",
        ),
        pytest.param(_loan("legacy_id"), [_USER], [], [], id="no such table infers nothing"),
        pytest.param(
            _table("public.log", [_col("event_id")]),
            [_table("public.event", [_col("id")])],
            [],
            [],
            id="a target without a declared key infers nothing",
        ),
        pytest.param(
            _loan("curator_id", sql_type="text"),
            [_USER],
            [],
            [],
            id="an incompatible type infers nothing",
        ),
        pytest.param(
            _table("public.entry", [_col("curator_id", "integer")]),
            [_table("public.curator", [_col("id", "bigint")], primary="id")],
            [],
            ["public.curator"],
            id="integer widths are one family",
        ),
        pytest.param(
            _table("public.entry", [_col("curator_id", "SimpleAggregateFunction(any, UInt64)")]),
            [_keyed("public.curator", "UInt64")],
            [],
            ["public.curator"],
            id="a wrapped type matches the type it holds",
        ),
        pytest.param(
            _table("public.entry", [_col("curator_id", "Nullable(UInt64)")]),
            [_keyed("public.curator", "UInt64")],
            [],
            ["public.curator"],
            id="a nullable type matches the type it holds",
        ),
        pytest.param(
            _table("public.entry", [_col("curator_id", "bigint unsigned")]),
            [_keyed("public.curator", "bigint")],
            [],
            ["public.curator"],
            id="a qualified type matches the type it holds",
        ),
        pytest.param(
            _loan("curator"),
            [_USER],
            [],
            [],
            id="a column without the suffix infers nothing",
        ),
        pytest.param(_loan("_id"), [_USER], [], [], id="a bare suffix names no table"),
        pytest.param(
            _loan("curator_id", fqn="c.specimen_loan"),
            [_keyed("a.curator"), _keyed("b.curator")],
            [],
            [],
            id="an ambiguous stem across namespaces infers nothing",
        ),
        pytest.param(
            _loan("curator_id", fqn="a.specimen_loan"),
            [_keyed("a.curator"), _keyed("b.curator")],
            [],
            ["a.curator"],
            id="the source namespace wins over a foreign one",
        ),
        pytest.param(
            _table("public.child", [_col("pair_id")]),
            [_PAIR],
            [],
            [],
            id="a composite target key is not a target",
        ),
        pytest.param(
            _loan("curator_id", fqn="fixture.specimen_loan"),
            [
                _table("fixture.curator", [_col("id")], table_type="view"),
                _keyed("fixture.curators"),
            ],
            [],
            ["fixture.curators"],
            id="a view does not consume an exact stem match",
        ),
        pytest.param(
            _loan("curator_id", fqn="fixture.specimen_loan"),
            [_keyed("b.curators"), _table("c.curators", [_col("id")], table_type="view")],
            [],
            ["b.curators"],
            id="a view does not make a stem ambiguous",
        ),
        pytest.param(
            _loan("curator_id", fqn="fixture.specimen_loan"),
            [_table("fixture.curators", [_col("id")], primary="id", table_type="view")],
            [],
            [],
            id="a view alone is no target",
        ),
        pytest.param(
            _loan("curator_id", fqn="fixture.specimen_loan"),
            [_table("fixture.curators", [_col("id")], primary="id", table_type="matview")],
            [],
            [],
            id="a matview is no target either",
        ),
        pytest.param(
            _table("fixture.daily_specimen_loan", [_col("curator_id")], table_type="view"),
            [_keyed("fixture.curators")],
            [],
            ["fixture.curators"],
            id="a view still originates an edge",
        ),
        pytest.param(
            _loan("curator_id", fqn="fixture.specimen_loan"),
            [_table("fixture.curator", [_col("id")]), _keyed("fixture.curators")],
            [],
            ["fixture.curators"],
            id="a keyless table does not consume an exact stem match",
        ),
        pytest.param(
            _loan("curator_id", fqn="fixture.specimen_loan"),
            [_keyed("b.curators"), _table("c.curators", [_col("id")])],
            [],
            ["b.curators"],
            id="a keyless table does not make a stem ambiguous",
        ),
        pytest.param(
            _loan("curator_id", fqn="fixture.specimen_loan"),
            [_table("fixture.curators", [_col("id")])],
            [],
            [],
            id="a keyless table alone is no target",
        ),
        pytest.param(
            _loan("curator_id", fqn="fixture.specimen_loan"),
            [
                _from_keys(
                    "fixture.curators",
                    [_col("a"), _col("b")],
                    [UniqueKeyMeta(columns=("a", "b"), primary=True)],
                ),
                _keyed("c.curators"),
            ],
            [],
            ["c.curators"],
            id="a composite-only primary key is invisible, not a dead end",
        ),
        pytest.param(
            _loan("curator_id", fqn="fixture.specimen_loan"),
            [
                _table(
                    "fixture.curators",
                    [_col("id"), _col("email", "text")],
                    unique=("id", "email"),
                ),
                _keyed("c.curators"),
            ],
            [],
            ["c.curators"],
            id="several uniques and no primary key is invisible, not a dead end",
        ),
        pytest.param(
            _loan("curator_id", fqn="fixture.specimen_loan"),
            [_table("fixture.curator", [_col("id")], keys_known=False), _keyed("fixture.curators")],
            [],
            [],
            id="a failed key read suppresses an edge without redirecting it",
        ),
        pytest.param(
            _loan("curator_id", fqn="fixture.specimen_loan"),
            [_table("fixture.curator", [_col("id")], keys_known=False)],
            [],
            [],
            id="a failed key read alone behaves like a keyless table",
        ),
        pytest.param(
            _loan("curator_id", fqn="fixture.specimen_loan"),
            [_table("c.curators", [_col("id")], keys_known=False), _keyed("b.curators")],
            [],
            [],
            id="a failed key read still counts toward ambiguity",
        ),
        pytest.param(
            _table("public.sample", [_col("plot_id")]),
            [_keyed("public.plots")],
            [],
            ["public.plots"],
            id="a singular stem reaches a plural table",
        ),
        pytest.param(
            _table("public.record", [_col("curator_id")]),
            [_keyed("public.curator"), _keyed("public.curators")],
            [],
            ["public.curator"],
            id="an exact match wins over a plural one",
        ),
        *[
            pytest.param(
                _table("public.sample", [_col(f"{stem}_id")]),
                [_keyed(f"public.{plural}")],
                [],
                [f"public.{plural}"],
                id=f"{stem} reaches {plural}",
            )
            for stem, plural in [
                ("category", "categories"),
                ("address", "addresses"),
                ("box", "boxes"),
                ("batch", "batches"),
                ("day", "days"),
            ]
        ],
        pytest.param(
            _table("public.record", [_col("genus_id")]),
            [_keyed("public.genera")],
            [],
            [],
            id="an irregular plural is not guessed",
        ),
    ],
)
def test_a_column_resolves_to_the_one_table_its_stem_names_or_to_none(
    source: TableInventory,
    others: list[TableInventory],
    declared: list[ForeignKeyMeta],
    targets: list[str],
) -> None:
    edges = infer_foreign_keys(source, _inventory(source, *others), declared)

    assert [e.target_table for e in edges] == targets


class TestTheClassicCase:
    def test_an_inferred_edge_carries_no_referential_action(self) -> None:
        """None was declared, so claiming one would put a fiction in the artifact."""

        specimen_loan = _table("public.specimen_loan", [_col("curator_id")])
        edge = infer_foreign_keys(specimen_loan, _inventory(specimen_loan, _USER), [])[0]

        assert (edge.on_delete, edge.on_update) == ("NO ACTION", "NO ACTION")
        assert edge.constraint_name is None


class TestTheTargetColumn:
    """Which declared-unique column an edge points at: a normative order, not a preference."""

    @staticmethod
    def _target_column(target: TableInventory) -> tuple[str, ...] | None:
        """The column `specimen_loan.curator_id` resolves to on `target`, or None when it refuses."""

        source = _table("public.specimen_loan", [_col("curator_id", "text")])
        edges = infer_foreign_keys(source, _inventory(source, target), [])

        return edges[0].target_column if edges else None

    @pytest.mark.parametrize(
        ("columns", "keys", "target"),
        [
            pytest.param(
                ["curator_id", "email"],
                [
                    UniqueKeyMeta(columns=("curator_id",), primary=True),
                    UniqueKeyMeta(columns=("email",)),
                ],
                ("curator_id",),
                id="a namespaced primary key beside a natural unique",
            ),
            pytest.param(
                ["id", "email"],
                [UniqueKeyMeta(columns=("id",), primary=True), UniqueKeyMeta(columns=("email",))],
                ("id",),
                id="the classic shape still targets id",
            ),
            pytest.param(
                ["email", "id"],
                [UniqueKeyMeta(columns=("email",), primary=True), UniqueKeyMeta(columns=("id",))],
                ("email",),
                id="a primary key beats a unique column called id",
            ),
            pytest.param(
                ["email"],
                [UniqueKeyMeta(columns=("email",))],
                ("email",),
                id="a sole unique constraint",
            ),
            pytest.param(
                ["email", "postal_code"],
                [UniqueKeyMeta(columns=("email",)), UniqueKeyMeta(columns=("postal_code",))],
                None,
                id="two uniques and no primary key infer nothing",
            ),
            pytest.param(
                ["email"],
                [
                    UniqueKeyMeta(columns=("email",), primary=True),
                    UniqueKeyMeta(columns=("email",)),
                ],
                ("email",),
                id="one column declared twice is not an ambiguity",
            ),
            pytest.param(
                ["cohort", "plot", "email"],
                [
                    UniqueKeyMeta(columns=("cohort", "plot"), primary=True),
                    UniqueKeyMeta(columns=("email",)),
                ],
                ("email",),
                id="a composite primary key falls through to the sole unique",
            ),
        ],
    )
    def test_the_target_column_follows_the_normative_order(
        self,
        columns: list[str],
        keys: list[UniqueKeyMeta],
        target: tuple[str, ...] | None,
    ) -> None:
        curators = _from_keys("public.curators", [_col(name, "text") for name in columns], keys)

        assert self._target_column(curators) == target

    def test_adding_a_unique_constraint_does_not_delete_an_edge(self) -> None:
        """A later unique constraint must not retarget or delete an edge already resolved."""

        columns = [_col("curator_id", "text"), _col("email", "text")]
        keys = [UniqueKeyMeta(columns=("curator_id",), primary=True)]
        before = self._target_column(_from_keys("public.curators", columns, keys))
        after = self._target_column(
            _from_keys("public.curators", columns, [*keys, UniqueKeyMeta(columns=("email",))]),
        )

        assert before == after == ("curator_id",)


class TestOnlyATableIsATarget:
    """A view originates edges like any other object but is never the target of one.

    One that could win a name would delete an edge between two unrelated tables.
    """

    @pytest.mark.parametrize("shadow_type", ["view", "matview"])
    @pytest.mark.parametrize(
        ("shadow_fqn", "target_fqn"),
        [
            ("fixture.curator", "fixture.curators"),
            ("c.curators", "b.curators"),
        ],
    )
    def test_creating_one_changes_no_table_edges(
        self,
        shadow_fqn: str,
        target_fqn: str,
        shadow_type: TableType,
    ) -> None:
        """The invariant both shadowing routes reduce to, stated once."""

        curators = _table(target_fqn, [_col("id")], primary="id")
        specimen_loan = _table("fixture.specimen_loan", [_col("curator_id")])
        without = _inventory(specimen_loan, curators)
        shadow = _table(shadow_fqn, [_col("id")], primary="id", table_type=shadow_type)

        assert _table_edges(_inventory(specimen_loan, curators, shadow)) == _table_edges(without)


class TestAKeylessTableIsNoTargetEither:
    """A key-less table is invisible to resolution: SPEC 2.3.8 gates on eligibility, not type."""

    @pytest.mark.parametrize(
        ("shadow_fqn", "target_fqn"),
        [
            ("fixture.curator", "fixture.curators"),
            ("c.curators", "b.curators"),
        ],
    )
    def test_creating_a_keyless_table_changes_no_other_tables_edges(
        self,
        shadow_fqn: str,
        target_fqn: str,
    ) -> None:
        """Two inventories differing only by a key-less same-named table produce identical
        edges for every table, over both the exact-stem and the ambiguity route.
        """

        curators = _table(target_fqn, [_col("id")], primary="id")
        specimen_loan = _table("fixture.specimen_loan", [_col("curator_id")])
        without = _inventory(specimen_loan, curators)
        keyless = _table(shadow_fqn, [_col("id")])

        # `_table_edges` reports the key-less table's own (empty) edges too, since it is
        # `type == "table"`, so that entry is excluded before comparing.
        with_shadow = _table_edges(_inventory(specimen_loan, curators, keyless))
        del with_shadow[shadow_fqn]

        assert with_shadow == _table_edges(without)


class TestCanBeTarget:
    """The public eligibility predicate `relationships.yaml`'s `eligible_target` reports."""

    @pytest.mark.parametrize(
        ("table", "eligible"),
        [
            pytest.param(
                _table("public.curators", [_col("id")], primary="id"),
                True,
                id="a keyed table",
            ),
            pytest.param(
                _from_keys(
                    "public.curators",
                    [_col("email", "text")],
                    [UniqueKeyMeta(columns=("email",))],
                ),
                True,
                id="a sole unique constraint",
            ),
            pytest.param(_table("public.curators", [_col("id")]), False, id="a keyless table"),
            pytest.param(_PAIR, False, id="a composite-only key"),
            pytest.param(
                _table("fixture.curators", [_col("id")], primary="id", table_type="view"),
                False,
                id="a view",
            ),
            pytest.param(
                _table("fixture.curators", [_col("id")], primary="id", table_type="matview"),
                False,
                id="a matview",
            ),
            pytest.param(
                _table("fixture.curator", [_col("id")], keys_known=False),
                True,
                id="a failed keys read",
            ),
        ],
    )
    def test_eligibility_follows_the_declared_keys_and_the_type(
        self,
        table: TableInventory,
        eligible: bool,
    ) -> None:
        assert can_be_target(table) is eligible


def _candidate(
    fqn: str,
    column: str,
    sketch: tuple[int, ...],
    *,
    sql_type: str = "integer",
    cardinality: int | None = None,
    declared_key: bool = False,
    candidate_key: bool = False,
    dense: bool = False,
) -> SketchCandidate:
    return SketchCandidate(
        fqn=fqn,
        column=column,
        sql_type=sql_type,
        cardinality=cardinality if cardinality is not None else len(sketch),
        sketch=sketch,
        declared_key=declared_key,
        candidate_key=candidate_key,
        dense=dense,
    )


class TestValueDerivedEdges:
    """SPEC 2.3.11: an edge proposed from measured containment; a name decides one child case."""

    def test_a_strict_exhaustive_subset_is_proposed(self) -> None:
        child = _candidate("public.a", "linked_ref", (2, 3))
        parent = _candidate("public.b", "id", (1, 2, 3, 4, 5))

        out = infer_value_derived_edges([child], [parent], frozenset())

        assert out == {
            "public.a": [
                ForeignKeyMeta(
                    column=("linked_ref",),
                    target_table="public.b",
                    target_column=("id",),
                    on_delete="NO ACTION",
                    on_update="NO ACTION",
                    constraint_name=None,
                    detection="measured",
                ),
            ],
        }

    def test_a_coincidental_partial_overlap_is_not_proposed(self) -> None:
        """Both exhaustive, but containment falls short of the exact 1.0 the floor demands."""

        child = _candidate("public.a", "stray_code", (1, 2, 3))
        parent = _candidate("public.b", "serial", (1, 99, 999))

        assert infer_value_derived_edges([child], [parent], frozenset()) == {}

    def test_mismatched_canonical_kinds_are_never_compared(self) -> None:
        child = _candidate("public.a", "linked_ref", (2, 3), sql_type="integer")
        parent = _candidate("public.b", "id", (1, 2, 3, 4, 5), sql_type="text")

        assert infer_value_derived_edges([child], [parent], frozenset()) == {}

    def test_a_column_is_never_proposed_against_itself(self) -> None:
        same = _candidate("public.a", "id", (1, 2, 3))

        assert infer_value_derived_edges([same], [same], frozenset()) == {}

    def test_a_pair_already_asserted_is_not_proposed_twice(self) -> None:
        child = _candidate("public.a", "linked_ref", (2, 3))
        parent = _candidate("public.b", "id", (1, 2, 3, 4, 5))
        existing = frozenset({("public.a", "linked_ref", "public.b", "id")})

        assert infer_value_derived_edges([child], [parent], existing) == {}

    @pytest.mark.parametrize("dense", [True, False])
    def test_a_child_with_an_asserted_parent_proposes_no_measured_edge(self, dense: bool) -> None:
        child = _candidate("public.a", "taxon_id", (2, 3))
        parents = [
            _candidate("public.taxon", "taxon_id", (1, 2, 3, 4)),
            _candidate("public.trial", "trial_id", (1, 2, 3, 4, 5), dense=dense),
        ]
        existing = frozenset({("public.a", "taxon_id", "public.taxon", "taxon_id")})
        asserted = frozenset({("public.a", "taxon_id")})

        assert infer_value_derived_edges([child], parents, existing, asserted) == {}

    def test_another_column_of_the_same_table_still_proposes(self) -> None:
        children = [
            _candidate("public.a", "taxon_id", (2, 3)),
            _candidate("public.a", "batch_id", (2, 3)),
        ]
        parent = _candidate("public.trial", "trial_id", (1, 2, 3, 4, 5), dense=True)
        asserted = frozenset({("public.a", "taxon_id")})

        out = infer_value_derived_edges(children, [parent], frozenset(), asserted)

        assert [fk.column for fk in out["public.a"]] == [("batch_id",)]

    def test_several_parents_are_ordered_by_table_then_column(self) -> None:
        child = _candidate("public.a", "linked_ref", (2, 3))
        parents = [
            _candidate("public.z", "id", (1, 2, 3)),
            _candidate("public.b", "z_id", (1, 2, 3)),
            _candidate("public.b", "a_id", (1, 2, 3)),
        ]

        out = infer_value_derived_edges([child], parents, frozenset())

        assert [fk.target_table + "." + fk.target_column[0] for fk in out["public.a"]] == [
            "public.b.a_id",
            "public.b.z_id",
            "public.z.id",
        ]

    def test_two_eligible_children_of_one_table_both_publish_their_edges(self) -> None:
        """The storage line a single-element `children` list cannot exercise - a second qualifying
        column of the same table must not overwrite the first's entry.
        """

        first_child = _candidate("public.a", "linked_ref", (2, 3))
        second_child = _candidate("public.a", "other_ref", (10, 20))
        first_parent = _candidate("public.b", "id", (1, 2, 3, 4, 5))
        second_parent = _candidate("public.c", "id", (10, 20, 30))

        out = infer_value_derived_edges(
            [first_child, second_child],
            [first_parent, second_parent],
            frozenset(),
        )

        assert [(fk.column, fk.target_table) for fk in out["public.a"]] == [
            (("linked_ref",), "public.b"),
            (("other_ref",), "public.c"),
        ]

    def test_a_second_column_proposing_nothing_does_not_erase_the_first(self) -> None:
        """The second column's empty proposal list must not overwrite - it never assigns."""

        qualifying_child = _candidate("public.a", "linked_ref", (2, 3))
        empty_child = _candidate("public.a", "stray_code", (5000, 5001))
        parent = _candidate("public.b", "id", (1, 2, 3, 4, 5))
        unrelated_parent = _candidate("public.b", "serial", (99, 999))

        out = infer_value_derived_edges(
            [qualifying_child, empty_child],
            [parent, unrelated_parent],
            frozenset(),
        )

        assert [fk.column for fk in out["public.a"]] == [("linked_ref",)]

    def test_a_truncated_pair_above_both_floors_is_proposed(self) -> None:
        """Neither side exhaustive; the softer answerable_count/containment floor governs.

        The parent's cardinality is the larger, since SPEC 2.3.11 rejects an equal pair outright.
        """

        child = _candidate("public.a", "linked_ref", tuple(range(SKETCH_K)))
        parent = _candidate("public.b", "id", tuple(range(SKETCH_K)), cardinality=SKETCH_K * 2)

        out = infer_value_derived_edges([child], [parent], frozenset())

        assert "public.a" in out

    def test_a_truncated_pair_with_no_real_overlap_is_not_proposed(self) -> None:
        child = _candidate("public.a", "linked_ref", tuple(range(SKETCH_K)))
        parent = _candidate("public.b", "id", tuple(range(SKETCH_K, 2 * SKETCH_K)))

        assert infer_value_derived_edges([child], [parent], frozenset()) == {}

    def test_a_truncated_pair_in_the_wrong_direction_is_not_proposed(self) -> None:
        """SPEC 2.3.11: the parent's cardinality MUST be the larger of the two - the estimator
        branch needs the check spelled out, where the exhaustive one gets it from subset math.
        """

        child = _candidate(
            "public.a",
            "linked_ref",
            tuple(range(SKETCH_K)),
            cardinality=SKETCH_K + 1,
        )
        parent = _candidate("public.b", "id", tuple(range(SKETCH_K)), cardinality=SKETCH_K)

        assert infer_value_derived_edges([child], [parent], frozenset()) == {}

    def test_an_equal_cardinality_pair_proposes_no_edge_in_either_direction(self) -> None:
        """SPEC 2.3.11 requires the parent's cardinality to be the larger, and equal makes neither -
        accepting it would license the same column pair as an edge in both directions.
        """

        left = _candidate("public.a", "left_col", tuple(range(SKETCH_K)), cardinality=SKETCH_K)
        right = _candidate("public.a", "right_col", tuple(range(SKETCH_K)), cardinality=SKETCH_K)

        assert infer_value_derived_edges([left], [right], frozenset()) == {}
        assert infer_value_derived_edges([right], [left], frozenset()) == {}


class TestEveryPairTheFloorsQualifyIsProposed:
    """Pairs are skipped unmeasured; the proposals are still every pair SPEC 2.3.10 qualifies."""

    @given(
        st.integers(min_value=0, max_value=2**32),
        st.lists(
            st.sampled_from([60, 399, 400, 401, 900, 1023, 1024, 1025, 1500, 3000]),
            min_size=2,
            max_size=8,
        ),
    )
    def test_the_proposals_are_the_pairs_the_floors_admit(
        self,
        seed: int,
        sizes: list[int],
    ) -> None:
        rng = random.Random(seed)
        universe = [rng.randrange(2**64) for _ in range(5000)]
        candidates: list[SketchCandidate] = []

        for index, size in enumerate(sizes):
            if candidates and rng.random() < 0.6:
                donor = rng.choice(candidates).sketch
                kept = rng.choice([1.0, 0.99, 0.96, 0.95, 0.94, 0.5])
                drawn = rng.sample(donor, int(len(donor) * kept))
                drawn += rng.sample(universe, max(0, size - len(drawn)))
            else:
                drawn = rng.sample(universe, size)

            distinct = sorted(set(drawn))
            candidates.append(
                _candidate(
                    f"public.t{index}",
                    f"c{index}_id",
                    tuple(distinct[:SKETCH_K]),
                    cardinality=len(distinct) + rng.choice([0, 0, 7, 300]),
                ),
            )

        out = infer_value_derived_edges(candidates, candidates, frozenset())
        proposed = {
            (fqn, fk.column[0], fk.target_table, fk.target_column[0])
            for fqn, edges in out.items()
            for fk in edges
        }

        assert proposed == {
            (child.fqn, child.column, parent.fqn, parent.column)
            for child in candidates
            for parent in candidates
            if child is not parent and _floors_met(child, parent)
        }


def _floors_met(child: SketchCandidate, parent: SketchCandidate) -> bool:
    """SPEC 2.3.11 floor 3 over SPEC 2.3.10's estimators, for one pair."""

    if child.cardinality >= parent.cardinality:
        return False

    if len(child.sketch) < SKETCH_K and len(parent.sketch) < SKETCH_K:
        exact = answerable_subset_containment(child.sketch, parent.sketch)

        return exact is not None and exact[0] == 1.0  # noqa: RUF069 - an exact ratio of counts

    estimated = estimate_intersection(child.sketch, parent.sketch) / child.cardinality

    return (
        answerable_count(child.sketch, parent.sketch) >= 400
        and min(1.0, round(estimated, 6)) >= 0.95
    )


class TestAMeasuredChildIsAReferenceNotAKey:
    """SPEC 2.3.11 floor 1: unrelated id sequences and timestamps overlap by construction."""

    PARENT = _candidate("public.b", "id", (1, 2, 3, 4, 5), declared_key=True)

    def test_a_declared_key_of_its_own_table_proposes_nothing(self) -> None:
        child = _candidate("public.a", "herbarium_id", (2, 3), declared_key=True)

        assert infer_value_derived_edges([child], [self.PARENT], frozenset()) == {}

    def test_a_measured_key_not_named_as_a_reference_proposes_nothing(self) -> None:
        child = _candidate("public.a", "id", (2, 3), candidate_key=True)

        assert infer_value_derived_edges([child], [self.PARENT], frozenset()) == {}

    def test_a_measured_key_named_as_a_reference_is_proposed(self) -> None:
        child = _candidate("public.a", "herbarium_id", (2, 3), candidate_key=True)
        out = infer_value_derived_edges([child], [self.PARENT], frozenset())

        assert [(fk.column, fk.target_table) for fk in out["public.a"]] == [
            (("herbarium_id",), "public.b"),
        ]

    @pytest.mark.parametrize("sql_type", ["timestamp", "date"])
    def test_a_temporal_child_is_never_compared(self, sql_type: str) -> None:
        child = _candidate("public.a", "withdrawn_at", (2, 3), sql_type=sql_type)
        parent = _candidate("public.b", "matures_at", (1, 2, 3, 4), sql_type=sql_type)

        assert infer_value_derived_edges([child], [parent], frozenset()) == {}


class TestADenseParentAdmitsOnlyANamedReference:
    """SPEC 2.3.11 rule 1: every small integer falls inside a gapless sequence."""

    DENSE = _candidate("public.taxon", "taxon_id", (1, 2, 3, 4, 5), declared_key=True, dense=True)
    GAPPED = _candidate("public.taxon", "taxon_id", (1, 2, 3, 4, 5), declared_key=True)

    def test_a_count_column_into_a_dense_parent_proposes_nothing(self) -> None:
        child = _candidate("public.trial", "sown_count", (2, 3))

        assert infer_value_derived_edges([child], [self.DENSE], frozenset()) == {}

    def test_an_id_named_child_into_a_dense_parent_is_proposed(self) -> None:
        child = _candidate("public.trial", "taxon_id", (2, 3))
        out = infer_value_derived_edges([child], [self.DENSE], frozenset())

        assert [(fk.column, fk.target_table) for fk in out["public.trial"]] == [
            (("taxon_id",), "public.taxon"),
        ]

    def test_any_child_into_a_gapped_parent_is_proposed(self) -> None:
        child = _candidate("public.trial", "sown_count", (2, 3))
        out = infer_value_derived_edges([child], [self.GAPPED], frozenset())

        assert [(fk.column, fk.target_table) for fk in out["public.trial"]] == [
            (("sown_count",), "public.taxon"),
        ]
