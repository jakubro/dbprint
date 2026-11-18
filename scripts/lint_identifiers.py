"""Fail on an adapter module that folds, quotes or splits an identifier by hand.

An identifier is folded and quoted only through `adapters/identifiers.py`. An inline `.lower()`,
`.upper()` or `.casefold()` is a fold, so each function that has one is named here with its reason.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path


PACKAGE = Path(__file__).resolve().parents[1] / "src" / "dbprint" / "adapters"

OWNERS = frozenset({"identifiers.py", "base.py", "mock.py"})

SHARED_NAMES = frozenset(
    {
        "IdentifierRejected",
        "Identity",
        "IdentityRegistry",
        "PATH_SEGMENT_RE",
        "UnknownTable",
        "_norm",
        "_quote_ident",
        "_quote_qualified",
        "_split_fqn",
        "column_meta",
        "enforce_table_identifiers",
        "fold",
        "quote",
        "quote_path",
        "reject_column_collisions",
        "string_literal",
        "table_meta",
        "unquote",
    },
)

KEYWORD_FOLDS = {
    ("bigquery/introspect.py", "list_tables"): "a table-type keyword",
    ("bigquery/introspect.py", "columns"): "an IS_NULLABLE keyword",
    ("bigquery/introspect.py", "physical_layout"): "an is-partitioning keyword",
    ("bigquery/introspect.py", "_layout_key"): "an is-hidden keyword",
    ("databricks/introspect.py", "_uc_list_candidates"): "a table-type keyword",
    ("databricks/introspect.py", "_legacy_list_candidates"): "an is-temporary flag",
    ("databricks/introspect.py", "_uc_columns"): "an IS_NULLABLE keyword",
    ("duckdb/connection.py", "from_credentials"): "a read-only credential flag",
    ("mysql/introspect.py", "relationships"): "a referential-action keyword",
    ("mysql/introspect.py", "indexes"): "an index-type keyword",
    ("mysql/connection.py", "_opened"): "a server-flavour keyword",
    ("mysql/introspect.py", "list_tables"): "a storage-engine keyword",
    ("redshift/adapter.py", "_databases"): "matches a configured name to the stored spelling",
    ("redshift/introspect.py", "list_tables"): "a table-type keyword",
    ("redshift/introspect.py", "_nullable"): "an is-nullable keyword",
    ("snowflake/adapter.py", "_databases"): "matches a configured name to the stored spelling",
    ("snowflake/ddl.py", "extract_ddl"): "an object-kind keyword",
    ("snowflake/introspect.py", "list_databases"): "the system database's name",
    ("snowflake/introspect.py", "relationships"): "a referential-action keyword",
    ("snowflake/introspect.py", "_is_true"): "a boolean keyword",
    ("sqlite/introspect.py", "affinity"): "a declared type's affinity keywords",
    ("sqlite/introspect.py", "declared_columns"): "the INTEGER PRIMARY KEY type keyword",
}


def violations(tree: ast.AST) -> list[tuple[int, str]]:
    out = []

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in SHARED_NAMES:
            out.append((node.lineno, f"defines {node.name}"))

        if isinstance(node, ast.Assign):
            out.extend(
                (node.lineno, f"defines {target.id}")
                for target in node.targets
                if isinstance(target, ast.Name) and target.id in SHARED_NAMES
            )

        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in ("ColumnMeta", "TableMeta")
        ):
            out.append((node.lineno, f"constructs {node.func.id}"))

        if isinstance(node, ast.JoinedStr) and hand_quotes(node):
            out.append((node.lineno, "hand-quoted interpolation"))

    return out


def hand_quotes(node: ast.JoinedStr) -> bool:
    parts = node.values

    for index, part in enumerate(parts):
        if not isinstance(part, ast.FormattedValue) or not 0 < index < len(parts) - 1:
            continue

        before, after = parts[index - 1], parts[index + 1]

        if (
            isinstance(before, ast.Constant)
            and isinstance(after, ast.Constant)
            and str(before.value)[-1:] in ('"', "`")
            and str(after.value)[:1] == str(before.value)[-1:]
        ):
            return True

    return False


def inline_folds(tree: ast.AST) -> set[str]:
    functions = [
        node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    ]

    def enclosing(line: int) -> str:
        around = [f for f in functions if f.lineno <= line <= (f.end_lineno or f.lineno)]

        return max(around, key=lambda f: f.lineno).name if around else "<module>"

    return {
        enclosing(node.lineno)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in ("lower", "upper", "casefold")
    }


problems = []

for path in sorted(PACKAGE.rglob("*.py")):
    relative = path.relative_to(PACKAGE).as_posix()

    if relative in OWNERS:
        continue

    tree = ast.parse(path.read_text(encoding="utf-8"))
    problems += [f"{relative}:{line} {what}" for line, what in violations(tree)]
    problems += [
        f"{relative}: folds a name inline in {function}"
        for function in sorted(inline_folds(tree))
        if (relative, function) not in KEYWORD_FOLDS
    ]

if problems:
    print("an identifier is folded or quoted outside adapters/identifiers.py:", file=sys.stderr)
    print("\n".join(problems), file=sys.stderr)
    sys.exit(1)
