"""Goldens of `dbprint context` over the shipped reference print.

Regenerate with `python -m tests.fixtures.context_golden`.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from pathlib import Path

from click.testing import CliRunner

from dbprint.cli.main import main
from tests._scripts import REPO_ROOT


GOLDEN_DIR = Path(__file__).resolve().parent / "context_golden"

_PRINTS = REPO_ROOT / "docs/format/v1/examples/production/prints"
_PROJECT_YAML = "connections:\n  production:\n    adapter: postgres\n    output: prints\n"
_VERSION_LINE = re.compile(r"^- dbprint version: .*$", re.MULTILINE)

GOLDENS: dict[str, tuple[str, list[str]]] = {
    "profile.md": ("arboretum.seedbank.[ag]*_*", ["--format", "md"]),
    "query.md": ("arboretum.seedbank.[ag]*_*", ["--purpose", "query"]),
    "context.json": ("arboretum.seedbank.germination_by_taxon_mv", ["--format", "json"]),
}


def render() -> dict[str, str]:
    """Each golden's text, rendered through the CLI against a scratch copy of the shipped print."""

    old_cwd = Path.cwd()
    rendered: dict[str, str] = {}

    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch)
        shutil.copytree(_PRINTS, root / "prints")
        (root / ".dbprint.yaml").write_text(_PROJECT_YAML, encoding="utf-8")
        os.chdir(root)

        try:
            for name, (target, options) in GOLDENS.items():
                result = CliRunner().invoke(main, ["context", target, *options])

                assert result.exit_code == 0, result.output

                rendered[name] = _VERSION_LINE.sub("- dbprint version: <version>", result.output)
        finally:
            os.chdir(old_cwd)

    return rendered


def restage() -> None:
    """Rewrite the committed goldens from a fresh render."""

    GOLDEN_DIR.mkdir(exist_ok=True)

    for name, text in render().items():
        (GOLDEN_DIR / name).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    restage()
    print(f"restaged {GOLDEN_DIR}")
