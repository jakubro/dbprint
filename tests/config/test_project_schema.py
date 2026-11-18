"""The packaged `.dbprint.yaml` schema: its vocabularies are generated, and what ships validates."""

from __future__ import annotations

import pytest
import yaml
from jsonschema import Draft202012Validator

from dbprint.cli.commands.init import PROJECT_TEMPLATE
from dbprint.config import project_schema
from tests._scripts import REPO_ROOT, load_script


gen = load_script("gen_project_schema")


def test_the_closed_vocabularies_are_generated_from_the_code_that_owns_them() -> None:
    assert project_schema() == gen.build_project_schema(), (
        "project.schema.json is out of date. Run `just docs` and commit."
    )


@pytest.mark.parametrize(
    "path",
    [
        "docs/format/v1/examples/production/.dbprint.yaml",
        "docs/format/v1/examples/vocabulary/.dbprint.yaml",
    ],
)
def test_the_shipped_examples_validate(path: str) -> None:
    raw = yaml.safe_load((REPO_ROOT / path).read_text())

    assert list(Draft202012Validator(project_schema()).iter_errors(raw)) == []


def test_the_init_scaffold_validates_and_names_the_schema() -> None:
    assert PROJECT_TEMPLATE.startswith("# yaml-language-server: $schema=https://")
    assert (
        list(Draft202012Validator(project_schema()).iter_errors(yaml.safe_load(PROJECT_TEMPLATE)))
        == []
    )
