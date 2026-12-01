"""Fail on a module that reads a manifest entry's `artifacts` mapping by hand.

A manifest entry's artifact names are read only through `declared_artifacts` (SPEC 2.5): reading
the mapping directly opens whatever name the print supplies, `../../x` included.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path


SRC = Path(__file__).resolve().parents[1] / "src" / "dbprint"
OWNER = SRC / "spec" / "artifacts.py"

READS_KEYS_ONLY = {
    ("engine/carried.py", "_entry_from_payload"): "reads which kinds are declared, never a name",
}


def reads_artifacts(function: ast.FunctionDef) -> bool:
    for node in ast.walk(function):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "get"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and node.args[0].value == "artifacts"
        ):
            return True

        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.slice, ast.Constant)
            and node.slice.value == "artifacts"
        ):
            return True

    return False


problems = [
    f"{relative}: {function.name}"
    for path in sorted(SRC.rglob("*.py"))
    if path != OWNER
    for function in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
    if isinstance(function, ast.FunctionDef)
    and reads_artifacts(function)
    and (relative := path.relative_to(SRC).as_posix(), function.name) not in READS_KEYS_ONLY
]

if problems:
    print("an entry's artifacts are read by hand; use declared_artifacts:", file=sys.stderr)
    print("\n".join(problems), file=sys.stderr)
    sys.exit(1)
