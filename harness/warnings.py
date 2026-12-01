"""Pass a gated step's output through, failing the step when it prints a warning.

Reads standard input and writes it unchanged; a line naming a warning, a deprecation or a package
manager notice is listed on standard error and the exit status is 1.
"""

from __future__ import annotations

import io
import re
import sys


WARNING_RE = re.compile(
    r"(?i:\bwarn(?:ing|ings)?\b)|[a-z]Warning\b|^npm notice|\(!\) |\b(?:is|are) deprecated\b",
)
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

found = []

for raw in io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace"):
    line = ANSI_RE.sub("", raw.rstrip("\n"))
    print(raw, end="", flush=True)

    if WARNING_RE.search(line):
        found.append(line.strip())

if found:
    print(f"\n{len(found)} warning line(s); a gated step prints none:", file=sys.stderr)

    for line in found:
        print(f"  {line}", file=sys.stderr)

    sys.exit(1)
