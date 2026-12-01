"""Tool dispatch + per-tool behavior per MCP.md 4."""

from __future__ import annotations

import ast
import json
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import yaml

from dbprint.config import ConnectionConfig, RuleMatch
from dbprint.config.project import RuleConfig
from dbprint.engine import AssemblyOptions, Purpose, assemble_context
from dbprint.mcp import McpError, ServedConnections, dispatch, paging
from tests import _mcp_pages


def _state_for(conn: ConnectionConfig) -> ServedConnections:
    return ServedConnections(served={conn.name: conn}, default=conn.name)


def _narrow_the_seeded_read(conn: ConnectionConfig, rows_scanned: int) -> None:
    """Rewrite the seeded statistics as a partial read of the same table (SPEC 2.2.8)."""

    path = conn.output / conn.name / "public" / "curator" / "statistics.yaml"
    statistics = yaml.safe_load(path.read_text())
    statistics["scope"] = {"rows_scanned": rows_scanned, "sample": 0.4}

    for column in statistics["columns"].values():
        column["rows_scanned"] = rows_scanned

    path.write_text(yaml.safe_dump(statistics))


def _nest_vault_scope(conn: ConnectionConfig) -> None:
    path = conn.output / conn.name / "arboretum" / "seedbank" / "vault" / "statistics.yaml"
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    at = next(n for n, line in enumerate(lines) if line.startswith("row_count:")) + 1
    scope = "scope:\n  rows_scanned: 3\n  filter: kept = true\n  note:\n  - one\n  - two\n"
    path.write_text("".join([*lines[:at], scope, *lines[at:]]), encoding="utf-8")


def _dict_result(state: ServedConnections, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Dict-returning `dispatch`; md/yaml `get_table_context` is the only string (MCP.md 4.1)."""

    result = dispatch(state, name, arguments)
    assert isinstance(result, dict)

    return result


class TestEveryListReplyIsPaged:
    """A reply past a client's ceiling is not a large answer but no answer, plus a turn."""

    @staticmethod
    def _wide_manifest(conn: ConnectionConfig, tables: int, *, reverse: bool = False) -> None:
        """Grow the manifest past a page, reusing one seeded table's entry."""

        path = conn.output / conn.name / "manifest.yaml"
        manifest = yaml.safe_load(path.read_text())
        entry = next(iter(manifest["tables"].values()))
        order = reversed(range(tables)) if reverse else range(tables)
        manifest["tables"] = {f"seedbank.t{i:04d}": dict(entry) for i in order}
        path.write_text(yaml.safe_dump(manifest, sort_keys=False))

    @staticmethod
    def _walk(state: ServedConnections, name: str, arguments: dict[str, Any]) -> list[dict]:
        pages = [_dict_result(state, name, arguments)]

        while "next_cursor" in pages[-1]:
            pages.append(
                _dict_result(state, name, {**arguments, "cursor": pages[-1]["next_cursor"]}),
            )

        return pages

    def test_a_wide_listing_walks_to_every_table_once_in_pages_under_the_bound(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        self._wide_manifest(primary_conn, 600)
        pages = self._walk(_state_for(primary_conn), "list_tables", {"detail": True})
        names = [entry["table"] for page in pages for entry in page["tables"]]

        assert len(pages) > 1
        assert all(len(json.dumps(page, indent=2, default=str)) <= 20_000 for page in pages)
        assert names == [f"seedbank.t{i:04d}" for i in range(600)]
        assert {page["total"] for page in pages} == {600}

    def test_a_listing_that_fits_is_one_page_with_its_total(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        self._wide_manifest(primary_conn, 600)
        result = _dict_result(
            _state_for(primary_conn),
            "list_tables",
            {"pattern": "seedbank.t000*"},
        )

        assert result["tables"] == [f"seedbank.t000{i}" for i in range(10)]
        assert result["total"] == 10
        assert "next_cursor" not in result
        assert "truncated" not in result

    @pytest.mark.parametrize("reverse", [False, True], ids=["in-order", "written-out-of-order"])
    def test_a_manifest_pages_its_table_map_in_fqn_order_and_keeps_the_rest_on_the_first_page(
        self,
        primary_conn: ConnectionConfig,
        reverse: bool,
    ) -> None:
        self._wide_manifest(primary_conn, 600, reverse=reverse)
        pages = self._walk(_state_for(primary_conn), "get_manifest", {})
        names = [fqn for page in pages for fqn in page["tables"]]

        assert len(pages) > 1
        assert names == [f"seedbank.t{i:04d}" for i in range(600)]
        assert pages[0]["format_version"] == 1
        assert all("generated_at" not in page for page in pages[1:])
        assert all(len(json.dumps(page, indent=2, default=str)) <= 20_000 for page in pages)

    def test_a_header_larger_than_a_page_arrives_in_parts_and_every_page_fits(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        path = primary_conn.output / primary_conn.name / "manifest.yaml"
        manifest = yaml.safe_load(path.read_text())
        failed = [f"seedbank.withdrawn_{i:05d}" for i in range(2_000)]
        manifest["failed_tables"] = failed
        path.write_text(yaml.safe_dump(manifest))

        pages = self._walk(_state_for(primary_conn), "get_manifest", {})

        assert len(pages) > 1
        assert all(len(json.dumps(page, indent=2, default=str)) <= 20_000 for page in pages)
        assert _mcp_pages.merged(pages)["failed_tables"] == failed

    def test_a_column_search_walks_every_match_and_names_unreadable_tables_up_front(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        self._wide_manifest(primary_conn, 600)
        manifest_path = primary_conn.output / primary_conn.name / "manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text())
        broken = dict(manifest["tables"]["seedbank.t0599"], path="broken")
        manifest["tables"]["seedbank.t0599"] = broken
        manifest_path.write_text(yaml.safe_dump(manifest))
        broken_dir = primary_conn.output / primary_conn.name / "broken"
        broken_dir.mkdir()
        (broken_dir / "statistics.yaml").write_text("not: valid: yaml: [")

        pages = self._walk(_state_for(primary_conn), "search_columns", {})
        matches = [(m["table"], m["column"], m.get("part")) for p in pages for m in p["matches"]]

        assert len(pages) > 1
        assert len(matches) == len(set(matches)) == pages[0]["total"]
        assert {table for table, _, _ in matches} == {f"seedbank.t{i:04d}" for i in range(599)}
        assert pages[0]["unreadable_tables"] == ["seedbank.t0599"]
        assert all("unreadable_tables" not in page for page in pages[1:])

    def test_a_diff_pages_its_changes_in_file_order(self, primary_conn: ConnectionConfig) -> None:
        path = primary_conn.output / primary_conn.name / "diff.yaml"
        diff = yaml.safe_load(path.read_text())
        diff["changes"] = [
            {"kind": "table_added", "table": f"seedbank.t{i:04d}"} for i in reversed(range(900))
        ]
        path.write_text(yaml.safe_dump(diff))

        pages = self._walk(_state_for(primary_conn), "get_diff", {})

        assert len(pages) > 1
        assert [c["table"] for p in pages for c in p["changes"]] == [
            f"seedbank.t{i:04d}" for i in reversed(range(900))
        ]
        assert "summary" in pages[0]
        assert all("summary" not in page for page in pages[1:])

    def test_an_item_larger_than_a_page_arrives_in_parts_that_rebuild_it(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        path = primary_conn.output / primary_conn.name / "manifest.yaml"
        manifest = yaml.safe_load(path.read_text())
        fqn = next(iter(manifest["tables"]))
        manifest["tables"][fqn]["profile"] = {"note": 'xé"' * 15_000}
        path.write_text(yaml.safe_dump(manifest))

        pages = self._walk(_state_for(primary_conn), "get_manifest", {"pattern": fqn})
        parts = [page["tables"][fqn] for page in pages if fqn in page["tables"]]

        assert [part["part"] for part in parts] == list(range(1, len(parts) + 1))
        assert len(parts) > 1
        assert {part["parts"] for part in parts} == {len(parts)}
        assert all(len(json.dumps(page, indent=2, default=str)) <= 20_000 for page in pages)
        assert json.loads("".join(part["text"] for part in parts)) == manifest["tables"][fqn]

    def test_a_cursor_reused_under_other_filters_is_refused(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        self._wide_manifest(primary_conn, 600)
        state = _state_for(primary_conn)
        cursor = _dict_result(state, "list_tables", {"detail": True})["next_cursor"]

        with pytest.raises(McpError) as caught:
            dispatch(state, "list_tables", {"detail": True, "pattern": "x*", "cursor": cursor})

        assert caught.value.code == -32602
        assert "without `cursor`" in caught.value.detail

    def test_a_cursor_from_another_tool_is_refused(self, primary_conn: ConnectionConfig) -> None:
        self._wide_manifest(primary_conn, 600)
        state = _state_for(primary_conn)
        cursor = _dict_result(state, "get_manifest", {})["next_cursor"]

        with pytest.raises(McpError) as caught:
            dispatch(state, "list_tables", {"cursor": cursor})

        assert caught.value.code == -32602

    def test_a_cursor_over_a_rewritten_print_is_refused_naming_the_change(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        self._wide_manifest(primary_conn, 600)
        state = _state_for(primary_conn)
        cursor = _dict_result(state, "list_tables", {"detail": True})["next_cursor"]
        self._wide_manifest(primary_conn, 601)

        with pytest.raises(McpError) as caught:
            dispatch(state, "list_tables", {"detail": True, "cursor": cursor})

        assert caught.value.code == -32602
        assert "changed" in caught.value.detail

    @pytest.mark.parametrize("cursor", ["x", "e30", "bm90IGpzb24"])
    def test_a_cursor_no_reply_issued_is_refused(
        self,
        primary_conn: ConnectionConfig,
        cursor: str,
    ) -> None:
        with pytest.raises(McpError) as caught:
            dispatch(_state_for(primary_conn), "list_tables", {"cursor": cursor})

        assert caught.value.code == -32602

    def test_a_diff_filters_by_table_and_by_kind_including_the_relationship_events(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        """The three relationship events carry `source_table`/`target_table`, never `table`."""

        path = primary_conn.output / primary_conn.name / "diff.yaml"
        diff = yaml.safe_load(path.read_text())
        diff["changes"] = [
            {"kind": "table_added", "table": "arboretum.seedbank.taxon"},
            {"kind": "table_added", "table": "seedbank.other"},
            {
                "kind": "relationship_added",
                "source_table": "arboretum.seedbank.taxon",
                "target_table": "seedbank.other",
            },
        ]
        path.write_text(yaml.safe_dump(diff))

        result = _dict_result(
            _state_for(primary_conn),
            "get_diff",
            {"table": "arboretum.seedbank.taxon"},
        )

        assert [c["kind"] for c in result["changes"]] == ["table_added", "relationship_added"]

        by_kind = _dict_result(_state_for(primary_conn), "get_diff", {"kind": "relationship_added"})

        assert [c["kind"] for c in by_kind["changes"]] == ["relationship_added"]

    @staticmethod
    def _wide_ddl(conn: ConnectionConfig) -> None:
        ddl = conn.output / conn.name / "arboretum" / "fixture" / "shape_probe" / "ddl.sql"
        ddl.write_text(ddl.read_text() + "".join(f"-- field note {i}\n" for i in range(2_000)))

    @pytest.mark.parametrize("purpose", ["profile", "query"])
    def test_a_wide_context_pages_and_omits_no_section(
        self,
        primary_conn: ConnectionConfig,
        purpose: Purpose,
    ) -> None:
        self._wide_ddl(primary_conn)
        arguments = {"table": "arboretum.fixture.shape_probe", "purpose": purpose}
        text_pages = _mcp_pages.pages(_state_for(primary_conn), "get_table_context", arguments)
        unbudgeted = assemble_context(
            manifest=yaml.safe_load(
                (primary_conn.output / primary_conn.name / "manifest.yaml").read_text(),
            ),
            print_root=primary_conn.output / primary_conn.name,
            tables=["arboretum.fixture.shape_probe"],
            options=AssemblyOptions(purpose=purpose),
        ).text
        document = _mcp_pages.joined(text_pages)
        whole = _mcp_pages.without_legend(unbudgeted)

        assert len(text_pages) > 1
        assert all(len(page) <= 20_000 for page in text_pages)
        assert "truncated" not in document
        assert sorted(document.split("\n\n")) == sorted(whole.split("\n\n"))

    def test_each_page_defines_only_the_terms_its_lines_print(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        self._wide_ddl(primary_conn)
        arguments = {"table": "arboretum.fixture.shape_probe"}
        text_pages = _mcp_pages.pages(_state_for(primary_conn), "get_table_context", arguments)

        for number, page in enumerate(text_pages):
            body = _mcp_pages.without_legend(page, first=number == 0)
            found = re.search(r"## Terms\n\n((?:- [^\n]*\n?)*)", page)
            labels = [
                line[2:].split(": ", 1)[0] for line in (found[1] if found else "").splitlines()
            ]

            assert body != page or not found, number
            figures = re.sub(
                r"values \(top \d+, covering [^)]+\)",
                "values (top N, covering X)",
                body,
            )

            quoted = re.search(r"(?m)^>|(?:: |= | - )['\"]", figures) is not None
            unprinted = [
                label
                for label in labels
                if label not in figures and not (label == "quoted text" and quoted)
            ]

            assert unprinted == [], number

        assert "## Terms" in text_pages[0]

    @pytest.mark.parametrize("fmt", ["json", "yaml"])
    def test_a_value_longer_than_a_page_arrives_in_parts_byte_identical(
        self,
        primary_conn: ConnectionConfig,
        fmt: str,
    ) -> None:
        table_dir = primary_conn.output / primary_conn.name / "arboretum" / "seedbank" / "taxon"
        statistics = yaml.safe_load((table_dir / "statistics.yaml").read_text())
        column = next(name for name, col in statistics["columns"].items() if col.get("values"))
        long_value = 'pétale "' * 4_000
        statistics["columns"][column]["values"][0]["value"] = long_value
        (table_dir / "statistics.yaml").write_text(yaml.safe_dump(statistics))

        object_pages = _mcp_pages.pages(
            _state_for(primary_conn),
            "get_table_context",
            {"table": "arboretum.seedbank.taxon", "format": fmt},
        )
        rebuilt = _mcp_pages.merged(object_pages)["statistics"]["columns"][column]

        assert all(len(paging.serialized(page)) <= 20_000 for page in object_pages)
        assert rebuilt["values"][0]["value"] == long_value

    @pytest.mark.parametrize(
        ("table", "rewritten"),
        [
            ("arboretum.fixture.shape_probe", "arboretum/fixture/shape_probe"),
            ("arboretum.seedbank.accession", "arboretum/seedbank/collector"),
        ],
        ids=["its-own-statistics", "a-joined-tables-statistics"],
    )
    def test_a_context_cursor_over_a_rewritten_statistics_file_is_refused(
        self,
        primary_conn: ConnectionConfig,
        table: str,
        rewritten: str,
    ) -> None:
        state = _state_for(primary_conn)
        arguments = {"table": table, "format": "json"}
        cursor = _dict_result(state, "get_table_context", arguments)["next_cursor"]
        stats = primary_conn.output / primary_conn.name / rewritten / "statistics.yaml"
        stats.write_text(stats.read_text() + "\n")

        with pytest.raises(McpError) as caught:
            dispatch(state, "get_table_context", {**arguments, "cursor": cursor})

        assert "changed" in caught.value.detail


class TestEveryCallIsCheckedAgainstTheToolsOwnSchema:
    """MCP.md 8.2: the SDK runs no `inputSchema` check, so `dispatch` is where one has to be."""

    def test_an_unknown_key_is_refused_by_name(self, primary_conn: ConnectionConfig) -> None:
        with pytest.raises(McpError) as caught:
            dispatch(_state_for(primary_conn), "search_columns", {"query": "curator"})

        assert caught.value.code == -32602
        assert "query" in caught.value.detail
        assert "pattern" in caught.value.detail

    def test_a_string_boolean_never_silently_enables_a_section(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        """`bool("false")` is True, so a string would turn the flag on."""

        with pytest.raises(McpError) as caught:
            dispatch(
                _state_for(primary_conn),
                "get_table_context",
                {"table": "arboretum.seedbank.taxon", "include_stats": "false"},
            )

        assert caught.value.code == -32602

    def test_every_tool_still_answers_a_valid_call(self, primary_conn: ConnectionConfig) -> None:
        """The enforcement is a gate, not a narrowing: each tool's own valid call still works."""

        state = _state_for(primary_conn)
        calls = {
            "list_tables": {},
            "search_columns": {"pattern": "*"},
            "get_manifest": {},
            "get_diff": {},
            "get_reference": {"document": "spec", "section": "2.2.3"},
            "get_table_context": {"table": "arboretum.seedbank.taxon"},
            "resolve_value": {
                "table": "arboretum.seedbank.taxon",
                "column": "rank",
                "text": "genus",
            },
        }

        for name, arguments in calls.items():
            assert dispatch(state, name, arguments) is not None, name


class TestToolDispatch:
    def test_unknown_tool_raises(self, primary_conn: ConnectionConfig) -> None:
        state = _state_for(primary_conn)

        with pytest.raises(McpError) as exc_info:
            dispatch(state, "no_such_tool", {})

        assert exc_info.value.code == -32601


class TestResolveValue:
    """MCP.md 4.7: one column's answer to a phrase, read off the print alone."""

    def test_a_stored_value_comes_back_in_the_columns_own_spelling(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        state = _state_for(primary_conn)
        result = dispatch(
            state,
            "resolve_value",
            {"table": "arboretum.seedbank.taxon", "column": "rank", "text": "GENUS"},
        )

        assert isinstance(result, dict)
        assert result["match"] == "stored"
        assert result["spellings"][0]["value"] == "genus"

    def test_a_wide_domain_pages_after_the_answer_and_shortens_no_value(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        path = primary_conn.output / primary_conn.name / "arboretum/seedbank/taxon/statistics.yaml"
        statistics = yaml.safe_load(path.read_text())
        wide = [{"value": f"genus {i:02d} " + "x" * 2_000, "count": 1} for i in range(40)]
        statistics["columns"]["rank"]["values"] += wide
        path.write_text(yaml.safe_dump(statistics))
        arguments = {"table": "arboretum.seedbank.taxon", "column": "rank", "text": "GENUS"}

        result_pages = _mcp_pages.pages(_state_for(primary_conn), "resolve_value", arguments)
        keys = [key for page in result_pages for key in page if key in {"spellings", "domain"}]
        domain = [entry["value"] for page in result_pages for entry in page.get("domain", [])]

        assert len(result_pages) > 1
        assert all(len(json.dumps(page, indent=2)) <= 20_000 for page in result_pages)
        assert all(page["match"] == "stored" and page["listed"] == 43 for page in result_pages)
        assert keys.index("spellings") < keys.index("domain")
        assert domain == ["species", "genus", "family"] + [entry["value"] for entry in wide]

    def test_an_unknown_column_names_the_columns_the_table_has(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        state = _state_for(primary_conn)

        with pytest.raises(McpError) as excinfo:
            dispatch(
                state,
                "resolve_value",
                {"table": "arboretum.seedbank.taxon", "column": "rnk", "text": "genus"},
            )

        assert "rank" in excinfo.value.detail

    def test_an_empty_exhaustive_list_answers_none_over_an_empty_domain(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        """SPEC 7.4: `values: []` at coverage 1.0 says the column holds no value - an answer."""

        self._edit_rank(primary_conn, values=[], values_coverage=1.0)

        result = _dict_result(
            _state_for(primary_conn),
            "resolve_value",
            {"table": "arboretum.seedbank.taxon", "column": "rank", "text": "genus"},
        )

        assert (result["match"], result["exhaustive"], result["domain"]) == ("none", True, [])

    def test_a_lost_value_list_is_unavailable_and_says_unmeasured(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        self._edit_rank(primary_conn, unmeasured=["values", "values_coverage"])

        result = _dict_result(
            _state_for(primary_conn),
            "resolve_value",
            {"table": "arboretum.seedbank.taxon", "column": "rank", "text": "genus"},
        )

        assert result["match"] == "unavailable"
        assert "unmeasured" in result["reason"]

    @staticmethod
    def _edit_rank(conn: ConnectionConfig, **fields: Any) -> None:
        path = conn.output / conn.name / "arboretum/seedbank/taxon/statistics.yaml"
        statistics = yaml.safe_load(path.read_text())
        column = statistics["columns"]["rank"]

        for dropped in ("values", "values_coverage", "values_coverage_method"):
            column.pop(dropped, None)

        column.update(fields)
        path.write_text(yaml.safe_dump(statistics))


class TestGetTableContext:
    def test_md_format(self, primary_conn: ConnectionConfig) -> None:
        """MCP.md 4.1: md returns a bare markdown string, not an envelope."""

        state = _state_for(primary_conn)
        result = dispatch(
            state,
            "get_table_context",
            {"table": "arboretum.seedbank.collector", "format": "md"},
        )

        assert isinstance(result, str)
        assert "arboretum.seedbank.collector" in result
        assert "CREATE TABLE" in result

    def test_purpose_query_returns_the_value_table_and_no_statistics(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        """MCP.md 4.1: `query` is the selection a caller reads before writing SQL."""

        state = _state_for(primary_conn)
        result = dispatch(
            state,
            "get_table_context",
            {"table": "arboretum.seedbank.collector", "purpose": "query"},
        )

        assert isinstance(result, str)
        assert "## Column values" in result
        assert "Cardinality" not in result

    def test_md_carries_the_scanned_set_of_a_narrowed_read(
        self,
        scoped_conn: ConnectionConfig,
    ) -> None:
        """A qualifier a consumer needs to read the counts must not be CLI-only."""

        _narrow_the_seeded_read(scoped_conn, rows_scanned=2)
        state = _state_for(scoped_conn)
        result = dispatch(state, "get_table_context", {"table": "public.curator", "format": "md"})

        assert isinstance(result, str)
        assert "Scanned: 2 of 5 rows (40%)" in result

    def test_json_format_returns_the_structured_object(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        """MCP.md 4.1: json returns table/ddl/description/stats/relationships, not a string."""

        state = _state_for(primary_conn)
        result = _mcp_pages.merged(
            _mcp_pages.pages(
                state,
                "get_table_context",
                {"table": "arboretum.fixture.shape_probe", "format": "json"},
            ),
        )

        assert result["table"] == "arboretum.fixture.shape_probe"
        assert "CREATE TABLE" in result["ddl"]
        assert result["statistics"]["table"] == "arboretum.fixture.shape_probe"
        # A list, not asserted empty: `probe_id`'s value set nests inside other tables' keys, so
        # this table carries measured edges; the shape under test is the envelope, not the count.
        assert isinstance(result["relationships"]["refers_to"], list)
        assert "text" not in result
        assert "description" not in result  # not declared for this table
        assert "annotations" not in result

        yaml_pages = _mcp_pages.pages(
            state,
            "get_table_context",
            {"table": "arboretum.fixture.shape_probe", "format": "yaml"},
        )

        assert all(isinstance(page, str) for page in yaml_pages)
        assert _mcp_pages.merged(yaml_pages) == result

    def test_a_nested_value_in_the_tables_scope_is_written_out_under_both_scopes(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        _nest_vault_scope(primary_conn)
        state = _state_for(primary_conn)
        result = dispatch(
            state,
            "get_table_context",
            {"table": "arboretum.seedbank.vault", "format": "yaml"},
        )

        assert isinstance(result, str)
        assert re.search(r"[&*]id\d{3}", result) is None
        reply = yaml.safe_load(result)
        assert reply["scope"]["note"] == ["one", "two"]
        assert reply["statistics"]["scope"]["note"] == ["one", "two"]

    @staticmethod
    def _author_annotations(conn: ConnectionConfig) -> None:
        """arboretum.seedbank.collector ships with no statistics.annotations.yaml for real."""

        import yaml

        table_dir = conn.output / conn.name / "arboretum" / "seedbank" / "collector"
        (table_dir / "statistics.annotations.yaml").write_text(
            yaml.safe_dump(
                {"format_version": 1, "columns": {"email": {"note": "always lowercase"}}},
            ),
        )
        manifest_path = conn.output / conn.name / "manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text())
        manifest["tables"]["arboretum.seedbank.collector"]["artifacts"][
            "statistics_annotations"
        ] = "statistics.annotations.yaml"
        manifest_path.write_text(yaml.safe_dump(manifest))

    def test_json_format_includes_annotations_when_authored(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        self._author_annotations(primary_conn)
        state = _state_for(primary_conn)
        result = _dict_result(
            state,
            "get_table_context",
            {"table": "arboretum.seedbank.collector", "format": "json"},
        )

        assert result["annotations"] == {"email": {"note": "always lowercase"}}


class TestCorruptedArtifactPassesThroughUnchanged:
    """`_corrupted` is the assembler's own key (MCP.md 4.1) - the tool must not recompute or
    overwrite it - a second, independent computation is what makes two formats disagree.
    """

    @staticmethod
    def _corrupt_statistics(conn: ConnectionConfig) -> None:
        path = conn.output / conn.name / "arboretum" / "seedbank" / "collector" / "statistics.yaml"
        path.write_text("columns: [unterminated")

    def test_json_format_carries_the_assemblers_corrupted_mapping(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        self._corrupt_statistics(primary_conn)
        state = _state_for(primary_conn)
        result = _dict_result(
            state,
            "get_table_context",
            {"table": "arboretum.seedbank.collector", "format": "json"},
        )

        assert isinstance(result["_corrupted"], dict)
        assert set(result["_corrupted"]) == {"statistics"}
        assert isinstance(result["_corrupted"]["statistics"], str)
        assert "would not parse" in result["notes"]["_corrupted"]

    @pytest.mark.parametrize("purpose", ["profile", "query"])
    def test_the_first_page_says_when_the_table_was_profiled(
        self,
        primary_conn: ConnectionConfig,
        purpose: str,
    ) -> None:
        state = _state_for(primary_conn)
        arguments = {"table": "arboretum.seedbank.collector", "purpose": purpose}
        md = dispatch(state, "get_table_context", arguments)
        payload = _dict_result(state, "get_table_context", {**arguments, "format": "json"})

        assert isinstance(md, str)
        assert "\nProfiled: 2026-03-09T14:27:36Z\n" in md.split("## Terms", 1)[0]
        assert payload["profiled_at"] == "2026-03-09T14:27:36Z"

    def test_the_corrupted_note_joins_the_notes_the_reply_already_carries(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        path = primary_conn.output / primary_conn.name / "arboretum/seedbank/collector"
        (path / "relationships.yaml").write_text("refers_to: [unterminated")
        result = _dict_result(
            _state_for(primary_conn),
            "get_table_context",
            {"table": "arboretum.seedbank.collector", "format": "json"},
        )

        assert set(result["_corrupted"]) == {"relationships"}
        assert {"sensitivity", "_corrupted"} <= set(result["notes"])


class TestListTables:
    def test_pattern_filters(self, primary_conn: ConnectionConfig) -> None:
        state = _state_for(primary_conn)
        result = _dict_result(state, "list_tables", {"pattern": "arboretum.seedbank.*"})
        assert "arboretum.seedbank.collector" in result["tables"]
        assert "arboretum.fixture.shape_probe" not in result["tables"]
        result_none = _dict_result(state, "list_tables", {"pattern": "other.*"})
        assert result_none["tables"] == []

    def test_no_detail_is_byte_identical_to_before(self, primary_conn: ConnectionConfig) -> None:
        """The exact sorted table set the committed print ships - not a subset check."""

        state = _state_for(primary_conn)
        result = _dict_result(state, "list_tables", {})
        assert result["tables"] == [
            "arboretum.fixture.shape_probe",
            "arboretum.seedbank.accession",
            "arboretum.seedbank.accession_summary",
            "arboretum.seedbank.collector",
            "arboretum.seedbank.germination_by_taxon_mv",
            "arboretum.seedbank.germination_trial",
            "arboretum.seedbank.specimen_image",
            "arboretum.seedbank.storage_reading",
            "arboretum.seedbank.taxon",
            "arboretum.seedbank.vault",
        ]
        assert all(isinstance(t, str) for t in result["tables"])

    def test_detail_projects_the_manifest_entry(self, primary_conn: ConnectionConfig) -> None:
        state = _state_for(primary_conn)
        result = _dict_result(state, "list_tables", {"detail": True})
        entry = next(t for t in result["tables"] if t["table"] == "arboretum.seedbank.collector")

        assert entry["type"] == "table"
        assert entry["row_count"] == 400
        assert entry["columns"] == 10
        assert entry["profiled_at"]

    def test_detail_reads_no_second_file(self, primary_conn: ConnectionConfig) -> None:
        """The manifest already carries every field `detail` projects - no per-table read."""

        table_dir = primary_conn.output / primary_conn.name / "arboretum" / "seedbank" / "collector"
        (table_dir / "statistics.yaml").unlink()

        state = _state_for(primary_conn)
        result = _dict_result(state, "list_tables", {"detail": True})
        entry = next(t for t in result["tables"] if t["table"] == "arboretum.seedbank.collector")

        assert entry["row_count"] == 400


def _edit_manifest_entries(conn: ConnectionConfig, **changes: dict[str, Any]) -> None:
    """Overwrite (or, with a None value, drop) keys of named manifest entries."""

    path = conn.output / conn.name / "manifest.yaml"
    manifest = yaml.safe_load(path.read_text())

    for fqn, fields in changes.items():
        entry = manifest["tables"][fqn.replace("__", ".")]

        for key, value in fields.items():
            if value is None:
                entry.pop(key, None)
            else:
                entry[key] = value

    path.write_text(yaml.safe_dump(manifest, sort_keys=False))


def _detail(conn: ConnectionConfig) -> dict[str, dict[str, Any]]:
    result = _dict_result(_state_for(conn), "list_tables", {"detail": True})

    return {entry["table"]: entry for entry in result["tables"]}


class TestAPatternMatchingNothingNamesTheWholeNameRule:
    @staticmethod
    def _rewrite_tables(conn: ConnectionConfig, tables: dict[str, Any]) -> None:
        path = conn.output / conn.name / "manifest.yaml"
        manifest = yaml.safe_load(path.read_text())
        manifest["tables"] = tables
        path.write_text(yaml.safe_dump(manifest, sort_keys=False))

    @pytest.mark.parametrize("tool", ["list_tables", "get_manifest"])
    def test_a_schema_shaped_pattern_names_the_rule_and_a_name_from_the_print(
        self,
        primary_conn: ConnectionConfig,
        tool: str,
    ) -> None:
        reply = _dict_result(_state_for(primary_conn), tool, {"pattern": "seedbank.*"})

        assert not reply["tables"]
        assert reply["total"] == 0
        assert "whole dotted name" in reply["notes"]["pattern"]
        assert "'arboretum.fixture.shape_probe'" in reply["notes"]["pattern"]

    @pytest.mark.parametrize("tool", ["list_tables", "get_manifest"])
    @pytest.mark.parametrize("pattern", ["seedbank.*", "*"])
    def test_an_empty_print_states_the_rule_and_names_no_table(
        self,
        primary_conn: ConnectionConfig,
        tool: str,
        pattern: str,
    ) -> None:
        self._rewrite_tables(primary_conn, {})
        note = _dict_result(_state_for(primary_conn), tool, {"pattern": pattern})["notes"][
            "pattern"
        ]

        assert "whole dotted name" in note
        assert "arboretum" not in note
        assert "None" not in note

    def test_the_example_is_the_first_name_in_fqn_order_not_the_files(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        path = primary_conn.output / primary_conn.name / "manifest.yaml"
        tables = yaml.safe_load(path.read_text())["tables"]
        self._rewrite_tables(
            primary_conn,
            {fqn: tables[fqn] for fqn in sorted(tables, reverse=True)},
        )
        reply = _dict_result(_state_for(primary_conn), "list_tables", {"pattern": "seedbank.*"})

        assert reply["notes"]["pattern"].endswith("'arboretum.fixture.shape_probe'")

    def test_a_name_holding_a_quote_is_spelled_as_a_literal(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        path = primary_conn.output / primary_conn.name / "manifest.yaml"
        entry = yaml.safe_load(path.read_text())["tables"]["arboretum.seedbank.vault"]
        self._rewrite_tables(primary_conn, {"arboretum.seedbank.curator's_note": entry})
        reply = _dict_result(_state_for(primary_conn), "list_tables", {"pattern": "seedbank.*"})

        assert reply["notes"]["pattern"].endswith("'arboretum.seedbank.curator''s_note'")


class TestListTablesFreshness:
    """`detail: true` carries the verdict `dbprint list` buckets a table into."""

    def test_a_table_inside_its_threshold_is_live(self, primary_conn: ConnectionConfig) -> None:
        hour_ago = (datetime.now(UTC) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        _edit_manifest_entries(primary_conn, arboretum__seedbank__taxon={"profiled_at": hour_ago})

        entry = _detail(primary_conn)["arboretum.seedbank.taxon"]

        assert entry["freshness"] == "live"
        assert entry["max_age_days"] == 1
        assert 0 < entry["age_days"] < 0.1

    def test_a_table_past_its_threshold_is_stale(self, primary_conn: ConnectionConfig) -> None:
        ten_days_ago = (datetime.now(UTC) - timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
        _edit_manifest_entries(
            primary_conn,
            arboretum__seedbank__vault={"profiled_at": ten_days_ago, "max_age_days": 7},
        )

        entry = _detail(primary_conn)["arboretum.seedbank.vault"]

        assert entry["freshness"] == "stale"
        assert entry["max_age_days"] == 7
        assert 9.9 < entry["age_days"] < 10.1

    def test_an_unreadable_stamp_is_dormant_with_no_age(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        _edit_manifest_entries(
            primary_conn,
            arboretum__seedbank__taxon={"profiled_at": "not a timestamp"},
        )

        entry = _detail(primary_conn)["arboretum.seedbank.taxon"]

        assert entry["freshness"] == "dormant"
        assert entry["age_days"] is None

    def test_a_refused_threshold_carries_its_reason_and_no_verdict(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        _edit_manifest_entries(primary_conn, arboretum__seedbank__taxon={"max_age_days": -1})

        entries = _detail(primary_conn)
        refused = entries["arboretum.seedbank.taxon"]

        assert "freshness" not in refused
        assert "max_age_days is -1" in refused["threshold_error"]
        assert entries["arboretum.seedbank.vault"]["freshness"] == "stale"

    def test_a_size_gated_threshold_is_warned_about(self, primary_conn: ConnectionConfig) -> None:
        _edit_manifest_entries(primary_conn, arboretum__seedbank__taxon={"max_age_days": None})
        gated = replace(
            primary_conn,
            rules=(
                RuleConfig(
                    match=RuleMatch(tables=("arboretum.seedbank.taxon",), min_rows=10),
                    profile={"freshness": {"max_age_days": 3}},
                ),
            ),
        )

        result = _dict_result(_state_for(gated), "list_tables", {"detail": True})

        assert len(result["warnings"]) == 1
        assert "arboretum.seedbank.taxon" in result["warnings"][0]
        assert "min_rows" in result["warnings"][0]


class TestSearchColumnsText:
    """`text` reads what a human wrote about a column, not only what the column is called."""

    def _annotate(self, conn: ConnectionConfig) -> None:
        table_dir = conn.output / conn.name / "arboretum" / "seedbank" / "collector"
        (table_dir / "statistics.annotations.yaml").write_text(
            "format_version: 1\n"
            "columns:\n"
            "  street_address:\n"
            "    note: Where to send correspondence.\n",
        )
        manifest_path = conn.output / conn.name / "manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text())
        manifest["tables"]["arboretum.seedbank.collector"]["artifacts"][
            "statistics_annotations"
        ] = "statistics.annotations.yaml"
        manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=False))

    def test_a_note_mentioning_the_text_matches_a_column_named_otherwise(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        self._annotate(primary_conn)

        result = _dict_result(
            _state_for(primary_conn),
            "search_columns",
            {"text": "correspondence"},
        )

        assert [(m["table"], m["column"]) for m in result["matches"]] == [
            ("arboretum.seedbank.collector", "street_address"),
        ]
        assert result["matches"][0]["annotation"] == "Where to send correspondence."

        shouted = _dict_result(
            _state_for(primary_conn),
            "search_columns",
            {"text": "CORRESPONDENCE"},
        )

        assert shouted["matches"] == result["matches"]

    def test_a_per_value_note_match_carries_the_matching_values(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        result = _dict_result(_state_for(primary_conn), "search_columns", {"text": "no-treatment"})

        match = next(m for m in result["matches"] if m["column"] == "medium")

        assert match["table"] == "arboretum.seedbank.germination_trial"
        assert [entry["value"] for entry in match["value_notes"]] == ["control"]

    def test_text_is_anded_with_the_other_filters(self, primary_conn: ConnectionConfig) -> None:
        result = _dict_result(
            _state_for(primary_conn),
            "search_columns",
            {"text": "email", "pattern": "institution_*"},
        )

        assert [m["column"] for m in result["matches"]] == ["institution_email"]


def _reject_on_the_collector(conn: ConnectionConfig, columns: dict[str, Any]) -> None:
    root = conn.output / conn.name
    manifest_path = root / "manifest.yaml"
    manifest = yaml.safe_load(manifest_path.read_text())
    entry = manifest["tables"]["arboretum.seedbank.collector"]
    entry["artifacts"]["statistics_annotations"] = "statistics.annotations.yaml"
    manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=False))
    (root / entry["path"] / "statistics.annotations.yaml").write_text(
        yaml.safe_dump({"format_version": 1, "columns": columns}),
    )


def _collector_columns(result: dict[str, Any]) -> set[str]:
    return {m["column"] for m in result["matches"] if m["table"] == "arboretum.seedbank.collector"}


class TestSearchColumns:
    def test_match_carries_the_fields_it_was_filtered_on(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        """A sensitivity/redacted/candidate_key sweep must return the matched category, not
        just a bare column name - the same evidence-carrying pattern `looks_like` already has."""

        state = _state_for(primary_conn)
        result = _dict_result(state, "search_columns", {"pattern": "email"})
        match = next(m for m in result["matches"] if m["column"] == "email")

        assert match["sensitivity"] == "contact"
        assert match["redacted"] == "mask"
        assert match["candidate_key"] is True

    def test_a_rejected_candidate_key_matches_false_and_never_true(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        _reject_on_the_collector(primary_conn, {"email": {"rejected": ["candidate_key"]}})
        state = _state_for(primary_conn)
        unique = _dict_result(state, "search_columns", {"candidate_key": True})
        not_unique = _dict_result(state, "search_columns", {"candidate_key": False})
        by_name = _dict_result(state, "search_columns", {"pattern": "email"})
        match = next(m for m in by_name["matches"] if m["column"] == "email")

        assert "email" not in _collector_columns(unique)
        assert "phone" in _collector_columns(unique)
        assert "email" in _collector_columns(not_unique)
        assert "candidate_key" not in match
        assert match["sensitivity"] == "contact"

    def test_a_rejected_pattern_and_detection_match_no_filter(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        _reject_on_the_collector(
            primary_conn,
            {"email": {"note": "a field station inbox", "rejected": ["looks_like", "sensitivity"]}},
        )
        state = _state_for(primary_conn)
        pattern = _dict_result(state, "search_columns", {"looks_like": "email"})
        detected = _dict_result(state, "search_columns", {"sensitivity": "contact"})
        by_name = _dict_result(state, "search_columns", {"pattern": "email"})
        match = next(m for m in by_name["matches"] if m["column"] == "email")

        assert _collector_columns(pattern) == {"institution_email"}
        assert "email" not in _collector_columns(detected)
        assert "phone" in _collector_columns(detected)
        assert {"looks_like", "sampled", "matched", "sensitivity"} & set(match) == set()
        assert (match["redacted"], match["annotation"]) == ("mask", "a field station inbox")

    def test_a_missing_path_key_still_resolves_the_table(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        manifest_path = primary_conn.output / primary_conn.name / "manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text())
        del manifest["tables"]["arboretum.seedbank.collector"]["path"]
        manifest_path.write_text(yaml.safe_dump(manifest))

        state = _state_for(primary_conn)
        result = _dict_result(state, "search_columns", {"pattern": "email"})

        assert any(m["column"] == "email" for m in result["matches"])
        assert "arboretum.seedbank.collector" not in result.get("unreadable_tables", [])

    def test_an_annotated_column_carries_its_annotation(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        """arboretum.seedbank.collector ships with no statistics.annotations.yaml for real."""

        import yaml

        table_dir = primary_conn.output / primary_conn.name / "arboretum" / "seedbank" / "collector"
        (table_dir / "statistics.annotations.yaml").write_text(
            yaml.safe_dump(
                {"format_version": 1, "columns": {"email": {"note": "always lowercase"}}},
            ),
        )
        manifest_path = primary_conn.output / primary_conn.name / "manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text())
        manifest["tables"]["arboretum.seedbank.collector"]["artifacts"][
            "statistics_annotations"
        ] = "statistics.annotations.yaml"
        manifest_path.write_text(yaml.safe_dump(manifest))

        state = _state_for(primary_conn)
        result = _dict_result(state, "search_columns", {"pattern": "email"})
        match = next(m for m in result["matches"] if m["column"] == "email")

        assert match["annotation"] == "always lowercase"

    def test_an_unannotated_column_carries_no_annotation_key(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        state = _state_for(primary_conn)
        result = _dict_result(state, "search_columns", {"pattern": "email"})
        match = next(m for m in result["matches"] if m["column"] == "email")

        assert "annotation" not in match

    def test_a_stale_annotation_key_on_a_table_is_not_a_match(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        """A table has statistics, so a key naming a dropped column is stale, not a column."""

        import yaml

        table_dir = primary_conn.output / primary_conn.name / "arboretum" / "seedbank" / "collector"
        (table_dir / "statistics.annotations.yaml").write_text(
            yaml.safe_dump(
                {"format_version": 1, "columns": {"not_a_real_column": {"note": "stale"}}},
            ),
        )
        manifest_path = primary_conn.output / primary_conn.name / "manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text())
        manifest["tables"]["arboretum.seedbank.collector"]["artifacts"][
            "statistics_annotations"
        ] = "statistics.annotations.yaml"
        manifest_path.write_text(yaml.safe_dump(manifest))

        state = _state_for(primary_conn)
        result = _dict_result(state, "search_columns", {"pattern": "*"})

        assert not any(m["column"] == "not_a_real_column" for m in result["matches"])

    def test_a_views_annotated_column_is_reachable_with_no_statistics(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        """A plain view has no statistics.yaml - its annotation is the only column name known."""

        import yaml

        manifest_path = primary_conn.output / primary_conn.name / "manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text())
        manifest["tables"]["public.active_v"] = {
            "type": "view",
            "path": "public/active_v",
            "artifacts": {
                "ddl": "ddl.sql",
                "statistics_annotations": "statistics.annotations.yaml",
            },
            "columns": 1,
            "profiled_at": manifest["tables"]["arboretum.seedbank.collector"]["profiled_at"],
        }
        manifest_path.write_text(yaml.safe_dump(manifest))
        view_dir = primary_conn.output / primary_conn.name / "public" / "active_v"
        view_dir.mkdir(parents=True)
        (view_dir / "ddl.sql").write_text("CREATE VIEW public.active_v AS SELECT shelf_location;\n")
        (view_dir / "statistics.annotations.yaml").write_text(
            yaml.safe_dump(
                {
                    "format_version": 1,
                    "columns": {"shelf_location": {"note": "snapshot at query time"}},
                },
            ),
        )

        state = _state_for(primary_conn)
        result = _dict_result(state, "search_columns", {"pattern": "shelf_location"})
        match = next(m for m in result["matches"] if m["table"] == "public.active_v")

        assert match["column"] == "shelf_location"
        assert match["annotation"] == "snapshot at query time"
        assert match["sql_type"] == ""
        assert match["classification"] == ""

    def test_a_scoped_match_carries_row_count_and_rows_scanned(
        self,
        scoped_conn: ConnectionConfig,
    ) -> None:
        _narrow_the_seeded_read(scoped_conn, rows_scanned=2)

        state = _state_for(scoped_conn)
        result = _dict_result(state, "search_columns", {"pattern": "email"})
        match = next(m for m in result["matches"] if m["column"] == "email")

        assert match["row_count"] == 5
        assert match["rows_scanned"] == 2
        assert "describe the rows scanned, not the table" in result["notes"]["scope"]
        assert "MAY be multiplied by row_count / rows_scanned" in result["notes"]["scope"]
        assert "under scope.filter nothing rescales" in result["notes"]["scope"]


class TestRepliesExplainTheFieldsTheyCarry:
    """A field that appears only in some replies is explained in the reply that carries it."""

    def test_a_looks_like_match_explains_its_draw(self, primary_conn: ConnectionConfig) -> None:
        result = _dict_result(_state_for(primary_conn), "search_columns", {"looks_like": "email"})

        assert "matched of sampled values" in result["notes"]["sampled"]


class TestGetManifest:
    def test_returns_parsed_dict(self, primary_conn: ConnectionConfig) -> None:
        state = _state_for(primary_conn)
        result = _dict_result(state, "get_manifest", {})
        assert result["format_version"] == 1
        assert "arboretum.seedbank.collector" in result["tables"]


class TestGetDiff:
    def test_returns_parsed_diff(self, primary_conn: ConnectionConfig) -> None:
        state = _state_for(primary_conn)
        result = _dict_result(state, "get_diff", {})
        assert result["format_version"] == 1
        assert result["target"]["source"] == "live_database"

    def test_a_relationship_event_about_a_rejected_edge_is_withheld(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        root = primary_conn.output / primary_conn.name
        trial = "arboretum.seedbank.germination_trial"
        manifest_path = root / "manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text())
        manifest["tables"][trial]["artifacts"]["relationships_annotations"] = (
            "relationships.annotations.yaml"
        )
        manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=False))
        edge = {
            "source_table": trial,
            "source_column": ["collector_id"],
            "target_table": "arboretum.seedbank.collector",
            "target_column": ["collector_id"],
        }
        (root / "arboretum/seedbank/germination_trial/relationships.annotations.yaml").write_text(
            yaml.safe_dump(
                {
                    "format_version": 1,
                    "refers_to": [
                        {
                            "column": edge["source_column"],
                            "target_table": edge["target_table"],
                            "target_column": edge["target_column"],
                            "verdict": "rejected",
                        },
                    ],
                },
            ),
        )
        diff = yaml.safe_load((root / "diff.yaml").read_text())
        diff["changes"] = [
            {"kind": "relationship_added", **edge, "detection": "inferred"},
            {
                "kind": "relationship_added",
                **edge,
                "source_column": ["taxon_id"],
                "target_table": "arboretum.seedbank.taxon",
                "target_column": ["taxon_id"],
                "detection": "inferred",
            },
        ]
        diff["summary"] = {**diff.get("summary", {}), "relationships_changed": 2}
        (root / "diff.yaml").write_text(yaml.safe_dump(diff, sort_keys=False))

        result = _dict_result(_state_for(primary_conn), "get_diff", {})

        assert [c["source_column"] for c in result["changes"]] == [["taxon_id"]]
        assert result["summary"]["relationships_changed"] == 1
        assert result["total"] == 1

    def test_a_relationship_event_about_a_declared_edge_stays_whatever_the_verdict(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        root = primary_conn.output / primary_conn.name
        trial = "arboretum.seedbank.germination_trial"
        table_dir = root / "arboretum/seedbank/germination_trial"
        manifest_path = root / "manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text())
        manifest["tables"][trial]["artifacts"]["relationships_annotations"] = (
            "relationships.annotations.yaml"
        )
        manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=False))
        address = {
            "column": ["collector_id"],
            "target_table": "arboretum.seedbank.collector",
            "target_column": ["collector_id"],
        }
        relationships = yaml.safe_load((table_dir / "relationships.yaml").read_text())
        relationships["refers_to"] = [
            e for e in relationships.get("refers_to") or [] if e.get("column") != ["collector_id"]
        ] + [{**address, "detection": "declared"}]
        (table_dir / "relationships.yaml").write_text(
            yaml.safe_dump(relationships, sort_keys=False),
        )
        (table_dir / "relationships.annotations.yaml").write_text(
            yaml.safe_dump(
                {"format_version": 1, "refers_to": [{**address, "verdict": "rejected"}]},
            ),
        )
        diff = yaml.safe_load((root / "diff.yaml").read_text())
        diff["changes"] = [
            {
                "kind": "relationship_added",
                "source_table": trial,
                "source_column": address["column"],
                "target_table": address["target_table"],
                "target_column": address["target_column"],
                "detection": "declared",
            },
        ]
        diff["summary"] = {**diff.get("summary", {}), "relationships_changed": 1}
        (root / "diff.yaml").write_text(yaml.safe_dump(diff, sort_keys=False))

        result = _dict_result(_state_for(primary_conn), "get_diff", {})

        assert [c["source_column"] for c in result["changes"]] == [["collector_id"]]
        assert result["summary"]["relationships_changed"] == 1

    def test_a_statistic_event_on_a_rejected_field_is_withheld(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        _reject_on_the_collector(primary_conn, {"email": {"rejected": ["looks_like"]}})
        root = primary_conn.output / primary_conn.name
        event = {
            "kind": "statistic_changed",
            "table": "arboretum.seedbank.collector",
            "column": "email",
        }
        diff = yaml.safe_load((root / "diff.yaml").read_text())
        diff["changes"] = [
            {**event, "stat": "inferred.looks_like", "before": "email", "after": "url"},
            {**event, "stat": "cardinality", "before": 400, "after": 380, "delta": -20},
            {
                **event,
                "part": ".host",
                "stat": "inferred.looks_like",
                "before": "url",
                "after": "ip",
            },
            {
                **event,
                "column": "phone",
                "stat": "inferred.looks_like",
                "before": "phone",
                "after": "ip",
            },
        ]
        diff["summary"] = {**diff.get("summary", {}), "statistics_drifted": 4}
        (root / "diff.yaml").write_text(yaml.safe_dump(diff, sort_keys=False))

        result = _dict_result(_state_for(primary_conn), "get_diff", {})

        assert [(c["column"], c.get("part"), c["stat"]) for c in result["changes"]] == [
            ("email", None, "cardinality"),
            ("email", ".host", "inferred.looks_like"),
            ("phone", None, "inferred.looks_like"),
        ]
        assert result["summary"]["statistics_drifted"] == 3
        assert result["total"] == 3


class TestRedactedColumnParity:
    """`get_table_context` and `dbprint context` render a redacted column identically.

    `arboretum.seedbank.collector.email` carries `redacted: mask`, its values already `[redacted]`.
    """

    def test_the_tool_renders_no_fabricated_literal(self, primary_conn: ConnectionConfig) -> None:
        state = _state_for(primary_conn)
        result = dispatch(
            state,
            "get_table_context",
            {"table": "arboretum.seedbank.collector", "format": "md"},
        )
        assert isinstance(result, str)
        row = next(line for line in result.splitlines() if line.startswith("| email |"))

        assert "NULL" not in row
        assert "redacted: mask" in row


class TestGetReference:
    """Depends on no connection or print - `_state_for` is never called here."""

    _EMPTY_STATE = ServedConnections(served={}, default=None)

    def test_unknown_document_raises(self) -> None:
        with pytest.raises(McpError):
            dispatch(self._EMPTY_STATE, "get_reference", {"document": "readme"})

    def test_no_section_and_a_section_both_resolve(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """`_read` monkeypatched past the editable-install packaging gap; dispatch runs for real."""

        from dbprint.mcp import reference as reference_module

        monkeypatch.setattr(
            reference_module,
            "_read",
            lambda document: "## 1. One\n\nBody one.\n\n## 2. Two\n\nBody two.\n",
        )

        tree = dispatch(self._EMPTY_STATE, "get_reference", {"document": "spec"})
        assert isinstance(tree, str)
        assert "Body one." not in tree
        assert "1. One" in tree
        assert "2. Two" in tree

        section = dispatch(
            self._EMPTY_STATE,
            "get_reference",
            {"document": "spec", "section": "1"},
        )
        assert isinstance(section, str)
        assert "Body one." in section
        assert "Body two." not in section

    def test_a_verbatim_spec_ref_citation_resolves_through_dispatch(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A `section` copied straight off a finding's `spec_ref` resolves through `dispatch`."""

        from dbprint.mcp import reference as reference_module

        monkeypatch.setattr(reference_module, "_read", lambda document: "## 1. One\n\nBody.\n")

        section = dispatch(
            self._EMPTY_STATE,
            "get_reference",
            {"document": "spec", "section": "§1"},
        )
        assert "Body." in section

    def test_a_section_longer_than_a_page_pages_and_rejoins_exactly(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from dbprint.mcp import reference as reference_module

        body = "".join(f"Line {i} of a long leaf section.\n" for i in range(3_000))
        document = f"## 1. One\n\n{body}\n## 2. Two\n\nBody two.\n"
        monkeypatch.setattr(reference_module, "_read", lambda document_: document)

        text_pages = _mcp_pages.pages(
            self._EMPTY_STATE,
            "get_reference",
            {"document": "spec", "section": "1"},
        )

        assert len(text_pages) > 1
        assert all(len(page) <= 20_000 for page in text_pages)
        assert _mcp_pages.joined(text_pages) == f"## 1. One\n\n{body}"


class TestResolveValueReadsTheStatisticsItWasPromised:
    """A broken statistics file reports as broken, never as an unknown column (MCP.md 4.7)."""

    @staticmethod
    def _statistics_path(conn: ConnectionConfig, table_dir: str) -> Any:
        return conn.output / conn.name / table_dir / "statistics.yaml"

    def test_a_corrupt_statistics_file_is_a_parse_error(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        self._statistics_path(primary_conn, "arboretum/seedbank/taxon").write_text(
            "columns: [unbalanced\n",
        )

        with pytest.raises(McpError) as excinfo:
            dispatch(
                _state_for(primary_conn),
                "resolve_value",
                {"table": "arboretum.seedbank.taxon", "column": "rank", "text": "genus"},
            )

        assert "YAML parse error" in excinfo.value.detail
        assert "not found" not in excinfo.value.detail

    def test_an_absent_statistics_file_names_the_manifest_reference(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        self._statistics_path(primary_conn, "arboretum/seedbank/taxon").unlink()

        with pytest.raises(McpError) as excinfo:
            dispatch(
                _state_for(primary_conn),
                "resolve_value",
                {"table": "arboretum.seedbank.taxon", "column": "rank", "text": "genus"},
            )

        assert "manifest references statistics.yaml but file is absent" in excinfo.value.detail

    def test_an_annotations_file_off_its_schema_names_the_bad_field(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        path = primary_conn.output / primary_conn.name / "arboretum/seedbank/germination_trial"
        (path / "statistics.annotations.yaml").write_text("format_version: 1\ncolumns: [medium]\n")

        with pytest.raises(McpError) as excinfo:
            dispatch(
                _state_for(primary_conn),
                "resolve_value",
                {
                    "table": "arboretum.seedbank.germination_trial",
                    "column": "medium",
                    "text": "control",
                },
            )

        assert excinfo.value.code == -32603
        assert excinfo.value.detail.endswith(
            "statistics.annotations.yaml: does not match its schema (SPEC 2.7): columns: "
            "['medium'] is not of type 'object'",
        )

    def test_a_numeric_list_is_a_sample_until_it_equals_its_exact_cardinality(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        """SPEC 2.2.5: no `values_coverage` on a numeric column; `frequencies.listed` decides."""

        path = self._statistics_path(primary_conn, "arboretum/seedbank/germination_trial")
        arguments = {"table": "arboretum.seedbank.germination_trial", "column": "sown_count"}
        short = _dict_result(
            _state_for(primary_conn),
            "resolve_value",
            {**arguments, "text": "20"},
        )

        assert short["coverage"] is None
        assert short["exhaustive"] is False
        assert "not evidence" in short["sample_caveat"]
        assert "domain" not in short

        statistics = yaml.safe_load(path.read_text())
        column = statistics["columns"]["sown_count"]
        column["cardinality"] = column["frequencies"]["listed"]
        column["cardinality_method"] = "exact"
        path.write_text(yaml.safe_dump(statistics))

        result = _dict_result(
            _state_for(primary_conn),
            "resolve_value",
            {"table": "arboretum.seedbank.germination_trial", "column": "sown_count", "text": "20"},
        )

        assert result["coverage"] is None
        assert result["exhaustive"] is True
        assert "sample_caveat" not in result
        assert len(result["domain"]) == column["frequencies"]["listed"]


_SCOPE_BLOCK = {"rows_scanned": 2, "filter": "id < 3"}


class TestAScopedFileIsReadAsScopedWhicheverSignalItCarries:
    """The block decides and the echo alone still scopes (SPEC 2.2.8)."""

    @staticmethod
    def _scope(conn: ConnectionConfig, *, block: bool, echo: bool, scanned: int = 2) -> None:
        path = conn.output / conn.name / "public" / "curator" / "statistics.yaml"
        statistics = yaml.safe_load(path.read_text())
        email = statistics["columns"]["email"]
        email.update(classification="categorical", cardinality=2, values_coverage=1.0)
        email["values"] = [{"value": "open", "count": 1}, {"value": "closed", "count": 1}]

        if scanned == 0:
            email.update(cardinality=0, values=[])

        email["parts"] = {
            ".state": {
                "classification": "categorical",
                "occurrences": scanned,
                "null_count": 0,
                "cardinality": len(email["values"]),
                "values": email["values"],
                "values_coverage": 1.0,
            },
        }

        if block:
            statistics["scope"] = {**_SCOPE_BLOCK, "rows_scanned": scanned}

        if echo:
            for column in statistics["columns"].values():
                column["rows_scanned"] = scanned

        path.write_text(yaml.safe_dump(statistics))

    @staticmethod
    def _resolve(conn: ConnectionConfig, text: str) -> dict[str, Any]:
        return _dict_result(
            _state_for(conn),
            "resolve_value",
            {"table": "public.curator", "column": "email", "text": text},
        )

    @pytest.mark.parametrize(
        ("block", "echo", "reply_block"),
        [(True, True, _SCOPE_BLOCK), (True, False, _SCOPE_BLOCK), (False, True, {})],
        ids=["block-and-echo", "echo-stripped", "echo-without-block"],
    )
    @pytest.mark.parametrize(("text", "match"), [("refunded", "none"), ("OPEN", "stored")])
    def test_resolve_value_is_the_scanned_domain(
        self,
        scoped_conn: ConnectionConfig,
        block: bool,
        echo: bool,
        reply_block: dict[str, Any],
        text: str,
        match: str,
    ) -> None:
        self._scope(scoped_conn, block=block, echo=echo)

        reply = self._resolve(scoped_conn, text)

        assert (reply["match"], reply["exhaustive"]) == (match, False)
        assert (reply["scope"], reply["row_count"]) == (reply_block, 5)
        assert "the list is the whole domain over the rows scanned" in reply["sample_caveat"]

    @pytest.mark.parametrize(
        ("block", "echo"),
        [(True, False), (False, True)],
        ids=["echo-stripped", "echo-without-block"],
    )
    def test_search_columns_and_the_notes_stay_qualified(
        self,
        scoped_conn: ConnectionConfig,
        block: bool,
        echo: bool,
    ) -> None:
        self._scope(scoped_conn, block=block, echo=echo)
        state = _state_for(scoped_conn)

        matches = _dict_result(state, "search_columns", {"candidate_key": True})["matches"]
        md = dispatch(state, "get_table_context", {"table": "public.curator", "format": "md"})

        assert [m["column"] for m in matches if "scope" in m] == ["id"]
        assert isinstance(md, str)
        assert "values (complete over the rows scanned): 'open' (50%), 'closed' (50%)" in md
        assert "candidate key over the rows scanned" in md

    def test_an_empty_scan_is_unavailable_and_lists_nothing(
        self,
        scoped_conn: ConnectionConfig,
    ) -> None:
        self._scope(scoped_conn, block=True, echo=True, scanned=0)

        reply = self._resolve(scoped_conn, "open")
        md = dispatch(
            _state_for(scoped_conn),
            "get_table_context",
            {"table": "public.curator", "format": "md"},
        )

        assert (reply["match"], reply["exhaustive"], reply["row_count"]) == (
            "unavailable",
            False,
            5,
        )
        assert reply["scope"]["rows_scanned"] == 0
        assert "domain" not in reply
        assert "no rows" in reply["reason"]
        assert isinstance(md, str)
        assert "values (complete over the rows scanned): none" in md


class TestATableWhoseScanReadNoRow:
    @staticmethod
    def _empty_scan(conn: ConnectionConfig) -> None:
        table_dir = conn.output / conn.name / "public" / "curator"
        path = table_dir / "statistics.yaml"
        statistics = yaml.safe_load(path.read_text())
        statistics["scope"] = {"rows_scanned": 0, "filter": "id < 0"}
        statistics["columns"] = {}
        path.write_text(yaml.safe_dump(statistics))
        (table_dir / "statistics.annotations.yaml").write_text(
            yaml.safe_dump({"format_version": 1, "columns": {"email": {"note": "login address"}}}),
        )
        manifest_path = conn.output / conn.name / "manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text())
        manifest["tables"]["public.curator"]["artifacts"]["statistics_annotations"] = (
            "statistics.annotations.yaml"
        )
        manifest_path.write_text(yaml.safe_dump(manifest))

    @pytest.mark.parametrize(
        "arguments",
        [
            pytest.param({"column": "email"}, id="a column"),
            pytest.param({"column": "email", "part": ".state"}, id="a part"),
            pytest.param({"column": "never_a_column"}, id="a name the table lacks"),
        ],
    )
    def test_resolve_value_is_unavailable_for_any_column_and_part(
        self,
        scoped_conn: ConnectionConfig,
        arguments: dict[str, str],
    ) -> None:
        self._empty_scan(scoped_conn)

        reply = _dict_result(
            _state_for(scoped_conn),
            "resolve_value",
            {"table": "public.curator", "text": "open", **arguments},
        )

        assert (reply["match"], reply["exhaustive"], reply["row_count"]) == (
            "unavailable",
            False,
            5,
        )
        assert reply["scope"]["rows_scanned"] == 0
        assert "no rows" in reply["reason"]

    def test_search_columns_names_the_table_and_still_finds_its_annotated_column(
        self,
        scoped_conn: ConnectionConfig,
    ) -> None:
        self._empty_scan(scoped_conn)

        reply = _dict_result(_state_for(scoped_conn), "search_columns", {"pattern": "*"})

        assert reply["unscanned_tables"] == ["public.curator"]
        assert "unscanned_tables" in reply["notes"]
        assert [(m["column"], m["sql_type"], m["annotation"]) for m in reply["matches"]] == [
            ("email", "", "login address"),
        ]


class TestAnUnwalkableManifestEntry:
    """One entry that is not a mapping drops its own table and nothing else, in both modes."""

    @staticmethod
    def _corrupt_one(conn: ConnectionConfig) -> tuple[str, list[str]]:
        path = conn.output / conn.name / "manifest.yaml"
        manifest = yaml.safe_load(path.read_text())
        broken, *rest = sorted(manifest["tables"])
        manifest["tables"][broken] = "garbage"
        path.write_text(yaml.safe_dump(manifest))

        return broken, rest

    @pytest.mark.parametrize("detail", [True, False])
    def test_the_other_tables_are_listed(
        self,
        primary_conn: ConnectionConfig,
        detail: bool,
    ) -> None:
        broken, rest = self._corrupt_one(primary_conn)
        reply = _dict_result(_state_for(primary_conn), "list_tables", {"detail": detail})
        listed = [t["table"] if detail else t for t in reply["tables"]]

        assert broken not in listed
        assert listed == rest

    def test_a_context_request_for_the_unwalkable_table_names_it_unknown(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        broken, _ = self._corrupt_one(primary_conn)

        with pytest.raises(McpError):
            dispatch(_state_for(primary_conn), "get_table_context", {"table": broken})

    @pytest.mark.parametrize("tool", ["list_tables", "get_manifest"])
    def test_the_example_name_is_never_the_unwalkable_entry(
        self,
        primary_conn: ConnectionConfig,
        tool: str,
    ) -> None:
        broken, _ = self._corrupt_one(primary_conn)
        note = _dict_result(_state_for(primary_conn), tool, {"pattern": "seedbank.*"})["notes"]

        assert "'arboretum.seedbank.accession'" in note["pattern"]
        assert broken not in note["pattern"]


class TestAnnotationsWithoutReadableStatistics:
    def test_search_finds_an_annotated_column_when_statistics_are_corrupt(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        table_dir = primary_conn.output / primary_conn.name / "arboretum" / "seedbank" / "collector"
        manifest_path = primary_conn.output / primary_conn.name / "manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text())
        manifest["tables"]["arboretum.seedbank.collector"]["artifacts"][
            "statistics_annotations"
        ] = "statistics.annotations.yaml"
        manifest_path.write_text(yaml.safe_dump(manifest))
        (table_dir / "statistics.annotations.yaml").write_text(
            yaml.safe_dump(
                {"format_version": 1, "columns": {"email": {"note": "a field station address"}}},
            ),
        )
        (table_dir / "statistics.yaml").write_text("not: valid: yaml: [")

        reply = _dict_result(_state_for(primary_conn), "search_columns", {"text": "field station"})

        assert [(m["table"], m["column"]) for m in reply["matches"]] == [
            ("arboretum.seedbank.collector", "email"),
        ]


def _fail_the_herbarium_table(conn: ConnectionConfig) -> None:
    path = conn.output / conn.name / "manifest.yaml"
    manifest = yaml.safe_load(path.read_text())
    manifest["failed_tables"] = ["arboretum.seedbank.herbarium"]
    path.write_text(yaml.safe_dump(manifest, sort_keys=False))


def _author_the_collector_annotations(conn: ConnectionConfig) -> None:
    TestGetTableContext._author_annotations(conn)


def _declare_no_statistics_artifact_for_taxon(conn: ConnectionConfig) -> None:
    path = conn.output / conn.name / "manifest.yaml"
    manifest = yaml.safe_load(path.read_text())
    del manifest["tables"]["arboretum.seedbank.taxon"]["artifacts"]["statistics"]
    path.write_text(yaml.safe_dump(manifest))


def _write_trial_annotations(text: str):
    def write(conn: ConnectionConfig) -> None:
        trial = conn.output / conn.name / "arboretum/seedbank/germination_trial"
        (trial / "statistics.annotations.yaml").write_text(text)

    return write


def _read_the_file_as_unscoped(conn: ConnectionConfig) -> None:
    TestAScopedFileIsReadAsScopedWhicheverSignalItCarries._scope(conn, block=False, echo=False)


def _columns(reply: dict[str, Any]) -> set[str]:
    return {m["column"] for m in reply["matches"]}


def _pairs(reply: dict[str, Any]) -> set[tuple[str, str]]:
    return {(m["table"], m["column"]) for m in reply["matches"]}


_COLLECTOR = "arboretum.seedbank.collector"
_CONTACT = {"email", "phone", "institution_email"}
_ANY_DETECTION = {
    "logger_ipv4",
    "deployed_at",
    "full_name",
    "email",
    "phone",
    "institution_email",
    "street_address",
    "vernacular_name",
}
_MASKED = {"logger_ipv4", "email", "phone", "institution_email"}
_HERBARIUM = {"table": "arboretum.seedbank.taxon", "column": "rank", "text": "genus"}
_CURATOR_EMAIL = {"table": "public.curator", "column": "email"}

_REPLIES = [
    pytest.param(
        "primary_conn",
        None,
        "search_columns",
        {"pattern": "email"},
        lambda r: next(
            (m["table"], m["classification"]) for m in r["matches"] if m["column"] == "email"
        ),
        (_COLLECTOR, "text"),
        id="an exact name",
    ),
    pytest.param(
        "primary_conn",
        None,
        "search_columns",
        {"pattern": "*"},
        lambda r: {"collector_id", "email"} <= _columns(r),
        True,
        id="a wildcard sweeps the whole print",
    ),
    pytest.param(
        "primary_conn",
        None,
        "search_columns",
        {"pattern": "hired_on", "classification": "categorical"},
        lambda r: r["matches"],
        [],
        id="filters AND: the classification excludes the pattern's match",
    ),
    pytest.param(
        "primary_conn",
        None,
        "search_columns",
        {"pattern": "hired_on", "classification": "temporal"},
        _columns,
        {"hired_on"},
        id="filters AND: both hold",
    ),
    pytest.param(
        "primary_conn",
        None,
        "search_columns",
        {"classification": "text"},
        lambda r: (_COLLECTOR, "email") in _pairs(r),
        True,
        id="the pattern is optional",
    ),
    pytest.param(
        "primary_conn",
        None,
        "search_columns",
        {"sql_type": "uuid"},
        _columns,
        {"collector_id"},
        id="an SQL type",
    ),
    pytest.param(
        "primary_conn",
        None,
        "search_columns",
        {"candidate_key": True},
        lambda r: (
            (_COLLECTOR, "email") in _pairs(r),
            (_COLLECTOR, "institution") not in _pairs(r),
        ),
        (True, True),
        id="a candidate key",
    ),
    pytest.param(
        "primary_conn",
        None,
        "search_columns",
        {"candidate_key": False},
        lambda r: (
            (_COLLECTOR, "postal_code") in _pairs(r),
            ("arboretum.fixture.shape_probe", "calibration_box") not in _pairs(r),
        ),
        (True, True),
        id="not a key means tested and confirmed, not no verdict",
    ),
    pytest.param(
        "scoped_conn",
        None,
        "search_columns",
        {"candidate_key": False},
        lambda r: ("public.curator", "email") in _pairs(r),
        True,
        id="not a key still matches a measured column with no inferred block",
    ),
    pytest.param(
        "primary_conn",
        None,
        "search_columns",
        {"looks_like": "uuid", "pattern": "collector_id"},
        lambda r: next(
            (m["looks_like"], m["sampled"], m["matched"])
            for m in r["matches"]
            if m["table"] == _COLLECTOR
        ),
        ("uuid", 400, 400),
        id="a looks_like verdict carries its evidence",
    ),
    pytest.param(
        "primary_conn",
        None,
        "search_columns",
        {"sensitivity": "contact"},
        _columns,
        _CONTACT,
        id="a sensitivity category",
    ),
    pytest.param(
        "primary_conn",
        None,
        "search_columns",
        {"sensitivity": "*"},
        lambda r: (_columns(r), "collector_id" in _columns(r)),
        (_ANY_DETECTION, False),
        id="a sensitivity wildcard sweeps every detection, not an absence",
    ),
    pytest.param(
        "primary_conn",
        None,
        "search_columns",
        {"redacted": "mask"},
        _columns,
        _MASKED,
        id="a redaction primitive",
    ),
    pytest.param(
        "primary_conn",
        None,
        "search_columns",
        {"classification": "nope"},
        lambda r: r["matches"],
        [],
        id="an unknown filter value is an empty result, not an error",
    ),
    pytest.param(
        "primary_conn",
        None,
        "get_table_context",
        {
            "table": _COLLECTOR,
            "format": "json",
            "include_stats": False,
            "include_relationships": False,
        },
        lambda r: ("statistics" in r, "relationships" in r, "ddl" in r),
        (False, False, True),
        id="the include flags leave statistics and relationships out",
    ),
    pytest.param(
        "primary_conn",
        "annotations",
        "get_table_context",
        {"table": _COLLECTOR, "format": "json", "include_annotations": False},
        lambda r: "annotations" in r,
        False,
        id="include_annotations false leaves the authored notes out",
    ),
    *[
        pytest.param(
            "primary_conn",
            setup,
            tool,
            arguments,
            lambda r: ("pattern" in r.get("notes", {}), r["total"], "notes" in r),
            (False, total, False),
            id=f"{tool}: {label} carries no pattern note",
        )
        for tool in ("list_tables", "get_manifest")
        for setup, arguments, total, label in (
            (None, {}, 10, "no pattern"),
            (None, {"pattern": "*.seedbank.*"}, 9, "a matching pattern"),
        )
    ],
    pytest.param(
        "primary_conn",
        "failed",
        "get_manifest",
        {"pattern": "*herbarium"},
        lambda r: (r["total"], r["failed_tables"], "notes" in r),
        (0, ["arboretum.seedbank.herbarium"], False),
        id="a pattern matching only a failed table is no miss",
    ),
    pytest.param(
        "primary_conn",
        None,
        "list_tables",
        {"detail": True},
        lambda r: set(r["notes"]),
        {"freshness"},
        id="a detailed listing explains freshness",
    ),
    pytest.param(
        "primary_conn",
        None,
        "list_tables",
        {"detail": True},
        lambda r: "warnings" in r,
        False,
        id="a listing with no size gate carries no warnings",
    ),
    pytest.param(
        "primary_conn",
        None,
        "list_tables",
        {"pattern": "seedbank.*", "detail": True},
        lambda r: set(r["notes"]),
        {"freshness", "pattern"},
        id="a detailed listing keeps freshness beside the pattern note",
    ),
    pytest.param(
        "primary_conn",
        None,
        "search_columns",
        {"sensitivity": "contact"},
        lambda r: "sensitivity" in r["notes"],
        True,
        id="a sensitivity search says a miss is no clearance",
    ),
    pytest.param(
        "primary_conn",
        None,
        "search_columns",
        {"pattern": "rank"},
        lambda r: "notes" in r,
        False,
        id="a plain search carries no notes",
    ),
    pytest.param(
        "primary_conn",
        None,
        "get_diff",
        {},
        lambda r: (
            {"changes", "unevaluated_tables"} <= set(r["notes"]),
            r["summary"]["unevaluated_tables"] > 0,
        ),
        (True, True),
        id="a diff says what a missing drift event means",
    ),
    pytest.param(
        "primary_conn",
        "no_statistics_artifact",
        "resolve_value",
        _HERBARIUM,
        lambda r: r["match"],
        "unavailable",
        id="a table declaring no statistics artifact is unavailable",
    ),
    pytest.param(
        "scoped_conn",
        "unscoped",
        "resolve_value",
        {**_CURATOR_EMAIL, "text": "refunded"},
        lambda r: (r["match"], r["exhaustive"], "scope" in r),
        ("none", True, False),
        id="an unscoped file carries no scope",
    ),
    pytest.param(
        "scoped_conn",
        "unscoped",
        "resolve_value",
        {**_CURATOR_EMAIL, "part": ".state", "text": "refunded"},
        lambda r: (r["match"], r["exhaustive"], "scope" in r),
        ("none", True, False),
        id="an unscoped file's part carries no scope",
    ),
    pytest.param(
        "scoped_conn",
        "unscoped",
        "search_columns",
        {"pattern": "email.state"},
        lambda r: next(
            ("scope" in m, "rows_scanned" in m) for m in r["matches"] if m.get("part") == ".state"
        ),
        (False, False),
        id="an unscoped file's part match carries no scope",
    ),
]

_SETUPS = {
    "annotations": _author_the_collector_annotations,
    "failed": _fail_the_herbarium_table,
    "no_statistics_artifact": _declare_no_statistics_artifact_for_taxon,
    "unscoped": _read_the_file_as_unscoped,
}


@pytest.mark.parametrize(("fixture", "setup", "tool", "arguments", "shows", "expected"), _REPLIES)
def test_a_reply_carries_what_its_arguments_ask_for(
    request: pytest.FixtureRequest,
    fixture: str,
    setup: str | None,
    tool: str,
    arguments: dict[str, Any],
    shows: Any,
    expected: Any,
) -> None:
    conn = request.getfixturevalue(fixture)

    if setup is not None:
        _SETUPS[setup](conn)

    assert shows(_dict_result(_state_for(conn), tool, arguments)) == expected


_TAXON = {"table": "arboretum.seedbank.taxon"}
_TRIAL = {"table": "arboretum.seedbank.germination_trial", "column": "medium", "text": "control"}

_REFUSALS = [
    pytest.param(
        None,
        "get_table_context",
        {},
        -32602,
        ["requires 'table'"],
        [],
        id="a missing key",
    ),
    pytest.param(None, "list_tables", {"pattern": 7}, -32602, ["string"], [], id="a wrong type"),
    pytest.param(
        None,
        "get_table_context",
        {**_TAXON, "format": "yml"},
        -32602,
        ["'md'"],
        [],
        id="a value outside an enum names the accepted set",
    ),
    pytest.param(
        None,
        "get_table_context",
        {**_TAXON, "format": 7},
        -32602,
        ["format"],
        ["'md'"],
        id="a non-string where an enum is declared is a type fault",
    ),
    pytest.param(
        None,
        "get_table_context",
        {**_TAXON, "purpose": "explain"},
        -32602,
        ["purpose"],
        [],
        id="an unknown purpose",
    ),
    pytest.param(
        None,
        "get_diff",
        {"kind": "colum_added"},
        -32602,
        ["column_added"],
        [],
        id="a misspelled change kind is refused by the packaged enum",
    ),
    pytest.param(
        None,
        "resolve_value",
        {"table": "arboretum.seedbank.taxon", "column": "rank"},
        -32602,
        ["text"],
        [],
        id="a missing resolve_value text",
    ),
    pytest.param(
        None,
        "get_reference",
        {"document": "spec", "section": ""},
        -32602,
        ["section", "non-empty"],
        ["not found"],
        id="an empty section is malformed, not the table of contents",
    ),
    pytest.param(
        None,
        "get_table_context",
        {"table": "public.missing"},
        -32602,
        ["missing"],
        [],
        id="an unknown table",
    ),
    pytest.param(
        None,
        "resolve_value",
        {"table": "seedbank.nowhere", "column": "rank", "text": "genus"},
        -32602,
        ["nowhere"],
        [],
        id="an unknown table in resolve_value",
    ),
    pytest.param(
        _write_trial_annotations("columns: {medium: [\n"),
        "resolve_value",
        _TRIAL,
        -32603,
        ["statistics.annotations.yaml", "YAML parse error"],
        [],
        id="a corrupt annotations file is a parse error, not a silent loss of its notes",
    ),
    pytest.param(
        _write_trial_annotations("- medium\n"),
        "resolve_value",
        _TRIAL,
        -32603,
        ["statistics.annotations.yaml"],
        [],
        id="an annotations file whose root is a list is refused",
    ),
    pytest.param(
        None,
        "get_table_context",
        {**_TAXON, "format": "MD", "purpose": "QUERY"},
        None,
        [],
        [],
        id="format and purpose fold case",
    ),
]


@pytest.mark.parametrize(("setup", "tool", "arguments", "code", "names", "never_names"), _REFUSALS)
def test_a_call_the_tool_cannot_serve_is_refused_by_kind_and_subject(
    primary_conn: ConnectionConfig,
    setup: Any,
    tool: str,
    arguments: dict[str, Any],
    code: int | None,
    names: list[str],
    never_names: list[str],
) -> None:
    if setup is not None:
        setup(primary_conn)

    if code is None:
        assert isinstance(dispatch(_state_for(primary_conn), tool, arguments), str)

        return

    with pytest.raises(McpError) as caught:
        dispatch(_state_for(primary_conn), tool, arguments)

    assert caught.value.code == code
    assert all(subject in caught.value.detail for subject in names)
    assert not any(subject in caught.value.detail for subject in never_names)


class TestTheGuideIsServedByHeading:
    _STATE = ServedConnections(served={}, default=None)

    def test_the_heading_tree_and_a_heading_resolve_case_insensitively(self) -> None:
        tree = dispatch(self._STATE, "get_reference", {"document": "guide"})
        text = dispatch(
            self._STATE,
            "get_reference",
            {"document": "guide", "section": "VOCABULARY"},
        )

        assert isinstance(tree, str)
        assert "  - Vocabulary" in tree
        assert isinstance(text, str)
        assert text.startswith("## Vocabulary")
        assert "## Fields that are easy to misread" not in text

    @pytest.mark.parametrize(
        ("document", "section"),
        [("spec", "9.9"), ("guide", "No such heading")],
    )
    def test_an_unknown_section_lists_the_valid_ones_in_a_stable_order(
        self,
        document: str,
        section: str,
    ) -> None:
        with pytest.raises(McpError) as caught:
            dispatch(self._STATE, "get_reference", {"document": document, "section": section})

        listed = ast.literal_eval(caught.value.detail.split("Available: ", 1)[1])

        assert section in caught.value.detail
        assert len(listed) > 1
        assert listed == (
            sorted(listed)
            if document == "guide"
            else sorted(listed, key=lambda number: [int(part) for part in number.split(".")])
        )
