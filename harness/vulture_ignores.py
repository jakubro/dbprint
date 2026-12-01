"""Fail on an ignore_names entry that matches no name vulture would report.

Takes vulture's own command line and reads the same configuration, so the entries it judges are
the ones vulture applies. Vulture skips a definition whose name matches an entry and never reports
an entry that matches nothing; this scans with the list emptied and names each entry no reported
name matches.
"""

from __future__ import annotations

import sys
from fnmatch import fnmatchcase

from vulture.config import make_config
from vulture.core import Vulture


config = make_config()
vulture = Vulture(ignore_decorators=config["ignore_decorators"])
vulture.scavenge(config["paths"], exclude=config["exclude"])
reported = {item.name for item in vulture.get_unused_code(min_confidence=config["min_confidence"])}
stale = [
    entry
    for entry in config["ignore_names"]
    if not any(fnmatchcase(name, entry) for name in reported)
]

if stale:
    print("ignore_names entries that hide nothing vulture would report:", file=sys.stderr)

    for entry in stale:
        print(f"  {entry}", file=sys.stderr)

    sys.exit(1)
