"""Every fact the shipped example skill states is still true of what it describes.

The skill is hand-written, so no generator run notices when a tool is renamed. Each check reads
the skill and the artifact it borrowed from, never a second copy of either.
"""

from __future__ import annotations

import json
import re

import yaml
from jsonschema import Draft202012Validator

from dbprint.mcp.tools import TOOL_DEFINITIONS
from tests._scripts import REPO_ROOT


SKILL_PATH = REPO_ROOT / "plugin/skills/dbprint/SKILL.md"
ANNOTATE_SKILL_PATH = REPO_ROOT / "plugin/skills/dbprint-annotate/SKILL.md"

_YAML_FENCE = re.compile(r"```yaml\n# ([a-z_.]+)\n(.*?)```", re.DOTALL)
_TOOL_SHAPED = re.compile(r"^(?:get|list|search)_[a-z_]+$")
_BACKTICKED = re.compile(r"`([^`]+)`")


def test_every_tool_shaped_name_in_the_skill_is_served() -> None:
    named = {token for token in _backticked() if _TOOL_SHAPED.fullmatch(token)}
    unserved = sorted(named - {tool.name for tool in TOOL_DEFINITIONS})

    assert named, "no tool name matched - the skill was restructured past this check"
    assert not unserved, f"the skill names tools nobody serves: {unserved}"


def test_every_annotation_file_the_skill_shows_is_valid() -> None:
    """An example that fails its own schema teaches the reader to write a rejected file."""

    fences = _YAML_FENCE.findall(ANNOTATE_SKILL_PATH.read_text())

    assert {name for name, _ in fences} == {
        "statistics.annotations.yaml",
        "relationships.annotations.yaml",
    }

    for name, body in fences:
        schema = json.loads(
            (
                REPO_ROOT
                / "src/dbprint/spec/v1"
                / name.replace(".annotations.yaml", "_annotations.schema.json")
            ).read_text(),
        )
        errors = list(Draft202012Validator(schema).iter_errors(yaml.safe_load(body)))

        assert not errors, (name, [e.message for e in errors])


def _backticked() -> set[str]:
    """Every backticked span in the skill, as written."""

    return set(_BACKTICKED.findall(SKILL_PATH.read_text()))
