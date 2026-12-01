"""Links a print's files hold that lead outside the print."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .artifacts import opened_paths, walkable_tables


def escaping_links(
    print_root: Path,
    manifest: Mapping[str, Any] | None = None,
) -> frozenset[str]:
    """The print-root-relative POSIX paths of the links below `print_root` resolving outside it.

    A link to a directory inside the root is walked once more under its own path, so a link out
    below it is found where a reader reaches it; an unreadable directory is skipped. Every path
    an entry of `manifest` opens is resolved as well, catching a spelling no walk reaches.
    """

    root = print_root.resolve()
    found: set[str] = set()
    # Each directory carries the resolved directories above it, so a link back up is not walked.
    pending: list[tuple[Path, tuple[Path, ...]]] = [(print_root, (root,))]

    while pending:
        directory, chain = pending.pop()

        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    path = Path(entry.path)

                    if entry.is_symlink() or entry.is_junction():
                        target = path.resolve()

                        if not target.is_relative_to(root):
                            found.add(path.relative_to(print_root).as_posix())
                        elif target.is_dir() and target not in chain:
                            pending.append((path, (*chain, target)))
                    elif entry.is_dir(follow_symlinks=False):
                        pending.append((path, (*chain, chain[-1] / entry.name)))
        except OSError:
            continue

    for fqn, entry in walkable_tables(manifest).items():
        found.update(
            key
            for key, path in opened_paths(str(fqn), entry).items()
            if not contained(print_root, print_root / path)
        )

    return frozenset(found)


def contained(print_root: Path, path: Path) -> bool:
    """True when `path`, links followed, lies inside `print_root`; never for one that will not
    resolve (a NUL byte in a name).
    """

    try:
        return path.resolve().is_relative_to(print_root.resolve())
    except ValueError:
        return False
