"""Resource URI parsing + enumeration + reading per MCP.md 3."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from dbprint.config import ConnectionConfig
from dbprint.mcp import McpError, ServedConnections, enumerate_for, list_page, parse_uri, read
from dbprint.mcp import resources as resources_module
from dbprint.mcp.resources import ReadResult, ReferenceRef, ResourceRef


@pytest.mark.parametrize(
    ("uri", "expected"),
    [
        ("dbprint://primary/manifest", ResourceRef("primary", "manifest", None)),
        ("dbprint://primary/diff", ResourceRef("primary", "diff", None)),
        ("dbprint://primary/reading", ResourceRef("primary", "reading", None)),
        (
            "dbprint://primary/manifest_annotations",
            ResourceRef("primary", "manifest_annotations", None),
        ),
        ("dbprint://primary/public.curator/ddl", ResourceRef("primary", "ddl", "public.curator")),
        (
            "dbprint://primary/arboretum.seedbank.accession/statistics",
            ResourceRef("primary", "statistics", "arboretum.seedbank.accession"),
        ),
        (
            "dbprint://primary/public.curator/description",
            ResourceRef("primary", "description", "public.curator"),
        ),
        (
            "dbprint://primary/public.curator/statistics_annotations",
            ResourceRef("primary", "statistics_annotations", "public.curator"),
        ),
        (
            "dbprint://primary/public.curator/relationships_annotations",
            ResourceRef("primary", "relationships_annotations", "public.curator"),
        ),
        pytest.param(
            "dbprint://reference/manifest",
            ResourceRef("reference", "manifest", None),
            id="a connection literally named reference is unambiguous",
        ),
        ("dbprint:///reference/spec", ReferenceRef(document="spec")),
        ("dbprint:///reference/assertions", ReferenceRef(document="assertions")),
        ("http://primary/manifest", None),
        ("dbprint://primary/public.curator/unknownkind", None),
        ("dbprint:///reference/readme", None),
        pytest.param(
            "dbprint:///public.curator/ddl",
            None,
            id="an empty authority smuggles no table read through the reference form",
        ),
    ],
)
def test_a_uri_parses_to_its_reference_or_is_malformed(
    uri: str,
    expected: ResourceRef | ReferenceRef | None,
) -> None:
    if expected is None:
        with pytest.raises(McpError):
            parse_uri(uri)
    else:
        assert parse_uri(uri) == expected


class TestEnumerate:
    def test_manifest_diff_and_reading_are_listed(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        state = ServedConnections(served={"production": primary_conn}, default="production")
        entries = enumerate_for(state)
        uris = [e.uri for e in entries]
        assert "dbprint://production/manifest" in uris
        assert "dbprint://production/diff" in uris
        assert "dbprint://production/reading" in uris
        assert uris[:2] == ["dbprint:///reference/spec", "dbprint:///reference/assertions"]

    def test_manifest_diff_and_reading_still_listed_when_never_generated(
        self,
        tmp_path: Path,
    ) -> None:
        """MCP.md 3.3 gates the connection-level resources on the connection being served, not on
        a print existing - a never-generated connection sits on the same continuum as a dry run.
        """

        empty_conn = ConnectionConfig(
            name="empty",
            adapter="postgres",
            output=tmp_path / "prints",
        )
        state = ServedConnections(served={"empty": empty_conn}, default="empty")

        entries = enumerate_for(state)
        connection_entries = {e.uri for e in entries if e.uri.startswith("dbprint://empty/")}

        assert connection_entries == {
            "dbprint://empty/manifest",
            "dbprint://empty/diff",
            "dbprint://empty/reading",
        }

        for uri in connection_entries:
            with pytest.raises(McpError):
                read(state, uri)

    def test_the_two_reference_documents_are_listed_exactly_once_each(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        state = ServedConnections(served={"production": primary_conn}, default="production")
        entries = enumerate_for(state)
        uris = [e.uri for e in entries]

        assert uris.count("dbprint:///reference/spec") == 1
        assert uris.count("dbprint:///reference/assertions") == 1

        served_nothing = {e.uri for e in enumerate_for(ServedConnections(served={}, default=None))}

        assert served_nothing == {"dbprint:///reference/spec", "dbprint:///reference/assertions"}


class TestRead:
    @pytest.mark.parametrize(
        ("configured", "said"),
        [
            pytest.param(
                frozenset(),
                "not in .dbprint.yaml",
                id="a name the project never configured",
            ),
            pytest.param(
                frozenset({"production", "nonexistent"}),
                "configured but not served",
                id="a configured name this server was not started with",
            ),
        ],
    )
    def test_read_unknown_connection_raises(
        self,
        primary_conn: ConnectionConfig,
        configured: frozenset[str],
        said: str,
    ) -> None:
        state = ServedConnections(
            served={"production": primary_conn},
            default="production",
            configured=configured,
        )

        with pytest.raises(McpError) as caught:
            read(state, "dbprint://nonexistent/manifest")

        assert caught.value.code == -32602
        assert said in caught.value.detail

    def test_read_unknown_table_raises(self, primary_conn: ConnectionConfig) -> None:
        state = ServedConnections(served={"production": primary_conn}, default="production")

        with pytest.raises(McpError):
            read(state, "dbprint://production/public.missing/ddl")

    def test_declared_but_missing_is_distinguishable_from_never_declared(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        """A broken promise and a kind the manifest never made are different failures."""

        print_root = primary_conn.output / primary_conn.name
        (print_root / "arboretum" / "seedbank" / "collector" / "statistics.yaml").unlink()

        manifest_path = print_root / "manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text())
        del manifest["tables"]["arboretum.fixture.shape_probe"]["artifacts"]["relationships"]
        manifest_path.write_text(yaml.safe_dump(manifest))

        state = ServedConnections(served={"production": primary_conn}, default="production")

        with pytest.raises(McpError) as missing:
            read(state, "dbprint://production/arboretum.seedbank.collector/statistics")

        with pytest.raises(McpError) as undeclared:
            read(state, "dbprint://production/arboretum.fixture.shape_probe/relationships")

        assert missing.value.code == -32603
        assert "file is absent" in missing.value.detail
        assert undeclared.value.code == -32602
        assert "is not declared" in undeclared.value.detail

    def test_a_yaml_resource_that_does_not_parse_is_an_internal_error_naming_its_file(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        path = primary_conn.output / primary_conn.name / "arboretum" / "seedbank" / "collector"
        (path / "statistics.yaml").write_text("not: valid: yaml: [")
        state = ServedConnections(served={"production": primary_conn}, default="production")

        with pytest.raises(McpError) as caught:
            read(state, "dbprint://production/arboretum.seedbank.collector/statistics")

        assert caught.value.code == -32603
        assert "statistics.yaml" in caught.value.detail

    def test_read_is_fresh_on_every_call(self, primary_conn: ConnectionConfig) -> None:
        state = ServedConnections(served={"production": primary_conn}, default="production")
        ddl_path = (
            primary_conn.output
            / primary_conn.name
            / "arboretum"
            / "seedbank"
            / "collector"
            / "ddl.sql"
        )
        first = read(state, "dbprint://production/arboretum.seedbank.collector/ddl")
        ddl_path.write_text("CREATE TABLE different (x int);\n")
        second = read(state, "dbprint://production/arboretum.seedbank.collector/ddl")
        assert first.content != second.content
        assert "different" in second.content

    def test_read_reference_document_needs_no_connection(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """`_read` is monkeypatched past the editable-install packaging gap, so this proves
        `read()`'s dispatch rather than the packaging lookup."""

        from dbprint.mcp import reference as reference_module

        monkeypatch.setattr(reference_module, "_read", lambda document: f"# {document} body\n")

        state = ServedConnections(served={}, default=None)
        result = read(state, "dbprint:///reference/spec")

        assert result.mime_type == "text/markdown"
        assert result.content == "# spec body\n"


_OPTIONAL_KINDS = [
    pytest.param(
        "arboretum.seedbank.vault",
        "description",
        "description.md",
        "text/markdown",
        "Cold-storage vaults where accessions are shelved.\n",
        id="description",
    ),
    pytest.param(
        "arboretum.seedbank.collector",
        "statistics_annotations",
        "statistics.annotations.yaml",
        "application/yaml",
        "format_version: 1\ncolumns: {email: note}\n",
        id="statistics_annotations",
    ),
    pytest.param(
        "arboretum.seedbank.collector",
        "relationships_annotations",
        "relationships.annotations.yaml",
        "application/yaml",
        "format_version: 1\nrefers_to: []\n",
        id="relationships_annotations",
    ),
    pytest.param(
        None,
        "manifest_annotations",
        "manifest.annotations.yaml",
        "application/yaml",
        "format_version: 1\nnotes: warehouse-wide fact\n",
        id="manifest_annotations",
    ),
]


@pytest.mark.parametrize(("table", "kind", "filename", "mime_type", "content"), _OPTIONAL_KINDS)
def test_an_optional_kind_is_listed_and_read_only_once_authored(
    primary_conn: ConnectionConfig,
    table: str | None,
    kind: str,
    filename: str,
    mime_type: str,
    content: str,
) -> None:
    root = primary_conn.output / primary_conn.name
    manifest_path = root / "manifest.yaml"
    manifest = yaml.safe_load(manifest_path.read_text())
    entry = manifest if table is None else manifest["tables"][table]
    artifacts = entry if table is None else entry["artifacts"]
    directory = root if table is None else root / table.replace(".", "/")
    uri = (
        f"dbprint://production/{kind}" if table is None else f"dbprint://production/{table}/{kind}"
    )
    state = ServedConnections(served={"production": primary_conn}, default="production")

    artifacts.pop(kind, None)
    (directory / filename).unlink(missing_ok=True)
    manifest_path.write_text(yaml.safe_dump(manifest))

    assert uri not in {e.uri for e in enumerate_for(state)}

    with pytest.raises(McpError) as never_declared:
        read(state, uri)

    artifacts[kind] = filename
    manifest_path.write_text(yaml.safe_dump(manifest))

    with pytest.raises(McpError) as declared_missing:
        read(state, uri)

    (directory / filename).write_text(content)
    result = read(state, uri)

    assert (never_declared.value.code, declared_missing.value.code) == (-32602, -32603)
    assert "is optional and not authored" in never_declared.value.detail
    assert "file is absent" in declared_missing.value.detail
    assert uri in {e.uri for e in enumerate_for(state)}
    assert (result.mime_type, result.content) == (mime_type, content)


@pytest.mark.parametrize(
    ("uri", "mime_type"),
    [
        ("dbprint://production/manifest", "application/yaml"),
        ("dbprint://production/diff", "application/yaml"),
        ("dbprint://production/reading", "text/markdown"),
        ("dbprint://production/arboretum.seedbank.collector/ddl", "application/sql"),
        ("dbprint://production/arboretum.seedbank.collector/statistics", "application/yaml"),
        ("dbprint://production/arboretum.seedbank.collector/relationships", "application/yaml"),
    ],
)
def test_each_resource_is_served_with_its_documented_mime_type(
    primary_conn: ConnectionConfig,
    uri: str,
    mime_type: str,
) -> None:
    state = ServedConnections(served={"production": primary_conn}, default="production")

    assert read(state, uri).mime_type == mime_type


class TestAWronglyShapedManifestIsAnErrorNotACrash:
    """A manifest that parses but no reader can walk must error (MCP.md 8), not crash."""

    @pytest.mark.parametrize(
        "body",
        [
            "- one\n- two\n",
            "just a string\n",
            "format_version: 1\ntables:\n  - public.curator\n",
            "format_version: 1\ntables:\n",
        ],
    )
    def test_reading_a_table_resource_raises_a_protocol_error(
        self,
        primary_conn: ConnectionConfig,
        body: str,
    ) -> None:
        (primary_conn.output / primary_conn.name / "manifest.yaml").write_text(body)
        state = ServedConnections({"production": primary_conn}, default="production")

        with pytest.raises(McpError):
            read(state, "dbprint://production/arboretum.seedbank.collector/ddl")

    def test_enumeration_lists_the_connection_without_its_tables(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        """The manifest URI stays; no table URI is guessed from a manifest no reader can walk."""

        (primary_conn.output / primary_conn.name / "manifest.yaml").write_text("- one\n- two\n")
        state = ServedConnections({"production": primary_conn}, default="production")
        uris = [r.uri for r in enumerate_for(state) if r.uri.startswith("dbprint://production/")]

        assert "dbprint://production/manifest" in uris
        assert not any("arboretum." in uri for uri in uris)

    def test_an_entry_that_is_not_a_mapping_is_skipped_not_fatal(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        import yaml

        manifest_path = primary_conn.output / primary_conn.name / "manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text())
        manifest["tables"]["seedbank.herbarium"] = "not an entry"
        manifest_path.write_text(yaml.safe_dump(manifest))
        state = ServedConnections({"production": primary_conn}, default="production")
        uris = [r.uri for r in enumerate_for(state)]

        assert any("arboretum.seedbank.collector" in uri for uri in uris)
        assert not any("seedbank.herbarium" in uri for uri in uris)


_TRIAL = "arboretum.seedbank.germination_trial"
_COLLECTOR = "arboretum.seedbank.collector"


def _reject_the_trial_collector_edge(conn: ConnectionConfig) -> Path:
    """Reject `germination_trial.collector_id -> collector.collector_id`, an inferred edge."""

    root = conn.output / conn.name
    manifest_path = root / "manifest.yaml"
    manifest = yaml.safe_load(manifest_path.read_text())
    manifest["tables"][_TRIAL]["artifacts"]["relationships_annotations"] = (
        "relationships.annotations.yaml"
    )
    manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=False))
    path = root / "arboretum/seedbank/germination_trial/relationships.annotations.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "format_version": 1,
                "refers_to": [
                    {
                        "column": ["collector_id"],
                        "target_table": _COLLECTOR,
                        "target_column": ["collector_id"],
                        "verdict": "rejected",
                    },
                ],
            },
        ),
    )

    return path


def _state(conn: ConnectionConfig) -> ServedConnections:
    return ServedConnections(served={conn.name: conn}, default=conn.name)


class TestTheRelationshipsResourceWithholdsRejectedEdges:
    """SPEC 2.7.2: the served graph drops a rejected edge from both sides; the file keeps it."""

    def test_the_referencers_resource_drops_the_refers_to_entry(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        _reject_the_trial_collector_edge(primary_conn)
        state = _state(primary_conn)
        served = yaml.safe_load(read(state, f"dbprint://production/{_TRIAL}/relationships").content)
        on_disk = (
            primary_conn.output
            / "production/arboretum/seedbank/germination_trial/relationships.yaml"
        )

        assert _COLLECTOR not in [e["target_table"] for e in served["refers_to"]]
        assert _COLLECTOR in on_disk.read_text()
        assert served["refers_to"]

    def test_the_targets_resource_drops_the_referenced_by_entry(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        _reject_the_trial_collector_edge(primary_conn)
        state = _state(primary_conn)
        uri = f"dbprint://production/{_COLLECTOR}/relationships"
        served = yaml.safe_load(read(state, uri).content)

        assert _TRIAL not in [e["referencer_table"] for e in served.get("referenced_by") or []]

    def test_a_table_no_rejection_touches_is_served_byte_for_byte(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        _reject_the_trial_collector_edge(primary_conn)
        state = _state(primary_conn)
        path = primary_conn.output / "production/arboretum/seedbank/taxon/relationships.yaml"

        assert read(
            state,
            "dbprint://production/arboretum.seedbank.taxon/relationships",
        ).content == (path.read_text())


def _diff_with_two_edge_events(conn: ConnectionConfig) -> Path:
    path = conn.output / conn.name / "diff.yaml"
    diff = yaml.safe_load(path.read_text())
    event = {"kind": "relationship_added", "source_table": _TRIAL, "detection": "inferred"}
    diff["changes"] = [
        {
            **event,
            "source_column": ["collector_id"],
            "target_table": _COLLECTOR,
            "target_column": ["collector_id"],
        },
        {
            **event,
            "source_column": ["taxon_id"],
            "target_table": "arboretum.seedbank.taxon",
            "target_column": ["taxon_id"],
        },
    ]
    diff["summary"] = {**diff.get("summary", {}), "relationships_changed": 2}
    path.write_text(yaml.safe_dump(diff, sort_keys=False))

    return path


class TestTheDiffResourceWithholdsRejectedEdges:
    """SPEC 2.7.2: the served diff carries no relationship event about a rejected edge."""

    def test_the_event_is_dropped_and_the_summary_counts_what_is_left(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        on_disk = _diff_with_two_edge_events(primary_conn)
        _reject_the_trial_collector_edge(primary_conn)
        served = yaml.safe_load(read(_state(primary_conn), "dbprint://production/diff").content)

        assert [c["source_column"] for c in served["changes"]] == [["taxon_id"]]
        assert served["summary"]["relationships_changed"] == 1
        assert "collector_id" in on_disk.read_text()

    def test_with_no_rejection_the_diff_is_served_byte_for_byte(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        on_disk = _diff_with_two_edge_events(primary_conn)

        assert (
            read(_state(primary_conn), "dbprint://production/diff").content == on_disk.read_text()
        )


def _reject_the_collector_email(conn: ConnectionConfig, rejected: list[str]) -> Path:
    root = conn.output / conn.name
    manifest_path = root / "manifest.yaml"
    manifest = yaml.safe_load(manifest_path.read_text())
    manifest["tables"][_COLLECTOR]["artifacts"]["statistics_annotations"] = (
        "statistics.annotations.yaml"
    )
    manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=False))
    path = root / "arboretum/seedbank/collector/statistics.annotations.yaml"
    path.write_text(
        yaml.safe_dump({"format_version": 1, "columns": {"email": {"rejected": rejected}}}),
    )

    return path


class TestTheStatisticsResourceWithholdsRejectedFields:
    """SPEC 2.7.1: the served statistics drop a rejected inferred field; the file keeps it."""

    def test_the_field_and_the_keys_beside_it_are_dropped(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        _reject_the_collector_email(primary_conn, ["looks_like"])
        served = yaml.safe_load(
            read(_state(primary_conn), f"dbprint://production/{_COLLECTOR}/statistics").content,
        )
        on_disk = primary_conn.output / "production/arboretum/seedbank/collector/statistics.yaml"

        assert served["columns"]["email"]["inferred"] == {
            "candidate_key": True,
            "sensitivity": "contact",
        }
        assert served["columns"]["phone"]["inferred"]["looks_like"] == "phone"
        assert served["columns"]["email"]["redacted"] == "mask"
        assert "looks_like: email" in on_disk.read_text()

    def test_a_table_no_rejection_touches_is_served_byte_for_byte(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        uri = f"dbprint://production/{_COLLECTOR}/statistics"
        unannotated = read(_state(primary_conn), uri)
        _reject_the_collector_email(primary_conn, ["epoch_unit"])
        served = read(_state(primary_conn), uri)

        assert (served.content, served.version) == (unannotated.content, unannotated.version)


class TestTheDiffResourceWithholdsRejectedFields:
    """SPEC 2.7.1: the served diff carries no event on a rejected inferred field."""

    def test_the_event_is_dropped_and_statistics_drifted_counts_what_is_left(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        path = primary_conn.output / primary_conn.name / "diff.yaml"
        diff = yaml.safe_load(path.read_text())
        event = {"kind": "statistic_changed", "table": _COLLECTOR, "column": "email"}
        diff["changes"] = [
            {**event, "stat": "inferred.sensitivity", "before": "contact", "after": None},
            {**event, "stat": "null_rate", "before": 0.0, "after": 0.01, "delta": 0.01},
        ]
        diff["summary"] = {**diff.get("summary", {}), "statistics_drifted": 2}
        path.write_text(yaml.safe_dump(diff, sort_keys=False))
        _reject_the_collector_email(primary_conn, ["sensitivity"])
        served = yaml.safe_load(read(_state(primary_conn), "dbprint://production/diff").content)

        assert [c["stat"] for c in served["changes"]] == ["null_rate"]
        assert served["summary"]["statistics_drifted"] == 1
        assert "inferred.sensitivity" in path.read_text()


@pytest.mark.parametrize(
    ("rejects", "path"),
    [
        (_reject_the_trial_collector_edge, f"{_TRIAL}/relationships"),
        (
            lambda conn: (_diff_with_two_edge_events(conn), _reject_the_trial_collector_edge(conn))[
                1
            ],
            "diff",
        ),
        (
            lambda conn: _reject_the_collector_email(conn, ["sensitivity"]),
            f"{_COLLECTOR}/statistics",
        ),
    ],
    ids=["relationships", "diff", "statistics"],
)
def test_editing_what_a_resource_withholds_moves_its_version(
    primary_conn: ConnectionConfig,
    rejects: Any,
    path: str,
) -> None:
    verdicts = rejects(primary_conn)
    state = _state(primary_conn)
    uri = f"dbprint://production/{path}"
    before = read(state, uri).version

    verdicts.write_text(verdicts.read_text() + "# reviewed again\n")

    assert read(state, uri).version != before


class TestPagedReads:
    """MCP.md 3.4: a resource larger than a page is read page by page through its URI."""

    @staticmethod
    def _wide_statistics(conn: ConnectionConfig) -> Path:
        path = conn.output / conn.name / "arboretum" / "seedbank" / "taxon" / "statistics.yaml"
        path.write_text(path.read_text() + "".join(f"# field note {i}\n" for i in range(3_000)))

        return path

    def test_every_page_fits_and_the_pages_rebuild_the_file_exactly(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        path = self._wide_statistics(primary_conn)
        state = ServedConnections(served={"production": primary_conn}, default="production")
        uri = "dbprint://production/arboretum.seedbank.taxon/statistics"
        first = read(state, uri)
        rest = [
            read(state, f"{uri}?page={n}&version={first.version}")
            for n in range(2, first.pages + 1)
        ]

        assert first.pages > 1
        assert all(len(page.content) <= 20_000 for page in [first, *rest])
        assert _less_lines(uri, [first, *rest], "# next_page: ") == path.read_text()

    def test_a_line_longer_than_a_page_splits_and_still_rebuilds(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        path = (
            primary_conn.output / primary_conn.name / "arboretum" / "seedbank" / "vault" / "ddl.sql"
        )
        path.write_text(path.read_text() + "-- " + "x" * 45_000 + "\n")
        state = ServedConnections(served={"production": primary_conn}, default="production")
        uri = "dbprint://production/arboretum.seedbank.vault/ddl"
        first = read(state, uri)
        pages = [first] + [
            read(state, f"{uri}?page={n}&version={first.version}")
            for n in range(2, first.pages + 1)
        ]

        assert first.pages >= 3
        assert _less_lines(uri, pages, "-- next_page: ") == path.read_text()

    @pytest.mark.parametrize(
        ("digests", "version"),
        [(["before", "during", "after", "after"], "after"), (["a", "b", "c", "d"], None)],
        ids=["settles-on-a-reread", "keeps-changing"],
    )
    def test_a_file_rewritten_during_the_read_is_read_again_until_it_settles(
        self,
        primary_conn: ConnectionConfig,
        monkeypatch: pytest.MonkeyPatch,
        digests: list[str],
        version: str | None,
    ) -> None:
        sequence = iter(digests)
        monkeypatch.setattr(resources_module.paging, "files_digest", lambda _paths: next(sequence))
        state = ServedConnections(served={"production": primary_conn}, default="production")
        uri = "dbprint://production/arboretum.seedbank.vault/ddl"

        if version is not None:
            assert read(state, uri).version == version
        else:
            with pytest.raises(McpError) as caught:
                read(state, uri)

            assert "changed" in caught.value.detail

    @pytest.mark.parametrize(
        ("query", "detail"),
        [
            ("page=0", "pages run 1 to 1"),
            ("page=99", "pages run 1 to 1"),
            ("page=x", "pages run 1 to 1"),
            ("page=\u00b2", "pages run 1 to 1"),
            ("page=\u0663", "pages run 1 to 1"),
            ("offset=2", "does not match"),
        ],
    )
    def test_a_page_or_a_query_key_the_resource_has_none_of_is_refused(
        self,
        primary_conn: ConnectionConfig,
        query: str,
        detail: str,
    ) -> None:
        state = ServedConnections(served={"production": primary_conn}, default="production")

        with pytest.raises(McpError) as caught:
            read(state, f"dbprint://production/arboretum.seedbank.vault/ddl?{query}")

        assert caught.value.code == -32602
        assert detail in caught.value.detail

    @pytest.mark.parametrize(("width", "pages"), [(19_950, 1), (20_000, 1), (20_001, 2)])
    def test_a_text_at_the_bound_is_one_page_and_one_past_it_is_two(
        self,
        primary_conn: ConnectionConfig,
        width: int,
        pages: int,
    ) -> None:
        path = (
            primary_conn.output / primary_conn.name / "arboretum" / "seedbank" / "vault" / "ddl.sql"
        )
        base = path.read_text() + '-- "quoted" \\ caf\u00e9\n'
        filler = width - (len(json.dumps(base, ensure_ascii=False)) - 2) - len("-- \\n")
        text = base + "-- " + "x" * filler + "\n"
        path.write_text(text)
        state = ServedConnections(served={"production": primary_conn}, default="production")
        uri = "dbprint://production/arboretum.seedbank.vault/ddl"
        first = read(state, uri)
        served = [first] + [
            read(state, f"{uri}?page={n}&version={first.version}")
            for n in range(2, first.pages + 1)
        ]

        assert len(json.dumps(text, ensure_ascii=False)) - 2 == width
        assert first.pages == pages
        assert all(
            len(json.dumps(page.content, ensure_ascii=False)) - 2 <= 20_000 for page in served
        )

    def test_a_version_the_file_has_moved_past_is_refused(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        path = self._wide_statistics(primary_conn)
        state = ServedConnections(served={"production": primary_conn}, default="production")
        uri = "dbprint://production/arboretum.seedbank.taxon/statistics"
        version = read(state, uri).version
        path.write_text(path.read_text() + "# one more\n")

        with pytest.raises(McpError) as caught:
            read(state, f"{uri}?page=2&version={version}")

        assert caught.value.code == -32602
        assert "changed" in caught.value.detail

    def test_a_later_page_without_a_version_is_refused(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        self._wide_statistics(primary_conn)
        state = ServedConnections(served={"production": primary_conn}, default="production")

        with pytest.raises(McpError) as caught:
            read(state, "dbprint://production/arboretum.seedbank.taxon/statistics?page=2")

        assert caught.value.code == -32602
        assert "version" in caught.value.detail
        assert "next_page" in caught.value.detail

    @pytest.mark.parametrize(
        ("kind", "line"),
        [
            ("yaml", r"\n# next_page: (\S+)\Z"),
            ("markdown", r"\n<!-- next_page: (\S+) -->\Z"),
            ("sql", r"\n-- next_page: (\S+)\Z"),
        ],
    )
    def test_following_each_next_page_line_reaches_every_page(
        self,
        primary_conn: ConnectionConfig,
        monkeypatch: pytest.MonkeyPatch,
        kind: str,
        line: str,
    ) -> None:
        table = primary_conn.output / primary_conn.name / "arboretum" / "seedbank"

        if kind == "yaml":
            uri = "dbprint://production/arboretum.seedbank.taxon/statistics"
            source = self._wide_statistics(primary_conn).read_text()
        elif kind == "markdown":
            from dbprint.mcp import reference as reference_module

            uri = "dbprint:///reference/spec"
            source = "".join(f"Line {i} of a long reference.\n" for i in range(3_000))
            monkeypatch.setattr(reference_module, "_read", lambda document: source)
        else:
            uri = "dbprint://production/arboretum.seedbank.vault/ddl"
            path = table / "vault" / "ddl.sql"
            source = path.read_text() + "".join(f"-- padding {i:05d}\n" for i in range(3_000))
            path.write_text(source)

        state = ServedConnections(served={"production": primary_conn}, default="production")
        pages = [read(state, uri)]

        while (found := re.search(line, pages[-1].content)) is not None:
            pages.append(read(state, found.group(1)))

        assert pages[0].pages > 1
        assert [page.page for page in pages] == list(range(1, pages[0].pages + 1))
        assert "".join(re.sub(line, "", page.content) for page in pages) == source

    @pytest.mark.parametrize(
        ("spelled", "named"),
        [
            (
                "dbprint://production/arboretum.seedbank.taxon/statistics?page=1",
                "dbprint://production/arboretum.seedbank.taxon/statistics",
            ),
            (
                "dbprint://production/arboretum/seedbank/taxon/statistics",
                "dbprint://production/arboretum/seedbank/taxon/statistics",
            ),
        ],
    )
    def test_the_line_names_the_uri_as_the_caller_spelled_it(
        self,
        primary_conn: ConnectionConfig,
        spelled: str,
        named: str,
    ) -> None:
        self._wide_statistics(primary_conn)
        state = ServedConnections(served={"production": primary_conn}, default="production")
        first = read(state, spelled)

        assert first.content.endswith(f"\n# next_page: {named}?page=2&version={first.version}")


class TestPagedEnumeration:
    """MCP.md 3.3: `resources/list` pages under the bound, in its own order."""

    @staticmethod
    def _wide_manifest(conn: ConnectionConfig, tables: int) -> None:
        path = conn.output / conn.name / "manifest.yaml"
        manifest = yaml.safe_load(path.read_text())
        entry = next(iter(manifest["tables"].values()))
        manifest["tables"] = {f"seedbank.t{i:04d}": dict(entry) for i in range(tables)}
        path.write_text(yaml.safe_dump(manifest))

    def test_pages_walk_the_whole_enumeration_in_order(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        self._wide_manifest(primary_conn, 200)
        state = ServedConnections(served={"production": primary_conn}, default="production")
        pages = [list_page(state, None)]

        while pages[-1].next_cursor is not None:
            pages.append(list_page(state, pages[-1].next_cursor))

        assert len(pages) > 1
        assert [e.uri for p in pages for e in p.entries] == [e.uri for e in enumerate_for(state)]

    def test_a_cursor_over_a_rewritten_manifest_is_refused(
        self,
        primary_conn: ConnectionConfig,
    ) -> None:
        self._wide_manifest(primary_conn, 200)
        state = ServedConnections(served={"production": primary_conn}, default="production")
        cursor = list_page(state, None).next_cursor
        self._wide_manifest(primary_conn, 201)

        with pytest.raises(McpError) as caught:
            list_page(state, cursor)

        assert "changed" in caught.value.detail


class TestAConnectionRootFileLinkedOutOfThePrint:
    """A root file read by fixed name is still a path the print supplies (SPEC 2.5)."""

    @staticmethod
    def _link_out(conn: ConnectionConfig, name: str) -> Path:
        path = conn.output / conn.name / name
        outside = conn.output / f"outside-{name}"
        outside.write_text("format_version: 1\nnotes: SENTINEL-OUTSIDE\n", encoding="utf-8")

        if path.exists():
            path.unlink()

        path.symlink_to(outside)

        return path

    @pytest.mark.parametrize(
        ("name", "kind", "message"),
        [
            ("reading.md", "reading", "no reading guide available"),
            ("diff.yaml", "diff", "no diff available"),
            ("manifest.annotations.yaml", "manifest_annotations", "manifest_annotations"),
        ],
    )
    def test_it_reads_as_absent(
        self,
        primary_conn: ConnectionConfig,
        name: str,
        kind: str,
        message: str,
    ) -> None:
        self._link_out(primary_conn, name)
        state = ServedConnections(served={"production": primary_conn}, default="production")

        with pytest.raises(McpError) as excinfo:
            read(state, f"dbprint://production/{kind}")

        assert "SENTINEL" not in excinfo.value.detail
        assert message in excinfo.value.detail or name in excinfo.value.detail

    def test_linked_connection_notes_are_not_listed(self, primary_conn: ConnectionConfig) -> None:
        self._link_out(primary_conn, "manifest.annotations.yaml")
        state = ServedConnections(served={"production": primary_conn}, default="production")

        assert "dbprint://production/manifest_annotations" not in {
            e.uri for e in enumerate_for(state)
        }

    def test_a_linked_manifest_reads_as_malformed(self, primary_conn: ConnectionConfig) -> None:
        path = primary_conn.output / primary_conn.name / "manifest.yaml"
        outside = primary_conn.output / "outside-manifest.yaml"
        outside.write_bytes(path.read_bytes())
        path.unlink()
        path.symlink_to(outside)
        state = ServedConnections(served={"production": primary_conn}, default="production")

        with pytest.raises(McpError) as excinfo:
            read(state, "dbprint://production/manifest")

        assert excinfo.value.code == -32603
        assert "it resolves outside the connection root" in excinfo.value.detail


def _less_lines(uri: str, pages: list[ReadResult], opening: str) -> str:
    lines = [
        f"\n{opening}{uri}?page={n}&version={pages[0].version}" for n in range(2, len(pages) + 1)
    ]

    assert all(page.content.endswith(line) for page, line in zip(pages, lines, strict=False))
    assert opening not in pages[-1].content

    return "".join(
        page.content.removesuffix(line) for page, line in zip(pages, [*lines, ""], strict=True)
    )
