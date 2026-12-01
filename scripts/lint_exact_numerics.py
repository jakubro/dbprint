"""Fail on a statistic cell an adapter publishes by its own rule instead of `spec.rounding`.

Every cell is rendered through `measured_value` or `round_statistic`, a range bound through
`measured_value` or `round_bound`, a text bound through `measured_text`. Catalog estimates are the
one place a `float` is allowed, by function name.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path


ADAPTERS = Path(__file__).resolve().parents[1] / "src" / "dbprint" / "adapters"

FLOAT_ALLOWLIST = {
    ("postgres", "_approximate_cardinality"): "a pg_stats.n_distinct estimate, never a cell",
    ("shared", "scoped_estimate"): "a scaled row estimate, never a cell",
}
CELL_RULES = frozenset({"measured_value", "round_statistic"})
BOUND_RULES = frozenset({"measured_value", "round_bound"})
ALLOWED_SOURCES = frozenset({"dbprint.spec.rounding", "dbprint.spec", "rendering", ".rendering"})
TEXT_BOUNDS = frozenset(
    {"probe_timeline", "compute_populated_windows", "timeline", "windows_from_row"},
)
SHARED_TEXT_READERS = frozenset({"timeline", "populated_windows", "windows_from_row"})
OWN_RULE_NAMES = frozenset(
    {
        "_measured_value",
        "_iso_or_value",
        "_round_numeric",
        "measured_value",
        "round_statistic",
        "round_bound",
        "render_text",
    },
)


def cell_violations(tree: ast.AST, vendor: str) -> list[tuple[int, str]]:
    out = []

    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef):
            continue

        for node in ast.walk(function):
            if not isinstance(node, ast.Call):
                continue

            callee = callee_of(node)

            if callee == "float" and (vendor, function.name) not in FLOAT_ALLOWLIST:
                out.append((node.lineno, f"float() on a cell in {function.name}"))

            if callee == "ValueCount" and not passes_through_rule(keyword(node, "value")):
                out.append(
                    (node.lineno, f"ValueCount value bypasses measured_value in {function.name}"),
                )

            if callee == "_approximate_distribution_via_top_n" and not is_cell_transform(
                transform_argument(node),
            ):
                out.append(
                    (node.lineno, f"top-N transform bypasses measured_value in {function.name}"),
                )

            if callee == "Range":
                out += [
                    (node.lineno, f"Range {bound} bypasses measured_value in {function.name}")
                    for bound in ("min", "max")
                    if not is_ruled(keyword(node, bound), BOUND_RULES)
                ]

        out += [
            (node.lineno, f"percentile bypasses measured_value in {function.name}")
            for node in ast.walk(function)
            if isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "percentiles" for t in node.targets)
            and isinstance(node.value, ast.DictComp)
            and not is_ruled(node.value.value)
        ]

        readers = {"measured_text", *SHARED_TEXT_READERS} - {function.name}

        if function.name in TEXT_BOUNDS and not readers & callees(function):
            out.append((function.lineno, f"unmeasured text bound in {function.name}"))

        if function.name == "_fetch_value_list" and selects_native_rendered(function):
            out.append((function.lineno, f"native value-list select in {function.name}"))

    return out


def bound_names(node: ast.AST) -> list[str]:
    """The names a statement binds in a stats module: a def, an assignment or an import alias.

    `spec.rounding` supplies the two cell rules and the adapter's `rendering` module supplies
    `render_text`, so a stats module that imports one from there binds nothing of its own.
    """

    if isinstance(node, ast.FunctionDef):
        return [node.name]

    if isinstance(node, ast.Assign):
        return [t.id for t in node.targets if isinstance(t, ast.Name)]

    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return [node.target.id]

    if isinstance(node, ast.ImportFrom) and node.module not in ALLOWED_SOURCES:
        return [alias.asname or alias.name for alias in node.names]

    return []


def is_ruled(value: ast.expr | None, rules: frozenset[str] = CELL_RULES) -> bool:
    if value is None or isinstance(value, ast.Constant) and value.value is None:
        return True

    return isinstance(value, ast.Call) and callee_of(value) in rules


def callees(function: ast.FunctionDef) -> set[str | None]:
    return {callee_of(node) for node in ast.walk(function) if isinstance(node, ast.Call)}


def selects_native_rendered(function: ast.FunctionDef) -> bool:
    for node in ast.walk(function):
        if not isinstance(node, ast.JoinedStr):
            continue

        parts = node.values

        for i, part in enumerate(parts[:-1]):
            following = parts[i + 1]

            if (
                isinstance(part, ast.FormattedValue)
                and isinstance(part.value, ast.Name)
                and part.value.id == "cn"
                and isinstance(following, ast.Constant)
                and str(following.value).startswith(" AS rendered")
            ):
                return True

    return False


def passes_through_rule(value: ast.expr | None) -> bool:
    if isinstance(value, ast.Call):
        return callee_of(value) in {"measured_value", "value_transform"}

    return False


def is_cell_transform(transform: ast.expr | None) -> bool:
    if isinstance(transform, ast.Name):
        return transform.id == "measured_value"

    if isinstance(transform, ast.Lambda):
        body = transform.body
        identity = isinstance(body, ast.Name) and body.id == transform.args.args[0].arg

        return identity or (isinstance(body, ast.Call) and callee_of(body) == "measured_value")

    return False


def transform_argument(call: ast.Call) -> ast.expr | None:
    found = keyword(call, "value_transform")

    if found is not None:
        return found

    candidates = [arg for arg in call.args if isinstance(arg, (ast.Name, ast.Lambda))]

    return candidates[-1] if candidates else None


def keyword(call: ast.Call, name: str) -> ast.expr | None:
    return next((kw.value for kw in call.keywords if kw.arg == name), None)


def callee_of(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id

    return call.func.attr if isinstance(call.func, ast.Attribute) else None


problems = []

for path in sorted(ADAPTERS.glob("*/stats.py")):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    name = path.parent.name
    problems += [f"{name}/stats.py:{line} {what}" for line, what in cell_violations(tree, name)]
    problems += [
        f"{name}/stats.py:{node.lineno} holds {bound}, a cell rule of its own"
        for node in ast.walk(tree)
        if isinstance(node, ast.stmt)
        for bound in bound_names(node)
        if bound in OWN_RULE_NAMES
    ]

for module in ("base.py", "statements.py"):
    tree = ast.parse((ADAPTERS / module).read_text(encoding="utf-8"))
    functions = ast.Module(
        body=[node for node in tree.body if isinstance(node, ast.FunctionDef)],
        type_ignores=[],
    )
    problems += [f"{module}:{line} {what}" for line, what in cell_violations(functions, "shared")]

if problems:
    print(
        "a statistic cell bypasses spec.rounding; use measured_value, round_statistic or round_bound:",
        file=sys.stderr,
    )
    print("\n".join(problems), file=sys.stderr)
    sys.exit(1)
