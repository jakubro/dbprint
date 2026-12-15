"""Fail on a shipped Markdown page that names test internals, bar the implementer documents."""

from __future__ import annotations

import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

IMPLEMENTER_DOCS = frozenset({"docs/ARCHITECTURE.md", "docs/GUIDELINES.md"})

SUBSTRATE_VOCABULARY = re.compile(
    r"the test suite|test substrate|emulator|\bchdb\b|recorded response|local spark",
    re.IGNORECASE,
)

FENCE = re.compile(r"^\s*(```|~~~)")
NOT_PROSE = re.compile(r"^\s*(\||#|---\s*$|\*\*\*\s*$|<!--|</?details|<summary)")
CODE_SPAN = re.compile(r"`[^`]*`")


def _offences(text: str, path: str) -> list[str]:
    found = []
    fence = False

    for number, line in enumerate(text.splitlines(), 1):
        if FENCE.match(line):
            fence = not fence

            continue

        if fence or NOT_PROSE.match(line):
            continue

        masked = CODE_SPAN.sub(lambda span: "`" + "x" * (len(span.group()) - 2) + "`", line)

        if path not in IMPLEMENTER_DOCS and SUBSTRATE_VOCABULARY.search(masked):
            found.append(f"{path}:{number}: [test-suite internals] {line.strip()[:100]!r}")

    return found


pages = [ROOT / "README.md", ROOT / "src/dbprint/engine/reading_guide.md"]
pages += [p for p in (ROOT / "docs").rglob("*.md") if "node_modules" not in p.parts]
pages += (ROOT / "plugin").rglob("*.md")

problems = [
    problem
    for page in sorted(pages)
    for problem in _offences(page.read_text(encoding="utf-8"), page.relative_to(ROOT).as_posix())
]

if problems:
    print("shipped Markdown names test internals:", file=sys.stderr)
    print("\n".join(problems), file=sys.stderr)
    sys.exit(1)
