"""What the engine writes for a view/matview's `depends_on` field (SPEC 2.2.17) - the catalog
read belongs to the adapters; these cover the threading, encoding and suppression after it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dbprint.adapters import MockAdapter, MockTable, TableType
from dbprint.config import ConnectionConfig, ProfileConfig, RelationshipsProfile
from dbprint.engine import Engine
from tests._engine_run import artifact
from tests._prints import columns, mock_table


def _table(namespace_path: tuple[str, str], ddl: str, table_type: TableType = "table") -> MockTable:
    return mock_table(
        ".".join(namespace_path),
        columns(("id", "integer")),
        {},
        ddl=ddl,
        type=table_type,
    )


def _fixture() -> dict[str, MockTable]:
    return {
        "public.wide": _table(("public", "wide"), "CREATE TABLE public.wide (id int);\n"),
        "public.narrow": _table(("public", "narrow"), "CREATE TABLE public.narrow (id int);\n"),
        "public.wide_v": _table(
            ("public", "wide_v"),
            "CREATE VIEW public.wide_v AS SELECT w.id FROM public.wide w, public.narrow n;\n",
            table_type="view",
        ),
        "public.wide_mv": _table(
            ("public", "wide_mv"),
            "CREATE MATERIALIZED VIEW public.wide_mv AS SELECT id FROM public.wide;\n",
            table_type="matview",
        ),
        "public.orphan_v": _table(
            ("public", "orphan_v"),
            "CREATE VIEW public.orphan_v AS SELECT 1 AS id;\n",
            table_type="view",
        ),
    }


def _generate(tmp_path: Path, dependencies: dict[str, tuple[str, ...]] | None) -> Path:
    conn = ConnectionConfig(
        name="w",
        adapter="postgres",
        output=tmp_path,
        profile=ProfileConfig(relationships=RelationshipsProfile(infer=False)),
    )
    Engine(MockAdapter(_fixture(), dependencies=dependencies), conn, tmp_path).generate()

    return tmp_path / "w"


def _statistics(root: Path, schema: str, name: str) -> dict[str, Any]:
    return artifact(root, f"{schema}.{name}")


class TestPresence:
    @pytest.mark.parametrize(
        ("dependencies", "table", "published"),
        [
            pytest.param(
                {
                    "public.wide_v": ("public.wide", "public.narrow"),
                    "public.wide_mv": ("public.wide",),
                },
                "wide_v",
                ["public.wide", "public.narrow"],
                id="a view lists every object it reads",
            ),
            pytest.param(
                {"public.wide_mv": ("public.wide",)},
                "wide_mv",
                ["public.wide"],
                id="a matview carries the field too",
            ),
            pytest.param(
                {"public.orphan_v": ()},
                "orphan_v",
                [],
                id="a view reading nothing publishes an empty list",
            ),
            pytest.param(
                {"public.wide_mv": ("public.wide",)},
                "wide_v",
                None,
                id="a view absent from the map omits the key",
            ),
            pytest.param(None, "wide_v", None, id="a none map omits the key on a view"),
            pytest.param(None, "wide_mv", None, id="a none map omits the key on a matview"),
            pytest.param(
                {"public.wide": ("public.narrow",)},
                "wide",
                None,
                id="a plain table never carries the field",
            ),
        ],
    )
    def test_depends_on_is_published_for_a_view_the_map_names_and_omitted_otherwise(
        self,
        tmp_path: Path,
        dependencies: dict[str, tuple[str, ...]] | None,
        table: str,
        published: list[str] | None,
    ) -> None:
        data = _statistics(_generate(tmp_path, dependencies=dependencies), "public", table)

        assert data.get("depends_on") == published
        assert (published is None) is ("depends_on" not in data)
        assert "catalog_only" not in data or table != "wide_mv"
