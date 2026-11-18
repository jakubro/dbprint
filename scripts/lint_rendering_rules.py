"""Fail on a per-type rendering rule held anywhere but an adapter's `rendering.py`.

A temporal type tuple or a `_render*` function in any other adapter module is a second home for a
rule every statement after the statistics pass must share.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

from dbprint.spec.classification import is_temporal_type


ADAPTERS = Path(__file__).resolve().parents[1] / "src" / "dbprint" / "adapters"


def temporal_rules(tree: ast.AST) -> list[tuple[int, str]]:
    out = []

    for node in ast.iter_child_nodes(tree):
        if isinstance(node, ast.FunctionDef) and node.name.startswith("_render"):
            out.append((node.lineno, f"renderer {node.name}"))

        if isinstance(node, ast.Assign) and names_temporal_types(node.value):
            out.extend(
                (node.lineno, f"temporal type tuple {target.id}")
                for target in node.targets
                if isinstance(target, ast.Name)
            )

    return out


def names_temporal_types(value: ast.expr) -> bool:
    return (
        isinstance(value, ast.Tuple)
        and bool(value.elts)
        and all(
            isinstance(elt, ast.Constant)
            and isinstance(elt.value, str)
            and is_temporal_type(elt.value)
            for elt in value.elts
        )
    )


problems = [
    f"{path.relative_to(ADAPTERS)}:{line} {what}"
    for path in sorted(ADAPTERS.glob("*/*.py"))
    if path.name != "rendering.py"
    for line, what in temporal_rules(ast.parse(path.read_text(encoding="utf-8")))
]

if problems:
    print("a per-type rendering rule lives outside rendering.py:", file=sys.stderr)
    print("\n".join(problems), file=sys.stderr)
    sys.exit(1)
