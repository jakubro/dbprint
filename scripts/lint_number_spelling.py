"""Fail on a renderer that formats a number itself, not through `spell_number`/`spell_percent`.

Layout geometry is exempt: by name in Python, by `style` attribute in the templates.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path


SRC = Path(__file__).resolve().parents[1] / "src" / "dbprint"

RENDERERS = (
    "assertions/sql.py",
    "cli/rendering/check_tty.py",
    "cli/rendering/diff_data.py",
    "docs/view.py",
    "docs/web.py",
    "engine/context_assembler.py",
    "engine/notes_synthesis.py",
    "spec/predicate.py",
    "spec/scope.py",
)

NOT_A_DISPLAYED_NUMBER = {
    ("docs/view.py", "cardinality_view"): "a bar height in a style attribute",
    ("docs/view.py", "pos"): "a box-plot label position",
    ("docs/view.py", "skyline_bar"): "a skyline bar height",
    ("docs/view.py", "skyline_heights"): "skyline bar heights",
    ("docs/view.py", "values_view"): "a value bar width",
    ("docs/web.py", "_relative_time"): "an elapsed duration, not a statistic",
    ("engine/notes_synthesis.py", "_non_null"): "an estimated count, not a display",
    (
        "engine/context_assembler.py",
        "_null_pattern_population",
    ): "an estimated count, not a display",
}

TEMPLATE_FORMATTER = re.compile(r"\|\s*(round|format|human)\b|'%")
EXPRESSION = re.compile(r"\{\{(.*?)\}\}", re.DOTALL)
STYLE_ATTRIBUTE = re.compile(r'style="[^"]*"')


def formats(node: ast.FormattedValue | ast.BinOp | ast.Call) -> bool:
    if isinstance(node, ast.FormattedValue):
        return node.format_spec is not None

    if isinstance(node, ast.BinOp):
        return (
            isinstance(node.op, ast.Mod)
            and isinstance(node.left, ast.Constant)
            and isinstance(node.left.value, str)
        )

    func = node.func
    name = (
        func.id
        if isinstance(func, ast.Name)
        else func.attr
        if isinstance(func, ast.Attribute)
        else None
    )

    return name in ("round", "format", "floor")


def enclosing(tree: ast.AST, line: int) -> str:
    functions = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        and node.lineno <= line <= (node.end_lineno or node.lineno)
    ]

    return max(functions, key=lambda f: f.lineno).name if functions else "<module>"


def python_sites(module: str) -> list[str]:
    tree = ast.parse((SRC / module).read_text(encoding="utf-8"))

    return [
        f"{module}:{node.lineno} {enclosing(tree, node.lineno)}"
        for node in ast.walk(tree)
        if isinstance(node, ast.FormattedValue | ast.BinOp | ast.Call)
        and formats(node)
        and (module, enclosing(tree, node.lineno)) not in NOT_A_DISPLAYED_NUMBER
    ]


def template_sites(path: Path) -> list[str]:
    text = STYLE_ATTRIBUTE.sub("", path.read_text(encoding="utf-8"))

    return [
        f"{path.name}: {expression.strip()}"
        for expression in EXPRESSION.findall(text)
        if TEMPLATE_FORMATTER.search(expression)
    ]


problems = [
    *(site for module in RENDERERS for site in python_sites(module)),
    *(
        site
        for path in sorted((SRC / "docs" / "templates").glob("*.html"))
        for site in template_sites(path)
    ),
]

if problems:
    print("a renderer formats a number itself; use spell_number or spell_percent:", file=sys.stderr)
    print("\n".join(problems), file=sys.stderr)
    sys.exit(1)
