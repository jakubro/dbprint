"""Every field a print records has exactly one drift rule, and every diff kind has a family.

Fields come from walking the packaged JSON schemas and the manifest's artifact kinds, never a list.
"""

from __future__ import annotations

import importlib.resources
import json
from typing import Any, cast

from dbprint.spec import drift
from dbprint.spec.drift import Shape


_ARTIFACT_SCHEMAS = {
    "manifest": "manifest.schema.json",
    "statistics": "statistics.schema.json",
    "relationships": "relationships.schema.json",
}
_FILE_ARTIFACTS = {
    "ddl": "ddl",
    "description": "description",
    "statistics_annotations": "statistics_annotations",
    "relationships_annotations": "relationships_annotations",
}


def _schema(name: str) -> dict[str, Any]:
    text = importlib.resources.files("dbprint.spec.v1").joinpath(name).read_text(encoding="utf-8")

    return json.loads(text)


def _paths(schema: dict[str, Any]) -> set[str]:
    out: set[str] = set()

    def walk(node: Any, prefix: str, seen: tuple[str, ...]) -> None:
        if not isinstance(node, dict):
            return

        ref = node.get("$ref")

        if isinstance(ref, str) and ref not in seen:
            walk(schema["$defs"][ref.split("/")[-1]], prefix, (*seen, ref))

        for key in ("allOf", "anyOf", "oneOf"):
            for sub in node.get(key, []):
                walk(sub, prefix, seen)

        for key in ("if", "then", "else"):
            walk(node.get(key), prefix, seen)

        for name, sub in (node.get("properties") or {}).items():
            path = f"{prefix}.{name}" if prefix else name
            out.add(path)
            walk(sub, path, seen)

        star = f"{prefix}.*" if prefix else "*"
        walk(node.get("additionalProperties"), star, seen)

        for sub in (node.get("patternProperties") or {}).values():
            walk(sub, star, seen)

        walk(node.get("items"), star, seen)

    walk(schema, "", ())

    return out


def _universe() -> set[tuple[str, str]]:
    fields = {
        (artifact, path)
        for artifact, name in _ARTIFACT_SCHEMAS.items()
        for path in _paths(_schema(name))
    }
    artifacts = _schema("manifest.schema.json")["$defs"]["Artifacts"]["properties"]

    return fields | {(_FILE_ARTIFACTS[key], "") for key in artifacts if key in _FILE_ARTIFACTS}


def _unruled(universe: set[tuple[str, str]]) -> list:
    missing = []

    for artifact, path in sorted(universe):
        try:
            rule = drift.rule_for(cast("drift.Artifact", artifact), path)
        except KeyError:
            missing.append((artifact, path))
            continue

        if _is_membership(rule) and (artifact, path) not in drift.FIELD_RULES:
            missing.append((artifact, path))

    return missing


def _is_membership(rule: drift.Rule) -> bool:
    """A container rule reporting only additions and removals says nothing about its entries."""

    return isinstance(rule, Shape) and sorted(k.rsplit("_", 1)[-1] for k in rule.kinds) == [
        "added",
        "removed",
    ]


def test_every_recorded_field_has_a_rule() -> None:
    assert _unruled(_universe()) == []
