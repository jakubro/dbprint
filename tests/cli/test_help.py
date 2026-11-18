"""--help is the command-surface source of truth: a docs/CLI.md golden, short help equal to long."""

from __future__ import annotations

from click.testing import CliRunner

from dbprint.cli.main import main
from tests._scripts import load_script


gen = load_script("gen_cli_docs")


def test_committed_reference_matches_rendered_help() -> None:
    committed = gen.DOCS_PATH.read_text()

    assert committed == gen.build_document(), (
        "docs/CLI.md is out of date with --help. Run `just docs` and commit the result."
    )


def test_root_short_help_matches_long() -> None:
    runner = CliRunner()
    short = runner.invoke(main, ["-h"])
    long = runner.invoke(main, ["--help"])

    assert short.exit_code == 0
    assert short.output == long.output
