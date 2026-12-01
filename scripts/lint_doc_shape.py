"""Fail on shipped Markdown that is hard-wrapped, spaces a hyphen as a dash, or names test internals.

A paragraph, list item or quote is one line; a dash is an em dash. A user page states what dbprint
does, never what the test suite runs it on, so the implementer documents are the only ones that may
name the substrates.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

EM_DASH = chr(0x2014)

IMPLEMENTER_DOCS = frozenset({"docs/ARCHITECTURE.md", "docs/GUIDELINES.md"})

SUBSTRATE_VOCABULARY = re.compile(
    r"the test suite|test substrate|emulator|\bchdb\b|recorded response|local spark",
    re.IGNORECASE,
)

FENCE = re.compile(r"^\s*(```|~~~)")
LIST_ITEM = re.compile(r"^\s*([-*+]|\d+[.)])\s+")
QUOTE = re.compile(r"^\s*>")
NOT_PROSE = re.compile(r"^\s*(\||#|---\s*$|\*\*\*\s*$|<!--|</?details|<summary)")
SPACED_HYPHEN = re.compile(r"(?<=[\w`)\]'\".,;:*_%?!]) - (?=[\w`(\['\"*_])")
CODE_SPAN = re.compile(r"`[^`]*`")


def offences(text: str, path: str) -> list[str]:
    found = []
    fence = False
    continuable = False
    lines = text.splitlines()
    # YAML front matter is key-per-line data, not prose, so its consecutive lines are no wrap.
    start = lines.index("---", 1) + 1 if lines[:1] == ["---"] and "---" in lines[1:] else 0

    for number, line in enumerate(lines[start:], start + 1):
        if FENCE.match(line):
            fence = not fence
            continuable = False

            continue

        if fence or not line.strip() or NOT_PROSE.match(line):
            continuable = False

            continue

        quoted = bool(QUOTE.match(line))
        body = re.sub(r"^\s*>\s?", "", line) if quoted else line

        if not body.strip():
            continuable = False

            continue

        if continuable and not LIST_ITEM.match(body):
            found.append(f"{path}:{number}: [wrapped paragraph] {line.strip()[:100]!r}")

        continuable = True
        masked = CODE_SPAN.sub(lambda span: "`" + "x" * (len(span.group()) - 2) + "`", body)

        if not quoted and SPACED_HYPHEN.search(masked):
            found.append(f"{path}:{number}: [spaced hyphen, not {EM_DASH}] {line.strip()[:100]!r}")

        if path not in IMPLEMENTER_DOCS and SUBSTRATE_VOCABULARY.search(masked):
            found.append(f"{path}:{number}: [test-suite internals] {line.strip()[:100]!r}")

    return found


pages = [ROOT / "README.md", ROOT / "src/dbprint/engine/reading_guide.md"]
pages += [p for p in (ROOT / "docs").rglob("*.md") if "node_modules" not in p.parts]
pages += (ROOT / "plugin").rglob("*.md")

problems = [
    problem
    for page in sorted(pages)
    for problem in offences(page.read_text(encoding="utf-8"), page.relative_to(ROOT).as_posix())
]

if problems:
    print("shipped Markdown breaks its shape:", file=sys.stderr)
    print("\n".join(problems), file=sys.stderr)
    sys.exit(1)
