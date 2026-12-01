"""`diagram.py` - the Mermaid relationship flowchart for one table."""

from __future__ import annotations

import re

import pytest

from dbprint.docs import diagram


_PRINT = frozenset(
    {
        "public.orphan",
        "seedbank.accession",
        "seedbank.a_v",
        "seedbank.germination_trial",
        "seedbank.taxon",
    },
)


class TestBuild:
    @pytest.mark.parametrize(
        "relationships",
        [None, {"refers_to": [], "referenced_by": []}],
        ids=["no block", "an empty block"],
    )
    def test_no_relationships_is_none(self, relationships: dict[str, list[object]] | None) -> None:
        assert diagram.build("public.orphan", relationships, "c", in_print=_PRINT) is None

    @pytest.mark.parametrize(
        ("edge", "drawn", "not_drawn"),
        [
            ({"detection": "declared"}, '-->|"taxon_id"|', '-.->|"taxon_id"|'),
            ({"detection": "inferred"}, '-.->|"taxon_id"|', '-->|"taxon_id"|'),
            ({}, '-.->|"taxon_id"|', '-->|"taxon_id"|'),
        ],
        ids=["declared is solid", "inferred is dashed", "no detection reads as inferred"],
    )
    def test_an_edge_is_solid_only_when_declared(
        self,
        edge: dict[str, str],
        drawn: str,
        not_drawn: str,
    ) -> None:
        relationships = {
            "refers_to": [{"column": ["taxon_id"], "target_table": "seedbank.taxon", **edge}],
            "referenced_by": [],
        }

        source = diagram.build("seedbank.accession", relationships, "primary", in_print=_PRINT)

        assert source is not None
        assert "flowchart LR" in source
        assert drawn in source
        assert not_drawn not in source

    @pytest.mark.parametrize(
        ("rejected", "styled"),
        [(True, True), (False, False)],
        ids=["a rejected edge is muted", "an accepted edge is not"],
    )
    def test_only_a_rejected_edge_gets_a_link_style(self, rejected: bool, styled: bool) -> None:
        relationships = {
            "refers_to": [
                {
                    "column": ["taxon_id"],
                    "target_table": "seedbank.taxon",
                    "detection": "declared",
                    "rejected": rejected,
                },
            ],
            "referenced_by": [],
        }

        source = diagram.build("seedbank.accession", relationships, "primary", in_print=_PRINT)

        assert source is not None
        assert ("linkStyle 0" in source) is styled

    def test_every_table_gets_a_click_link(self) -> None:
        relationships = {
            "refers_to": [
                {"column": ["taxon_id"], "target_table": "seedbank.taxon", "detection": "declared"},
            ],
            "referenced_by": [
                {
                    "column": ["accession_id"],
                    "referencer_table": "seedbank.germination_trial",
                    "detection": "inferred",
                },
            ],
        }

        source = diagram.build("seedbank.accession", relationships, "primary", in_print=_PRINT)

        assert source is not None
        assert "click" in source
        assert "/t/primary/seedbank.accession" in source
        assert "/t/primary/seedbank.taxon" in source
        assert "/t/primary/seedbank.germination_trial" in source

    def test_shared_prefix_nests_into_a_subgraph(self) -> None:
        relationships = {
            "refers_to": [
                {"column": ["taxon_id"], "target_table": "seedbank.taxon", "detection": "declared"},
            ],
            "referenced_by": [],
        }

        source = diagram.build("seedbank.accession", relationships, "primary", in_print=_PRINT)

        assert source is not None
        assert 'subgraph sg1["seedbank"]' in source
        assert source.count("  end") == 1

    @pytest.mark.parametrize(
        "refers_to",
        [
            [{"column": ["taxon_id"], "target_table": "seedbank.taxon", "detection": "declared"}],
            [],
        ],
        ids=["beside a foreign key", "alone"],
    )
    def test_depends_on_uses_a_distinct_arrow_from_every_detection(
        self,
        refers_to: list[dict[str, object]],
    ) -> None:
        relationships = {"refers_to": refers_to, "referenced_by": []}

        source = diagram.build(
            "seedbank.a_v",
            relationships,
            "primary",
            ("seedbank.taxon",),
            in_print=_PRINT,
        )

        assert source is not None
        assert '--o|"reads"|' in source
        assert '-->|"reads"|' not in source
        assert '-.->|"reads"|' not in source
        assert '==>|"reads"|' not in source

    def test_a_table_outside_the_print_is_drawn_whole_ungrouped_and_unlinked(self) -> None:
        """SPEC 1.3: an out-of-print name is opaque, so its periods are no schema boundary."""

        relationships = {
            "refers_to": [
                {
                    "column": ["bed_id"],
                    "target_table": "archive.2025.old beds",
                    "detection": "declared",
                },
            ],
            "referenced_by": [],
        }

        source = diagram.build("seedbank.accession", relationships, "primary", in_print=_PRINT)

        assert source is not None
        assert 'n0["archive.2025.old beds"]' in source
        assert 'subgraph sg1["seedbank"]' in source
        assert "archive" not in source.split('n0["archive.2025.old beds"]', 1)[1]


_STATEMENT_RES = [
    re.compile(pattern)
    for pattern in (
        r"flowchart LR",
        r'  n\d+\["[^"]*"\]',
        r'  subgraph sg\d+\["[^"]*"\]',
        r"  end",
        r'  n\d+ (?:-->|-\.->|==>|--o)\|"[^"]*"\| n\d+',
        r'  click n\d+ "[^"\s]*" "[^"]*"',
        r"  classDef current fill:#4a90d922,stroke:#4a90d9,stroke-width:2px;",
        r"  class n\d+ current;",
        r"  linkStyle \d+ [^\n]*;",
    )
]
_HOSTILE_COLUMN = 'g"| n0; n7["evil"]; click n7 href "javascript:alert(3)"; n0 -->|"x'
_HOSTILE_TABLE = 'archive."]; n9["x"]; %%{init: {"securityLevel": "loose"}}%%'


def _decoded(label: str) -> str:
    return re.sub(r"#(\d+);", lambda m: chr(int(m[1])), label)


class TestHostileNames:
    """A column, table or schema name from a print cannot add a node, a link or a statement."""

    def _source(self, name: str = "seedbank.accession") -> str:
        relationships = {
            "refers_to": [
                {
                    "column": [_HOSTILE_COLUMN],
                    "target_table": _HOSTILE_TABLE,
                    "detection": "declared",
                },
            ],
            "referenced_by": [],
        }
        source = diagram.build(name, relationships, "primary", in_print={*_PRINT, name})

        assert source is not None

        return source

    def test_every_line_is_one_of_the_builders_statements(self) -> None:
        lines = self._source('seedbank"]; n8["x.accession').splitlines()

        assert [line for line in lines if not any(r.fullmatch(line) for r in _STATEMENT_RES)] == []

    def test_each_label_shows_the_whole_name(self) -> None:
        source = self._source('seedbank"].accession')
        labels = {_decoded(label) for label in re.findall(r'"([^"]*)"', source)}

        assert {_HOSTILE_COLUMN, _HOSTILE_TABLE, 'seedbank"]', "accession"} <= labels

    def test_only_a_printed_table_is_clicked_and_its_target_carries_no_quote(self) -> None:
        targets = re.findall(r'  click n\d+ "([^"]*)"', self._source())

        assert targets == ["/t/primary/seedbank.accession"]
