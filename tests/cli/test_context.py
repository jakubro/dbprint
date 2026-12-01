"""dbprint context - CLI command tests."""

from __future__ import annotations

import copy
import json
import re
import shutil
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from dbprint.cli.main import main


PROJECT_YAML = """\
connections:
  production:
    adapter: postgres
    output: prints
"""

TWO_CONNECTION_YAML = """\
connections:
  production:
    adapter: postgres
    output: prints
    auto: true
  staging:
    adapter: postgres
    output: prints
    auto: true
"""

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]")


def _write_project(tmp_path: Path) -> None:
    (tmp_path / ".dbprint.yaml").write_text(PROJECT_YAML)


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def _nest_vault_scope(committed_print: Path) -> None:
    path = committed_print / "production/arboretum/seedbank/vault/statistics.yaml"
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    at = next(n for n, line in enumerate(lines) if line.startswith("row_count:")) + 1
    scope = "scope:\n  rows_scanned: 3\n  filter: kept = true\n  note:\n  - one\n  - two\n"
    path.write_text("".join([*lines[:at], scope, *lines[at:]]), encoding="utf-8")


class TestSelection:
    def test_exact_fqn(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(main, ["context", "arboretum.seedbank.accession"])
        assert result.exit_code == 0
        assert "# Table: arboretum.seedbank.accession" in result.output

    def test_pattern_matches_multiple(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(main, ["context", "arboretum.seedbank.*"])
        assert result.exit_code == 0
        assert "# Table: arboretum.seedbank.accession" in result.output
        assert "# Table: arboretum.seedbank.taxon" in result.output

    def test_all_includes_every_table(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(main, ["context", "--all"])
        assert result.exit_code == 0
        assert "# Table: arboretum.seedbank.accession" in result.output
        assert "# Table: arboretum.seedbank.taxon" in result.output
        assert "# Table: arboretum.fixture.shape_probe" in result.output

    def test_no_match_exact_errors_with_hint(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(main, ["context", "seedbank.accessio"])
        assert result.exit_code != 0
        # Levenshtein hint should propose the closest match
        combined = result.output + (result.stderr or "")
        assert "Did you mean: arboretum.seedbank.accession" in combined

    def test_no_match_pattern_errors(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(main, ["context", "missing.*"])
        assert result.exit_code != 0


class TestFlags:
    def test_no_target_and_no_all_errors(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(main, ["context"])
        assert result.exit_code != 0

    def test_format_json_emits_object(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(
            main,
            ["context", "arboretum.seedbank.accession", "--format", "json"],
        )
        assert result.exit_code == 0
        assert result.output.lstrip().startswith("{")

    def test_no_ddl_omits_ddl_section(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(main, ["context", "arboretum.seedbank.accession", "--no-ddl"])
        assert result.exit_code == 0
        assert "## DDL" not in result.output

    def test_purpose_query_swaps_the_statistics_for_the_value_table(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(
            main,
            ["context", "arboretum.seedbank.accession", "--purpose", "query"],
        )

        assert result.exit_code == 0
        assert "## Column values" in result.output
        assert "## DDL" in result.output
        assert "Cardinality" not in result.output

    def test_no_annotations_omits_annotations_section(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """`arboretum.seedbank.accession` already ships `statistics.annotations.yaml` - nothing to seed."""

        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)

        with_section = CliRunner().invoke(main, ["context", "arboretum.seedbank.accession"])
        assert "## Annotations" in with_section.output

        without_section = CliRunner().invoke(
            main,
            ["context", "arboretum.seedbank.accession", "--no-annotations"],
        )
        assert without_section.exit_code == 0
        assert "## Annotations" not in without_section.output


class TestBudget:
    """`--budget` means the same thing on md, json and yaml."""

    @pytest.mark.parametrize("fmt", ["json", "yaml"])
    def test_a_structured_format_is_truncated_and_carries_the_marker(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
        fmt: str,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        unbudgeted = CliRunner().invoke(
            main,
            ["context", "arboretum.seedbank.accession", "--format", fmt],
        )
        budgeted = CliRunner().invoke(
            main,
            ["context", "arboretum.seedbank.accession", "--format", fmt, "--budget", "20"],
        )

        assert budgeted.exit_code == 0
        assert len(budgeted.output) < len(unbudgeted.output)
        assert "_truncated" in yaml.safe_load(budgeted.output)

    def test_budget_too_small_exits_one_on_json(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(
            main,
            ["context", "--all", "--format", "json", "--budget", "1"],
        )

        assert result.exit_code == 1
        assert "budget too small" in (result.output + (result.stderr or ""))

    def test_budget_too_small_exits_one_on_markdown(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Markdown's per-table truncation-marker-only case must also fail the run, not just
        JSON's - the two formats compute `tables_included` on separate paths.
        """

        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(
            main,
            ["context", "--all", "--budget", "1"],
        )

        assert result.exit_code == 1
        assert "budget too small" in (result.output + (result.stderr or ""))

    def test_unbudgeted_json_is_unchanged(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(
            main,
            ["context", "arboretum.seedbank.accession", "--format", "json"],
        )
        payload = yaml.safe_load(result.output)

        assert result.exit_code == 0
        assert "_truncated" not in payload
        assert "ddl" in payload
        assert "statistics" in payload
        assert "relationships" in payload

    def test_unbudgeted_markdown_is_unchanged(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(
            main,
            ["context", "arboretum.seedbank.accession", "--budget", "6000"],
        )

        assert result.exit_code == 0
        assert "## DDL" in result.output
        assert "## Cardinality" in result.output
        assert "truncated:" not in result.output


class TestOutput:
    def test_output_flag_writes_file(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        out_file = tmp_path / "out.md"
        result = CliRunner().invoke(
            main,
            ["context", "arboretum.seedbank.accession", "--output", str(out_file)],
        )
        assert result.exit_code == 0
        assert out_file.is_file()
        assert "# Table: arboretum.seedbank.accession" in out_file.read_text()

    def test_a_run_that_assembled_nothing_leaves_the_target_alone(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A mistyped FQN would otherwise truncate the file the flag points at."""

        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        out_file = tmp_path / "out.md"
        out_file.write_text("hand-written notes\n")
        result = CliRunner().invoke(
            main,
            ["context", "seedbank.accesion", "--output", str(out_file)],
        )

        assert result.exit_code != 0
        assert out_file.read_text() == "hand-written notes\n"

    def test_a_run_that_assembled_nothing_creates_no_target(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        out_file = tmp_path / "absent.md"
        result = CliRunner().invoke(
            main,
            ["context", "seedbank.accesion", "--output", str(out_file)],
        )

        assert result.exit_code != 0
        assert not out_file.exists()


class TestMissingManifest:
    def test_no_manifest_exits_nonzero(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(main, ["context", "--all"])
        assert result.exit_code != 0


class TestAWronglyShapedPrintDegradesRatherThanFails:
    """`context` assembles what it can and names the file it could not use, not the root."""

    def test_the_message_names_the_file_rather_than_claiming_it_is_absent(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        manifest = committed_print / "production" / "manifest.yaml"
        manifest.write_text("- one\n- two\n")
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(main, ["context", "--all"])

        assert result.exit_code == 1
        assert "no manifest at" not in result.output
        assert str(manifest) in result.output
        assert "list" in result.output or "mapping" in result.output

    def test_a_corrupt_statistics_file_costs_its_own_section_only(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A corrupt statistics.yaml must not abort the whole render, only its own section."""

        _write_project(tmp_path)
        broken = "arboretum.seedbank.accession"
        stats = committed_print / "production" / broken.replace(".", "/") / "statistics.yaml"
        stats.write_text("{ not: valid")
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(main, ["context", "--all"])
        fragments = {
            fragment.splitlines()[0].strip(): fragment
            for fragment in result.stdout.split("# Table: ")[1:]
        }

        assert result.exit_code == 0, result.output
        assert "Cardinality" not in fragments[f"{broken}  (2500 rows, 16 columns)"]
        assert "Cardinality" in fragments["arboretum.seedbank.taxon  (300 rows, 8 columns)"]


class TestCatalogOnlyView:
    """SPEC 2.2.15: a view's context lists columns, never a fabricated cardinality table."""

    def test_columns_listed_no_cardinality_table(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """`arboretum.seedbank.accession_summary` is the print's real catalog-only view (SPEC 2.2.15)."""

        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(main, ["context", "arboretum.seedbank.accession_summary"])

        assert result.exit_code == 0, result.output
        assert "## Columns (not queried)" in result.output
        assert "| accession_code | character varying(24) | text |" in result.output
        assert "| viability_pct | numeric(5,2) | numeric |" in result.output
        assert "Cardinality" not in result.output

    def test_json_format_still_carries_the_raw_marker(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The structured format is a pass-through - the marker itself stays visible there."""

        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(
            main,
            ["context", "arboretum.seedbank.accession_summary", "--format", "json"],
        )
        payload = json.loads(result.output)

        assert result.exit_code == 0, result.output
        assert payload["statistics"]["catalog_only"] is True


class TestTuiRendering:
    """`--tui` colourizes on a terminal; every other path stays the bytes `list`/`diff` share."""

    def test_tui_forces_colour(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(main, ["context", "arboretum.seedbank.taxon", "--tui"])

        assert result.exit_code == 0
        assert "\x1b[" in result.output

    def test_tui_output_strips_to_the_piped_bytes(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        piped = CliRunner().invoke(main, ["context", "arboretum.seedbank.taxon", "--no-tui"])
        tui = CliRunner().invoke(main, ["context", "arboretum.seedbank.taxon", "--tui"])

        assert piped.exit_code == 0
        assert tui.exit_code == 0
        assert _strip_ansi(tui.output) == piped.output

    def test_sql_and_headings_take_distinct_colours(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Pins real syntax highlighting, not just any SGR (`test_tui_forces_colour` covers
        that) - unsets `NO_COLOR`, which `pytest_configure` sets globally for other tests.
        """

        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("NO_COLOR", raising=False)
        result = CliRunner().invoke(main, ["context", "arboretum.seedbank.taxon", "--tui"])
        codes = set(re.findall(r"\x1b\[([0-9;]*)m(?=CREATE)", result.output))
        heading_codes = set(re.findall(r"\x1b\[([0-9;]*)m(?=## )", result.output))

        assert codes, "no SGR code found immediately before CREATE"
        assert heading_codes, "no SGR code found immediately before a heading"
        assert codes.isdisjoint(heading_codes)

    def test_no_tui_matches_the_default(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        default = CliRunner().invoke(main, ["context", "arboretum.seedbank.taxon"])
        no_tui = CliRunner().invoke(main, ["context", "arboretum.seedbank.taxon", "--no-tui"])

        assert "\x1b[" not in default.output
        assert default.output == no_tui.output

    def test_format_json_ignores_tui(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(
            main,
            ["context", "arboretum.seedbank.taxon", "--format", "json", "--tui"],
        )

        assert result.exit_code == 0
        assert "\x1b[" not in result.output
        json.loads(result.output)

    def test_output_flag_ignores_tui(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        out_file = tmp_path / "out.md"
        result = CliRunner().invoke(
            main,
            ["context", "arboretum.seedbank.taxon", "--output", str(out_file), "--tui"],
        )

        assert result.exit_code == 0
        assert "\x1b[" not in out_file.read_text()


class TestSeveralConnections:
    """Two connections answering one FQN: nothing else in a fragment tells them apart."""

    @staticmethod
    def _two_connections(tmp_path: Path, committed_print: Path) -> None:
        shutil.copytree(committed_print / "production", committed_print / "staging")
        (tmp_path / ".dbprint.yaml").write_text(TWO_CONNECTION_YAML)

    def test_each_markdown_chunk_names_its_connection(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self._two_connections(tmp_path, committed_print)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(main, ["context", "arboretum.seedbank.accession"])

        assert result.exit_code == 0
        assert "# Context for connection production (1 table)" in result.output
        assert "# Context for connection staging (1 table)" in result.output

    def test_the_reply_opens_with_one_legend_for_every_connection(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self._two_connections(tmp_path, committed_print)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(main, ["context", "arboretum.seedbank.accession"])

        assert result.exit_code == 0
        assert result.stdout.startswith("## Terms\n\n- ")
        assert result.stdout.count("## Terms") == 1

    def test_json_is_one_array_keyed_by_connection(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self._two_connections(tmp_path, committed_print)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(
            main,
            ["context", "arboretum.seedbank.accession", "--format", "json"],
        )
        payload = json.loads(result.output)

        assert [entry["connection"] for entry in payload] == ["production", "staging"]
        assert [t["table"] for entry in payload for t in entry["tables"]] == [
            "arboretum.seedbank.accession",
            "arboretum.seedbank.accession",
        ]

    def test_yaml_is_one_document_per_connection(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self._two_connections(tmp_path, committed_print)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(
            main,
            ["context", "arboretum.seedbank.accession", "--format", "yaml"],
        )
        documents = list(yaml.safe_load_all(result.output))

        assert [d["connection"] for d in documents] == ["production", "staging"]
        assert all(d["tables"][0]["table"] == "arboretum.seedbank.accession" for d in documents)

    def test_one_connection_gains_neither_a_banner_nor_a_wrapper(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The common case is what every golden and the MCP tool pin."""

        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        markdown = CliRunner().invoke(main, ["context", "arboretum.seedbank.accession"])
        structured = CliRunner().invoke(
            main,
            ["context", "arboretum.seedbank.accession", "--format", "json"],
        )

        assert "# Context for connection" not in markdown.output
        assert json.loads(structured.output)["table"] == "arboretum.seedbank.accession"

    def test_each_entry_carries_its_connection_s_notes_a_lone_table_included(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self._two_connections(tmp_path, committed_print)
        (committed_print / "staging" / "manifest.annotations.yaml").write_text(
            "format_version: 1\nnotes: Every staging timestamp is UTC.\n",
        )
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(
            main,
            ["context", "arboretum.seedbank.accession", "--format", "json"],
        )
        payload = json.loads(result.output)

        assert [list(entry) for entry in payload] == [
            ["connection", "connection_notes", "tables"],
        ] * 2
        assert payload[1]["connection_notes"] == "Every staging timestamp is UTC."
        assert all("connection_notes" not in t for entry in payload for t in entry["tables"])

    def test_one_connection_over_several_tables_is_one_object(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(main, ["context", "arboretum.seedbank.*", "--format", "json"])
        payload = json.loads(result.output)

        assert payload["connection"] == "production"
        assert payload["connection_notes"]
        assert len(payload["tables"]) > 1
        assert all("connection_notes" not in t for t in payload["tables"])


class TestNothingIsKeptAcrossRuns:
    def test_an_annotation_edited_between_two_runs_shows_in_the_second(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        annotations = (
            committed_print / "production/arboretum/seedbank/accession/statistics.annotations.yaml"
        )
        before = CliRunner().invoke(main, ["context", "--all"])
        edited = yaml.safe_load(annotations.read_text(encoding="utf-8"))
        edited["columns"]["taxon_id"]["note"] = "Rewritten between the two runs."
        annotations.write_text(yaml.safe_dump(edited, sort_keys=False), encoding="utf-8")

        after = CliRunner().invoke(main, ["context", "--all"])

        assert (before.exit_code, after.exit_code) == (0, 0)
        assert "Rewritten between the two runs." not in before.output
        assert "Rewritten between the two runs." in after.output


class TestAYamlReplyRepeatsNoObject:
    @pytest.mark.parametrize("purpose", ["profile", "query"])
    def test_no_value_is_written_as_an_anchor_and_its_alias(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
        purpose: str,
    ) -> None:
        """A table's own annotation file and the edges it adds are separate values in the reply."""

        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)

        result = CliRunner().invoke(
            main,
            ["context", "--all", "--format", "yaml", "--purpose", purpose],
        )

        assert result.exit_code == 0
        assert re.search(r"[&*]id\d{3}", result.output) is None

    @pytest.mark.parametrize("purpose", ["profile", "query"])
    def test_two_manifest_entries_naming_one_directory_are_each_written_out(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
        purpose: str,
    ) -> None:
        manifest_path = committed_print / "production" / "manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
        tables = manifest["tables"]
        entry = copy.deepcopy(tables["arboretum.seedbank.accession"])
        tables["arboretum.seedbank.accession_copy"] = entry
        manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)

        result = CliRunner().invoke(
            main,
            ["context", "--all", "--format", "yaml", "--purpose", purpose],
        )

        assert result.exit_code == 0
        assert re.search(r"[&*]id\d{3}", result.output) is None

    @pytest.mark.parametrize("selection", ["arboretum.seedbank.vault", "--all"])
    def test_a_nested_value_in_a_tables_scope_is_written_out_under_both_scopes(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
        selection: str,
    ) -> None:
        _nest_vault_scope(committed_print)
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)

        result = CliRunner().invoke(main, ["context", selection, "--format", "yaml"])
        reply = yaml.safe_load(result.output)
        tables = reply.get("tables", [reply])
        vault = next(t for t in tables if t["table"] == "arboretum.seedbank.vault")

        assert result.exit_code == 0
        assert re.search(r"[&*]id\d{3}", result.output) is None
        assert vault["scope"]["note"] == ["one", "two"]
        assert vault["statistics"]["scope"]["note"] == ["one", "two"]


def _scope_the_accession_print(
    committed_print: Path,
    *,
    null_value_row: bool,
    null_key: bool,
) -> None:
    path = committed_print / "production/arboretum/seedbank/accession/statistics.yaml"
    statistics = yaml.safe_load(path.read_text(encoding="utf-8"))
    statistics["scope"] = {"rows_scanned": 1000, "sample": 0.4}
    columns = statistics["columns"]

    for column in columns.values():
        for field in ("values", "values_coverage", "values_coverage_method"):
            column.pop(field, None)

    storage = columns["storage_temperature_c"]

    if null_value_row:
        storage.update(
            null_count=1000,
            null_rate=1.0,
            values=[{"value": "4.0", "count": 3}],
            values_coverage=0.5,
            values_coverage_method="measured",
        )
    else:
        storage.update(null_count=500, null_rate=0.5)

    columns["traits"]["parts"][".reclassified_taxon_id"]["null_count"] = 81 if null_key else 0
    path.write_text(yaml.safe_dump(statistics, sort_keys=False), encoding="utf-8")


class TestAScopedTableUnderThePurposeQuery:
    """A share that holds for every row read is not a share of the table (SPEC 2.2.8).

    Each state patches the one cell under test and strips every other source of the clause, so the
    legend defines it only if that cell's own text does.
    """

    @staticmethod
    def _query(
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
        **state: bool,
    ) -> str:
        _scope_the_accession_print(committed_print, **state)
        _write_project(tmp_path)
        monkeypatch.chdir(tmp_path)
        result = CliRunner().invoke(
            main,
            ["context", "arboretum.seedbank.accession", "--purpose", "query"],
        )

        assert result.exit_code == 0

        return result.output

    @staticmethod
    def _defines_the_clause(output: str) -> bool:
        return re.search(r"^- over the rows scanned: ", output, flags=re.MULTILINE) is not None

    def test_a_value_row_null_on_every_row_read_says_so_over_the_rows_scanned(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        output = self._query(
            tmp_path,
            committed_print,
            monkeypatch,
            null_value_row=True,
            null_key=False,
        )
        row = next(
            line for line in output.splitlines() if line.startswith("| storage_temperature_c |")
        )

        assert row.endswith("| 100% over the rows scanned |")
        assert self._defines_the_clause(output)

    def test_a_path_key_absent_from_every_row_read_says_so_over_the_rows_scanned(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        output = self._query(
            tmp_path,
            committed_print,
            monkeypatch,
            null_value_row=False,
            null_key=True,
        )
        line = next(
            line
            for line in output.splitlines()
            if line.startswith("- traits (path reclassified_taxon_id)")
        )

        assert "nulls: 100% over the rows scanned" in line
        assert self._defines_the_clause(output)

    def test_a_scoped_table_whose_shares_are_partial_uses_no_clause(
        self,
        tmp_path: Path,
        committed_print: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        output = self._query(
            tmp_path,
            committed_print,
            monkeypatch,
            null_value_row=False,
            null_key=False,
        )

        assert "over the rows scanned" not in output
