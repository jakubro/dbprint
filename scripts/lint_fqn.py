"""Fail on a module that builds or takes apart an FQN by hand instead of through `spec/fqn.py`.

Dot splits, joins, dot-to-slash rewrites and dotted f-strings are flagged; each exception says why.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path


SRC = Path(__file__).resolve().parents[1] / "src" / "dbprint"

NOT_AN_FQN = {
    ("adapters/base.py", "member_source"): "a SQL record member reference",
    ("adapters/bigquery/ddl.py", "extract_ddl"): "a quoted SQL reference",
    ("adapters/bigquery/introspect.py", "_info_schema"): "a quoted SQL reference",
    ("adapters/databricks/introspect.py", "_uc_list_candidates"): "an error message",
    ("adapters/identifiers.py", "_column_message"): "a column-grain display name",
    ("adapters/identifiers.py", "qualified"): "a qualified SQL column reference",
    ("adapters/identifiers.py", "quote_path"): "a quoted SQL reference",
    ("adapters/mock.py", "compute_normalized_cardinality"): "an error message",
    ("adapters/snowflake/introspect.py", "physical_layout"): "a quoted SQL reference",
    ("assertions/parser.py", "_parse_columns"): "a finding path",
    ("assertions/parser.py", "_unknown_keys"): "a finding path",
    ("assertions/statistic.py", "_column_path"): "a finding path",
    ("cli/commands/check.py", "_drift_issues_from"): "an issue path",
    ("cli/commands/check.py", "_fault_issues"): "an issue path",
    ("cli/rendering/diff_data.py", "_relationship_lines_by_table"): "a column-grain display name",
    ("cli/rendering/errors.py", "sketch_failure_texts"): "a column-grain display name",
    ("cli/rendering/progress.py", "_connection_summary"): "a column-grain display name",
    ("config/validation.py", "_relocation"): "a config key path in a message",
    ("conformance/column_annotations.py", "check_derived_from"): "a column-grain display name",
    ("conformance/diff.py", "_check_secret_compared"): "a statistic path",
    ("conformance/diff.py", "check_redacted_values"): "a statistic path",
    ("engine/carried.py", "redaction_mismatches"): "a column-grain display name",
    ("engine/context_assembler.py", "_endpoint"): "a key path inside one column",
    ("engine/context_assembler.py", "_column_label"): "a column-grain display name",
    ("engine/context_assembler.py", "open_questions"): "a column-grain display name",
    ("engine/context_assembler.py", "_referencer"): "a column-grain display name",
    ("engine/context_assembler.py", "_target"): "a column-grain display name",
    ("engine/diff.py", "_diff_one_column_stats"): "a statistic path",
    ("engine/diff.py", "_get_path"): "a statistic path",
    ("engine/diff.py", "_stat_paths"): "a statistic path",
    ("engine/orchestrator.py", "_with_published_secrets"): "a column-grain display name",
    ("spec/absence.py", "_column_head"): "a field path",
    ("spec/absence.py", "_lookup"): "a field path",
    ("spec/absence.py", "_table_head"): "a field path",
    ("spec/absence.py", "read_column_field"): "a field path",
    ("spec/drift.py", "rule_for"): "a field path",
    ("spec/looks_like.py", "is_jwt"): "a JWT's dot-separated parts",
    ("spec/predicate.py", "resolve_edge_stat"): "a statistic path",
    ("spec/rounding.py", "__init__"): "a Python type's qualified name",
    ("spec/value_text.py", "_clock"): "a clock's fractional seconds",
}


def hand_rolled(tree: ast.AST) -> list[tuple[int, str]]:
    return [
        (node.lineno, enclosing(tree, node.lineno))
        for node in ast.walk(tree)
        if isinstance(node, ast.Call | ast.JoinedStr) and spells_separator(node)
    ]


def spells_separator(node: ast.Call | ast.JoinedStr) -> bool:
    if isinstance(node, ast.JoinedStr):
        values = node.values

        return any(
            isinstance(separator := values[i], ast.Constant)
            and separator.value == "."
            and isinstance(values[i - 1], ast.FormattedValue)
            and isinstance(values[i + 1], ast.FormattedValue)
            for i in range(1, len(values) - 1)
        )

    if not isinstance(node.func, ast.Attribute):
        return False

    method, args = node.func.attr, node.args
    dot_first = bool(args) and isinstance(args[0], ast.Constant) and args[0].value == "."

    if method in ("split", "rsplit", "partition", "rpartition"):
        return dot_first

    if method == "join":
        return isinstance(node.func.value, ast.Constant) and node.func.value.value == "."

    if method == "replace":
        return dot_first and isinstance(args[1], ast.Constant) and args[1].value == "/"

    return False


def enclosing(tree: ast.AST, line: int) -> str:
    functions = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        and node.lineno <= line <= (node.end_lineno or node.lineno)
    ]

    return max(functions, key=lambda f: f.lineno).name if functions else "<module>"


sites = {
    (path.relative_to(SRC).as_posix(), function): line
    for path in sorted(SRC.rglob("*.py"))
    if path.relative_to(SRC).as_posix() != "spec/fqn.py"
    for line, function in hand_rolled(ast.parse(path.read_text(encoding="utf-8")))
}
problems = [
    f"{path}:{line} {function}"
    for (path, function), line in sites.items()
    if (path, function) not in NOT_AN_FQN
]

if problems:
    print("an FQN is built or split by hand; use spec/fqn.py:", file=sys.stderr)
    print("\n".join(problems), file=sys.stderr)
    sys.exit(1)
