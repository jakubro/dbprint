"""Fail on shipped Markdown that hard-wraps a paragraph or spaces a hyphen as a dash.

Run `python harness/markdown.py [PATH ...]`; PATHs narrow the check to those paths.
A paragraph, list item or quote is one line, and a dash is the em dash, never a spaced hyphen.
Prose is checked for the dash in paragraphs, headings and table cells; a quote keeps its hyphens.
Fenced code, code spans, HTML comments, display math, front matter and block HTML are not prose.
A fence the file never closes fails the check.
Files under a test, fixture, dependency, build-output or coverage folder are not checked.
Neither are files under a `harness/` folder holding no `__init__.py`.
Every run first checks planted sources, and fails when one reads wrong.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SKIPPED = {
    "node_modules",
    "tests",
    "test",
    "fixtures",
    "fixture",
    "dist",
    "coverage",
}
PLANTED = [
    ("a paragraph on two lines", "First half\nsecond half.\n", "2:wrapped"),
    ("paragraphs split by a blank line", "one\n\ntwo\n", ""),
    ("a spaced hyphen", "a - b\n", "1:hyphen"),
    ("an em dash", "a \u2014 b\n", ""),
    ("a hyphen in a code span", "run `a - b` now\n", ""),
    ("a hyphen in a double-backtick code span", "run ``a ` - b`` now\n", ""),
    ("a hyphen in a fence", "```\na - b\nc\n```\n", ""),
    ("a longer fence holding a shorter one", "````md\n```\na - b\n```\n````\nx - y\n", "6:hyphen"),
    ("a tilde fence", "~~~\na - b\n~~~\nc - d\n", "4:hyphen"),
    ("a fence never closed", "```\nx\n", "1:fence"),
    ("list items", "- one\n- two\n1. three\n2) four\n", ""),
    ("a list item on two lines", "- one\n  two\n", "2:wrapped"),
    ("a hyphen in a heading", "# a - b\n", "1:hyphen"),
    ("a hyphen in a table cell", "| a - b | c |\n|---|---|\n", "1:hyphen"),
    ("a hyphen in a quote", "> a - b\n", ""),
    ("a quote on two lines", "> a\n> b\n", "2:wrapped"),
    ("a fence in a quote", "> ```\n> a - b\n> c\n> ```\n", ""),
    ("an alert marker", "> [!NOTE]\n> text\n", ""),
    ("a comment", "<!-- note - why -->\n", ""),
    ("a comment on several lines", "<!--\na - b\nc\n-->\ntext - more\n", "5:hyphen"),
    ("text after a comment", "<!-- c --> a - b\n", "1:hyphen"),
    ("a hyphen in an inline comment", "a <!-- b - c --> d\n", ""),
    ("display math", "$$a - b$$\n", ""),
    ("display math on several lines", "$$\na - b\nc\n$$\n", ""),
    ("front matter", "---\na: 1\nb: 2\n---\ntext\n", ""),
    ("a rule between paragraphs", "one\n---\ntwo\n", ""),
    ("link definitions", "[a]: x\n[b]: y\n", ""),
    ("block html", "<details>\n<summary>a - b</summary>\n", ""),
    ("a hyphen before punctuation", "a -b and c- d and e-f\n", ""),
]
_FENCE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
_LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_QUOTE = re.compile(r"^(?:\s*>)+\s?")
_HEADING = re.compile(r"^\s{0,3}#{1,6}(?:\s|$)")
_TABLE_ROW = re.compile(r"^\s*\|")
_BREAK = re.compile(r"^\s{0,3}([-*_])(?:\s*\1){2,}\s*$")
_BLOCK_HTML = re.compile(
    r"^\s*</?(?:address|article|aside|blockquote|br|center|details|div|dl|dd|dt|figure|figcaption"
    r"|footer|h[1-6]|header|hr|img|li|main|nav|ol|p|picture|pre|script|section|source|style"
    r"|summary|table|tbody|td|th|thead|tr|ul|video)\b",
    re.IGNORECASE,
)
_ALERT = re.compile(r"^\[![A-Za-z]+\]\s*$")
_DEFINITION = re.compile(r"^\s{0,3}\[[^\]]+\]:\s")
_CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)")
_INLINE_COMMENT = re.compile(r"<!--.*?-->")
_INLINE_MATH = re.compile(r"\$\$.+?\$\$")
_SPACED_HYPHEN = re.compile(r"(?<=[\w`)\]'\".,;:*_%?!]) - (?=[\w`(\['\"*_])")
_FOUND = re.compile(r":(\d+): \[([\w-]+)\]")


def markdown_offences(text: str, path: str) -> list[str]:
    """Return a line per wrapped paragraph, spaced hyphen and fence the file never closes."""

    found: list[str] = []
    lines = text.splitlines()
    fence: tuple[str, int, int, bool] | None = None
    comment = False
    closer = "-->"
    math = False
    continuable = False

    for number, line in enumerate(lines, 1):
        if number == 1 and line == "---" and "---" in lines[1:]:
            comment = True
            closer = "---"

            continue

        quoted = bool(_QUOTE.match(line))
        body = _QUOTE.sub("", line) if quoted else line

        if fence:
            closing = re.match(r"^\s*(`{3,}|~{3,})\s*$", body)

            if fence[3] and not quoted:
                fence = None
            else:
                if closing and closing[1][0] == fence[0] and len(closing[1]) >= fence[1]:
                    fence = None

                continue

        if comment:
            comment = closer not in line

            continue

        if math:
            math = "$$" not in line

            continue

        opened = _FENCE.match(body)

        if opened and not (opened[1][0] == "`" and "`" in opened[2]):
            fence = (opened[1][0], len(opened[1]), number, quoted)
            continuable = False

            continue

        stripped = body.strip()

        if not stripped:
            continuable = False

            continue

        if stripped.startswith("<!--"):
            rest = stripped[4:]

            if "-->" not in rest:
                comment = True
                closer = "-->"
                continuable = False

                continue

            if not rest.partition("-->")[2].strip():
                continuable = False

                continue

        if stripped.startswith("$$"):
            math = stripped.count("$$") < 2
            continuable = False

            continue

        if _BLOCK_HTML.match(body) or _BREAK.match(body) or _ALERT.match(stripped):
            continuable = False

            continue

        spaced = bool(_SPACED_HYPHEN.search(_masked(body))) and not quoted

        if _HEADING.match(body) or _TABLE_ROW.match(body) or _DEFINITION.match(body):
            continuable = False
        else:
            if continuable and not _LIST_ITEM.match(body):
                found.append(_offence(path, number, "wrapped", line))

            continuable = True

        if spaced:
            found.append(_offence(path, number, "hyphen", line))

    if fence:
        found.append(_offence(path, fence[2], "fence", lines[fence[2] - 1]))

    return found


def markdown_files() -> list[str]:
    """Return repo-relative paths of every Markdown file the repository holds or will hold."""

    paths = [path.rstrip("/") for path in sys.argv[1:] if not path.startswith("--") and path != "."]

    return [
        entry
        for entry in _all_files()
        if entry.endswith(".md")
        and not SKIPPED & set(Path(entry).parts)
        and not _in_harness_folder(entry)
        and (not paths or any(entry == path or entry.startswith(f"{path}/") for path in paths))
    ]


def _all_files() -> list[str]:
    # `git ls-files` searches upward, so its listing counts only when this is the git root.
    toplevel = _git("rev-parse", "--show-toplevel")

    if toplevel is not None and Path(toplevel.strip()).resolve() == REPO_ROOT:
        listed = _git("ls-files", "-z", "--cached", "--others", "--exclude-standard")

        if listed is not None:
            return sorted(
                entry
                for entry in set(listed.split("\0"))
                if entry and (REPO_ROOT / entry).is_file()
            )

    return sorted(
        path.relative_to(REPO_ROOT).as_posix()
        for path in REPO_ROOT.rglob("*")
        if path.is_file()
        and not any(part in {"__pycache__", "node_modules", ".git"} for part in path.parts)
    )


def _in_harness_folder(entry: str) -> bool:
    parts = Path(entry).parts

    return any(
        part == "harness" and not REPO_ROOT.joinpath(*parts[: index + 1], "__init__.py").is_file()
        for index, part in enumerate(parts[:-1])
    )


def _masked(text: str) -> str:
    for pattern in (_INLINE_COMMENT, _INLINE_MATH, _CODE_SPAN):
        text = pattern.sub(lambda span: "x" * len(span.group()), text)

    return text


def _offence(path: str, lineno: int, kind: str, line: str) -> str:
    return f"{path}:{lineno}: [{kind}] {line.strip()[:100]!r}"


def _found(offence: str) -> str:
    match = _FOUND.search(offence)

    if match is None:
        raise ValueError(offence)

    return ":".join(match.groups())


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


def _self_check() -> list[str]:
    return [
        name
        for name, source, expected in PLANTED
        if " ".join(_found(line) for line in markdown_offences(source, "planted.md")) != expected
    ]


missed = _self_check()

if missed:
    print(
        "\n".join(f"markdown.py: the check misread a planted source: {name}" for name in missed),
        file=sys.stderr,
    )
    sys.exit(1)

offences = [
    line
    for relative in markdown_files()
    for line in markdown_offences((REPO_ROOT / relative).read_text(encoding="utf-8"), relative)
]

if offences:
    print("\n".join(offences), file=sys.stderr)
    sys.exit(1)
