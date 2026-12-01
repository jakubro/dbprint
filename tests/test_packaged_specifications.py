"""Every specification a failure cites is one the wheel carries.

A citation names a document, so the wheel has to carry it; the citations are read, not listed.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

from dbprint.engine.annotate_skill import annotate_skill_steps
from tests._scripts import REPO_ROOT


sys.path.insert(0, str(REPO_ROOT))
from hatch_build import PACKAGED, SITE_ORIGIN, rewrite_links


SOURCES = sorted((REPO_ROOT / "src/dbprint").rglob("*.py"))


# Two spelt forms of a `spec_ref`: a bare section marker, which SPEC 6.2 reads as its own
# document; one prefixed with a document name (ASSERTIONS.md 5.1).
_SPEC_REF_RE = re.compile(r'"(?:(?P<doc>[A-Za-z_]+\.md) )?§[0-9][0-9.]*"')
_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
_FENCE_RE = re.compile(r"^```")


def all_mappings() -> dict[str, str]:
    """Every repo-relative source -> wheel-relative target the wheel force-includes - both the
    static `force-include` entries and `hatch_build.PACKAGED`, which the static table omits.
    """

    config = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    static = config["tool"]["hatch"]["build"]["targets"]["wheel"].get("force-include", {})

    return {**static, **PACKAGED}


def force_included() -> dict[str, Path]:
    """Map each force-included document's basename to the repo file it is included from."""

    return {Path(source).name: REPO_ROOT / source for source in all_mappings()}


def cited_documents() -> set[str]:
    """Every document named by a `spec_ref` literal anywhere in the shipped source."""

    cited = set()

    for source in SOURCES:
        for match in _SPEC_REF_RE.finditer(source.read_text(encoding="utf-8")):
            named = match.group("doc")
            cited.add("SPEC.md" if named is None else named)

    return cited


@pytest.mark.parametrize("document", sorted(cited_documents()))
def test_every_cited_document_ships(document: str) -> None:
    """A citation a reader cannot follow from an install is the defect this guards."""

    assert document in force_included()


def _built_wheel(tmp_path: Path, env: dict[str, str] | None = None) -> zipfile.ZipFile:
    """Build a real wheel via `uv build --wheel` and open it."""

    subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(tmp_path)],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        env=env,
    )
    wheel = max(tmp_path.glob("*.whl"), key=lambda p: p.stat().st_mtime)

    return zipfile.ZipFile(wheel)


def _links(text: str) -> list[str]:
    """Every markdown link target outside a fenced code block."""

    found, in_fence = [], False

    for line in text.splitlines():
        if _FENCE_RE.match(line):
            in_fence = not in_fence

            continue

        if not in_fence:
            found.extend(_LINK_RE.findall(line))

    return found


# The annotation skill is self-contained by design and carries no link to rewrite.
_LINKLESS = frozenset({"plugin/skills/dbprint-annotate/SKILL.md"})


def test_the_real_loader_resolves_against_an_installed_wheel(tmp_path: Path) -> None:
    """`importlib.resources` must resolve against a real installed (non-editable) copy of the
    package, not the dev source tree a monkeypatch would let it read instead.

    Installs the wheel's files into an isolated target and imports fresh with `-S`, so no
    site-packages or `.pth` hook from this repo can shadow it.
    """

    wheel = _built_wheel(tmp_path / "build")
    site_dir = tmp_path / "site"
    subprocess.run(
        ["uv", "pip", "install", "--target", str(site_dir), f"{wheel.filename}[mcp]"],
        check=True,
        capture_output=True,
        text=True,
    )
    script = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "from dbprint.mcp import reference; "
        "print(reference.__file__); "
        "print(reference.read_document('spec')[:40].replace(chr(10), ' ')); "
        "from dbprint.engine import annotate_skill; "
        "print(annotate_skill.__file__); "
        "print(annotate_skill.annotate_skill_steps().splitlines()[0])"
    )
    result = subprocess.run(
        [sys.executable, "-S", "-c", script, str(site_dir)],
        check=True,
        capture_output=True,
        text=True,
    )
    resolved_from, snippet, skill_from, skill_heading = result.stdout.splitlines()

    assert resolved_from.startswith(str(site_dir)), (
        f"reference module resolved from {resolved_from}, not the installed wheel at "
        f"{site_dir} - an ambient install may have shadowed it"
    )
    assert "dbprint format specification" in snippet
    assert skill_from.startswith(str(site_dir))
    assert skill_heading == "# Annotating a dbprint print"


@pytest.mark.parametrize("source,target", sorted(PACKAGED.items()))
def test_the_wheel_carries_each_packaged_document_with_only_its_links_rewritten(
    tmp_path: Path,
    source: str,
    target: str,
) -> None:
    """Built under an ASCII-default locale, the stricter case: the documents carry non-ASCII prose."""

    env = {**os.environ, "LC_ALL": "C", "LANG": "C", "PYTHONUTF8": "0"}
    wheel = _built_wheel(tmp_path, env=env)
    packaged = wheel.read(target).decode("utf-8")
    original = (REPO_ROOT / source).read_text(encoding="utf-8")

    assert _LINK_RE.sub("LINK", packaged) == _LINK_RE.sub("LINK", original)

    if source not in _LINKLESS:
        assert _links(packaged), "no links found - the regex would make this test vacuous"
        assert all(link.startswith(("http", SITE_ORIGIN)) for link in _links(packaged))

    assert "dbprint/config/project.schema.json" in wheel.namelist()


@pytest.mark.parametrize(
    ("text", "doc_relpath", "expected"),
    [
        (
            "[x](format/v1/SPEC.md#22-statisticsyaml)",
            "ASSERTIONS.md",
            "[x](https://jakubro.github.io/dbprint/format/v1/spec/#22-statisticsyaml)",
        ),
        ("```\n[not a link](../../ASSERTIONS.md)\n```\n", "format/v1/SPEC.md", None),
        (
            "[x](examples/)",
            "format/v1/SPEC.md",
            "[x](https://github.com/jakubro/dbprint/tree/main/docs/format/v1/examples)",
        ),
        (
            "[x](examples/manifest.yaml)",
            "format/v1/SPEC.md",
            "[x](https://github.com/jakubro/dbprint/blob/main/docs/format/v1/examples/manifest.yaml)",
        ),
        ("[x](#22-statisticsyaml)", "ASSERTIONS.md", None),
        (
            "[x](../../plugin/skills/dbprint/SKILL.md)",
            "guide/agents.md",
            "[x](https://jakubro.github.io/dbprint/examples/skill/dbprint/)",
        ),
        (
            "[x](../../../docs/MCP.md)",
            "../plugin/skills/dbprint-annotate/SKILL.md",
            "[x](https://jakubro.github.io/dbprint/mcp/)",
        ),
    ],
)
def test_a_link_is_rewritten_to_its_published_address(
    text: str,
    doc_relpath: str,
    expected: str | None,
) -> None:
    """`None` marks a text that must come back untouched: a fence's contents, a same-page anchor."""

    assert rewrite_links(text, doc_relpath) == (text if expected is None else expected)


@pytest.mark.parametrize(
    "target",
    ["../../src/dbprint/cli/main.py", "../../plugin/skills/dbprint/", "../../README.md"],
)
def test_a_link_leaving_the_docs_root_is_refused(target: str) -> None:
    with pytest.raises(ValueError, match="escapes the docs root"):
        rewrite_links(f"[x]({target})", "guide/agents.md")


def test_the_annotate_brief_prints_the_skill_body_without_its_frontmatter() -> None:
    steps = annotate_skill_steps()

    assert steps.startswith("# Annotating a dbprint print\n")
    assert "name: dbprint-annotate" not in steps
