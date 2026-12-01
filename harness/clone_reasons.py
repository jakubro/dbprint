"""Fail on an accepted jscpd clone with no reason in .jscpd-reasons.json, or a reason with no clone.

Also fails on an accepted clone the SARIF report finds fewer times than the baseline accepts.
With --list, first prints each accepted clone with its reason and both sides of every pair.
"""

from __future__ import annotations

import json
import os
import sys
from collections import defaultdict
from pathlib import Path


accepted = json.loads(Path(".jscpd-baseline.json").read_text(encoding="utf-8"))["fingerprints"]
reasons = json.loads(Path(".jscpd-reasons.json").read_text(encoding="utf-8"))
report = next(argument for argument in sys.argv[1:] if argument != "--list")
run = json.loads(Path(report).read_text(encoding="utf-8"))["runs"][0]
roots = {
    key: Path(base["uri"].removeprefix("file://"))
    for key, base in run.get("originalUriBaseIds", {}).items()
}
pairs: dict[str, list[str]] = defaultdict(list)


def _side(location: dict) -> str:
    physical = location["physicalLocation"]
    path = roots[physical["artifactLocation"]["uriBaseId"]] / physical["artifactLocation"]["uri"]
    region = physical["region"]

    return f"{os.path.relpath(path)}:{region['startLine']}-{region['endLine']}"


for result in run["results"]:
    pairs[result["partialFingerprints"]["jscpdCloneHash/v1"]].append(
        f"{_side(result['locations'][0])} <-> {_side(result['relatedLocations'][0])}",
    )

if "--list" in sys.argv[1:]:
    for fingerprint in accepted:
        print(f"{fingerprint}  {reasons.get(fingerprint, '').strip() or '(no reason)'}")

        for pair in pairs[fingerprint]:
            print(f"    {pair}")

problems = [
    *(
        f"{fingerprint}: accepted without a reason ({'; '.join(pairs[fingerprint])})"
        for fingerprint in accepted
        if not reasons.get(fingerprint, "").strip()
    ),
    *(
        f"{fingerprint}: reason for no accepted clone"
        for fingerprint in reasons
        if fingerprint not in accepted
    ),
    *(
        f"{fingerprint}: accepted {count} time{'s' * (count != 1)}, the scan finds {len(pairs[fingerprint])}"
        for fingerprint, count in accepted.items()
        if len(pairs[fingerprint]) < count
    ),
]

if problems:
    print("\n".join(problems), file=sys.stderr)
    sys.exit(1)
