"""Fail on a code file past its line cap or holding two subjects, unless .concern-reasons.json accepts it.

Run `python harness/concerns.py [--list | --accept REASON] [PATH ...]`; PATHs narrow the check to those paths.
A production file stays under 500 lines and a test file under 1,000; the caps are advisory, so a file whose
one subject needs more lines is accepted with a one-line reason.
A Python module holds one subject: one behaviour class, or functions on one subject. Dataclasses, enums,
protocols, NamedTuples, TypedDicts and exceptions are value types and sit beside it; two public classes
that are not value types are two subjects. A test module is judged by length alone.
JavaScript and TypeScript files, shell scripts (`*.sh`, `*.bash`) and files with no suffix opening with `#!`
are read for length; ESLint counts the components and classes of JavaScript and TypeScript. A script whose
shebang names python or `uv run --script` is judged as a Python module. A link is not read, only its target.
`.concern-reasons.json` at the repository root maps a path to `{"lines": REASON, "subjects": REASON}`, a kind
present only where the file breaks that rule. The file must exist. An entry with no reason, one whose file
no longer breaks its rule, and one naming a path the run does not read all fail.
`--list` prints each offence with its reason. `--accept REASON` adds REASON for every offence with no entry
and removes nothing.
Files under a folder named `harness` that holds no `__init__.py`, under a dependency, build-output or
coverage folder, and under a nested repository that carries its own harness are not read.
"""

from __future__ import annotations

import argparse
import ast
import builtins
import json
import re
import subprocess
import sys
from functools import cache
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
REASONS_PATH = REPO_ROOT / ".concern-reasons.json"
KINDS = ("lines", "subjects")
PRODUCTION_CAP = 500
TEST_CAP = 1000
JS_SUFFIXES = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx")
SHELL_SUFFIXES = (".sh", ".bash")
PYTHON_SHEBANG = re.compile(r"^#!.*(python|uv run --script)")
SKIPPED_PARTS = {
    "__pycache__",
    "node_modules",
    ".git",
    "dist",
    "coverage",
    "test-results",
    "playwright-report",
    ".astro",
}
TEST_FOLDERS = {"tests", "test", "e2e", "__tests__", "fixtures", "fixture"}
VALUE_BASES = {
    "Enum",
    "IntEnum",
    "StrEnum",
    "Flag",
    "IntFlag",
    "Protocol",
    "NamedTuple",
    "TypedDict",
}


def _terminal(node: ast.expr) -> str:
    while isinstance(node, ast.Subscript | ast.Call):
        node = node.value if isinstance(node, ast.Subscript) else node.func

    if isinstance(node, ast.Name):
        return node.id

    return node.attr if isinstance(node, ast.Attribute) else ""


def _is_exception_name(name: str) -> bool:
    builtin = getattr(builtins, name, None)

    return (isinstance(builtin, type) and issubclass(builtin, BaseException)) or name.endswith(
        ("Error", "Exception"),
    )


def _behaviour_classes(source: str) -> list[str]:
    values: set[str] = set()
    behaviour = []

    for node in ast.parse(source).body:
        if not isinstance(node, ast.ClassDef):
            continue

        bases = {_terminal(base) for base in node.bases}

        if (
            any(_terminal(decorator) == "dataclass" for decorator in node.decorator_list)
            or bases & (VALUE_BASES | values)
            or any(_is_exception_name(base) for base in bases)
        ):
            values.add(node.name)
        elif not node.name.startswith("_"):
            behaviour.append(node.name)

    return behaviour


def _test_path(entry: str) -> bool:
    path = Path(entry)

    return (
        bool(TEST_FOLDERS & set(path.parts[:-1]))
        or path.name == "conftest.py"
        or path.name.startswith("test_")
        or path.stem.endswith("_test")
        or ".test." in path.name
        or ".spec." in path.name
    )


def _first_line(entry: str) -> str:
    with (REPO_ROOT / entry).open("rb") as handle:
        return handle.readline(256).decode("utf-8", errors="replace")


def _is_python(entry: str) -> bool:
    return entry.endswith(".py") or (
        Path(entry).suffix == "" and PYTHON_SHEBANG.match(_first_line(entry)) is not None
    )


def _offences(entry: str) -> dict[str, str]:
    source = (REPO_ROOT / entry).read_text(encoding="utf-8", errors="replace")
    cap = TEST_CAP if _test_path(entry) else PRODUCTION_CAP
    length = len(source.splitlines())
    found = {}

    if length > cap:
        found["lines"] = f"{length} lines, cap {cap}"

    if _is_python(entry) and not _test_path(entry):
        classes = _behaviour_classes(source)

        if len(classes) > 1:
            found["subjects"] = f"{len(classes)} behaviour classes: {', '.join(classes)}"

    return found


def _git(*args: str) -> str | None:
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None

    return completed.stdout if completed.returncode == 0 else None


def _all_files() -> list[str]:
    # `git ls-files` lists the enclosing repository when this one sits inside a bigger one.
    toplevel = _git("rev-parse", "--show-toplevel")

    if toplevel is not None and Path(toplevel.strip()).resolve() == REPO_ROOT:
        listed = _git("ls-files", "-z", "--cached", "--others", "--exclude-standard")

        if listed is not None:
            return sorted(entry for entry in set(listed.split("\0")) if entry)

    return sorted(
        path.relative_to(REPO_ROOT).as_posix()
        for path in REPO_ROOT.rglob("*")
        if path.is_file()
        and not any(part.startswith(".venv") for part in path.relative_to(REPO_ROOT).parts)
    )


@cache
def _holds_other_repository(folder: str) -> bool:
    return (REPO_ROOT / folder / "harness" / "common.just").is_file()


def _in_harness_folder(parts: tuple[str, ...]) -> bool:
    return any(
        part == "harness" and not REPO_ROOT.joinpath(*parts[: index + 1], "__init__.py").is_file()
        for index, part in enumerate(parts[:-1])
    )


def _is_script(entry: str) -> bool:
    return entry.endswith((*JS_SUFFIXES, *SHELL_SUFFIXES, ".py")) or (
        Path(entry).suffix == "" and _first_line(entry).startswith("#!")
    )


def _is_read(entry: str) -> bool:
    parts = Path(entry).parts
    path = REPO_ROOT / entry

    return (
        not SKIPPED_PARTS & set(parts)
        and not any(part.startswith(".venv") for part in parts)
        and not _in_harness_folder(parts)
        and not any(_holds_other_repository("/".join(parts[:end])) for end in range(1, len(parts)))
        and path.is_file()
        and not path.is_symlink()
        and _is_script(entry)
    )


def _covers(paths: list[str], entry: str) -> bool:
    return not paths or any(entry == path or entry.startswith(f"{path}/") for path in paths)


def _load_reasons(required: bool) -> tuple[dict[str, dict[str, str]], list[str]]:
    if not REASONS_PATH.is_file():
        return {}, [f"{REASONS_PATH.name} is missing"] if required else []

    loaded = json.loads(REASONS_PATH.read_text(encoding="utf-8"))
    problems = [
        f"{path}: an entry holds {sorted(kinds) if isinstance(kinds, dict) else kinds!r}, not {list(KINDS)}"
        for path, kinds in loaded.items()
        if not isinstance(kinds, dict) or not set(kinds) <= set(KINDS)
    ]

    return loaded, problems


parser = argparse.ArgumentParser(prog="concerns.py", description=__doc__.splitlines()[0])
parser.add_argument("paths", nargs="*")
mode = parser.add_mutually_exclusive_group()
mode.add_argument("--list", action="store_true")
mode.add_argument("--accept", metavar="REASON")
arguments = parser.parse_args()
paths = [path.rstrip("/") for path in arguments.paths if path != "."]

if arguments.accept is not None and not arguments.accept.strip():
    parser.error("--accept needs a reason")

reasons, problems = _load_reasons(required=not (arguments.list or arguments.accept is not None))
read = [entry for entry in _all_files() if _is_read(entry)]
found: dict[str, dict[str, str]] = {}

for entry in read:
    if not _covers(paths, entry):
        continue

    try:
        offences = _offences(entry)
    except SyntaxError as error:
        problems.append(f"{entry}: not valid Python (line {error.lineno})")
        continue

    if offences:
        found[entry] = offences

if arguments.accept is not None:
    for entry, offences in found.items():
        for kind in offences:
            reasons.setdefault(entry, {}).setdefault(kind, arguments.accept.strip())

    REASONS_PATH.write_text(
        json.dumps(reasons, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    sys.exit(0)

if arguments.list:
    for entry, offences in found.items():
        for kind, description in offences.items():
            reason = reasons.get(entry, {}).get(kind, "").strip() or "(no reason)"
            print(f"{entry}  {kind}  {description}  {reason}")

    sys.exit(0)

read_set = set(read)

for entry, offences in found.items():
    for kind, description in offences.items():
        reason = reasons.get(entry, {}).get(kind)

        if reason is None:
            problems.append(f"{entry}: {description}")
        elif not reason.strip():
            problems.append(f"{entry}: {kind} accepted without a reason")

for entry, kinds in reasons.items():
    if not isinstance(kinds, dict) or not _covers(paths, entry):
        continue

    if entry not in read_set:
        problems.append(f"{entry}: entry for a path the run does not read")
        continue

    for kind in kinds:
        if kind not in found.get(entry, {}) and not (
            kind == "subjects" and entry.endswith(JS_SUFFIXES)
        ):
            problems.append(f"{entry}: {kind} entry for a file that no longer breaks that rule")

if problems:
    print("\n".join(problems), file=sys.stderr)
    sys.exit(1)
