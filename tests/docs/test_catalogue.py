"""`catalogue.py` - reading connections, tables, and artifacts off disk."""

from __future__ import annotations

from pathlib import Path

import pytest

from dbprint.config import ConnectionConfig
from dbprint.docs import catalogue


class TestLoadConnections:
    def test_loads_every_connection_with_a_readable_manifest(
        self,
        rich_conn: ConnectionConfig,
    ) -> None:
        loaded = catalogue.load_connections([rich_conn])

        assert [c.name for c in loaded] == ["primary"]
        assert set(loaded[0].tables) == {"seedbank.batch", "seedbank.cultivar"}

    def test_drops_a_connection_with_no_manifest(self, tmp_path: Path) -> None:
        conn = ConnectionConfig(name="empty", adapter="postgres", output=tmp_path / "prints")

        assert catalogue.load_connections([conn]) == []


class TestFindConnection:
    def test_finds_by_name_and_no_other(self, rich_conn: ConnectionConfig) -> None:
        loaded = catalogue.load_connections([rich_conn])

        found = catalogue.find_connection(loaded, "primary")

        assert found is not None
        assert found.name == "primary"
        assert catalogue.find_connection(loaded, "nope") is None


class TestLoadTable:
    def test_reads_every_declared_artifact(self, rich_conn: ConnectionConfig) -> None:
        conn = catalogue.load_connections([rich_conn])[0]

        artifacts = catalogue.load_table(conn, "seedbank.batch")

        assert artifacts is not None
        assert artifacts.statistics is not None
        assert artifacts.relationships is not None
        assert artifacts.statistics_annotations is not None
        assert artifacts.relationships_annotations is not None
        assert "One row per seed batch" in (artifacts.description or "")
        assert "CREATE TABLE" in (artifacts.ddl or "")

    def test_a_corrupt_declared_yaml_is_named_not_silently_none(
        self,
        rich_conn: ConnectionConfig,
    ) -> None:
        """`relationships: None` must not read as "never declared" when the file exists and
        failed to parse - `corrupted` is the caller's way to tell the two apart.
        """

        (rich_conn.output / "primary" / "seedbank" / "batch" / "relationships.yaml").write_text(
            "not: [valid, - yaml",
        )
        conn = catalogue.load_connections([rich_conn])[0]

        artifacts = catalogue.load_table(conn, "seedbank.batch")

        assert artifacts is not None
        assert artifacts.relationships is None
        assert artifacts.corrupted == ("relationships",)

    def test_an_annotation_file_off_its_schema_is_withheld_as_corrupt(
        self,
        rich_conn: ConnectionConfig,
    ) -> None:
        table_dir = rich_conn.output / "primary" / "seedbank" / "batch"
        (table_dir / "relationships.annotations.yaml").write_text(
            "format_version: 1\nrefers_to: 7\n",
        )
        conn = catalogue.load_connections([rich_conn])[0]
        conn.tables["seedbank.batch"].setdefault("artifacts", {})["relationships_annotations"] = (
            "relationships.annotations.yaml"
        )

        artifacts = catalogue.load_table(conn, "seedbank.batch")

        assert artifacts is not None
        assert artifacts.relationships_annotations is None
        assert "relationships_annotations" in artifacts.corrupted


class TestLoadRelationships:
    def test_reads_relationships_alone(self, rich_conn: ConnectionConfig) -> None:
        conn = catalogue.load_connections([rich_conn])[0]

        relationships = catalogue.load_artifact(conn, "seedbank.batch", "relationships")

        assert relationships is not None
        assert relationships["refers_to"][0]["target_table"] == "seedbank.cultivar"


class TestSchemaKey:
    @pytest.mark.parametrize(
        ("name", "key"),
        [
            ("seedbank.batch", "seedbank"),
            ("db.schema.table", "db.schema"),
            ("orphan", "(none)"),
        ],
        ids=["two parts", "every segment but the leaf", "a bare name has no schema"],
    )
    def test_a_name_groups_under_all_but_its_leaf(self, name: str, key: str) -> None:
        assert catalogue.schema_key(name) == key


class TestTablesInSchema:
    def test_filters_to_one_schema(self, rich_conn: ConnectionConfig) -> None:
        conn = catalogue.load_connections([rich_conn])[0]

        tables = catalogue.tables_in_schema(conn, "seedbank")

        assert set(tables) == {"seedbank.batch", "seedbank.cultivar"}


class TestPrefixTree:
    def test_groups_by_shared_prefix_and_leaves_a_bare_name_at_the_root(self) -> None:
        tree = catalogue.prefix_tree(["a.x", "a.y", "b.z"])
        with_bare = catalogue.prefix_tree(["orphan", "a.x"])

        assert tree.leaves == ()
        assert set(tree.groups) == {"a", "b"}
        assert tree.groups["a"].leaves == ("a.x", "a.y")
        assert with_bare.leaves == ("orphan",)


class TestLeafTargets:
    def test_same_schema_wins_a_leaf_collision(self, tmp_path: Path) -> None:
        conn = catalogue.PrintConnection(
            name="c",
            root=tmp_path,
            manifest={},
            tables={"a.collector": {}, "b.collector": {}},
        )

        targets = catalogue.leaf_targets(conn, "a.collector")

        assert targets["collector"] == "/t/c/a.collector"


class TestTableTarget:
    def test_a_reserved_character_in_either_segment_is_percent_encoded(self) -> None:
        assert catalogue.table_target('seed "bank"', 'seedbank.a "b') == (
            "/t/seed%20%22bank%22/seedbank.a%20%22b"
        )
