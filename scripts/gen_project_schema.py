"""Regenerate the closed vocabularies of `config/project.schema.json` from the code that owns them.

Run via `just docs`; golden-tested, so the schema's `adapter`, `sensitivity` and `looks_like` enums
cannot drift from `ADAPTERS`, `Sensitivity` and `LooksLike`. The rest of the schema is hand-shaped.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, get_args

from dbprint.config.project import ADAPTERS
from dbprint.spec.looks_like import LooksLike
from dbprint.spec.sensitivity import Sensitivity


SCHEMA_PATH = (
    Path(__file__).resolve().parents[1] / "src" / "dbprint" / "config" / "project.schema.json"
)


def build_project_schema() -> dict[str, Any]:
    """The committed schema with each closed vocabulary rewritten from its owner."""

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    defs = schema["$defs"]
    defs["Connection"]["properties"]["adapter"]["enum"] = list(ADAPTERS)
    defs["RedactRule"]["properties"]["sensitivity"]["items"]["enum"] = sorted(get_args(Sensitivity))
    defs["RedactRule"]["properties"]["looks_like"]["items"]["enum"] = sorted(get_args(LooksLike))

    return schema


def write_project_schema() -> None:
    SCHEMA_PATH.write_text(json.dumps(build_project_schema(), indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    write_project_schema()
    print(f"wrote {SCHEMA_PATH}")
