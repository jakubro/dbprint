"""`mcp.reference`'s heading-subtree slicing (MCP.md 4.6) - pure text, plus real content."""

from __future__ import annotations

from pathlib import Path

import pytest

from dbprint.mcp import reference
from tests._scripts import REPO_ROOT


_SAMPLE = """\
# dbprint format specification - v1

## 0. Scope and terminology

### 0.1 What this spec covers

Covers this.

### 0.2 What this spec does NOT cover

Does not cover that.

## 1. Directory layout

### 1.1 Project root

Root text.

#### 1.1.1 Nested detail

Deep text.

### 1.2 Connection root

Connection text.

## Appendix A - Example print

Unnumbered appendix.

## Cross-references

- [SPEC.md](format/v1/SPEC.md)
"""

# A YAML comment inside a fenced block, shaped exactly like ASSERTIONS.md's real one - a
# fence-blind scanner misreads it as a level-1 heading.
_SAMPLE_WITH_FENCE = """\
## 1. Configuration

### 1.5 Equivalent empty forms

The following are equivalent: no assertions to evaluate.

```yaml
# (no assertions: key)

assertions: {}
```

### 1.6 Next real heading

Real text after the fence.
"""


class TestSectionOf:
    def test_returns_the_heading_and_its_subtree(self) -> None:
        text = reference.section_of(_SAMPLE, "0.1")

        assert text is not None
        assert "0.1 What this spec covers" in text
        assert "Covers this." in text
        assert "0.2 What this spec does NOT cover" not in text

    def test_resolves_at_any_depth(self) -> None:
        shallow = reference.section_of(_SAMPLE, "1")
        deep = reference.section_of(_SAMPLE, "1.1.1")

        assert shallow is not None and "1.1 Project root" in shallow
        assert deep is not None and "Deep text." in deep

    def test_a_section_lists_its_direct_subsections_instead_of_inlining_them(self) -> None:
        text = reference.section_of(_SAMPLE, "1")

        assert text is not None
        assert text.startswith("## 1. Directory layout")
        assert "Root text." not in text
        assert "Connection text." not in text
        assert text.splitlines()[-2:] == ["- 1.1 Project root", "- 1.2 Connection root"]

    def test_unnumbered_subheadings_stay_in_their_parents_text(self) -> None:
        text = reference.section_of(
            "## 2. Diff\n\nIntro.\n\n##### `table_added`\n\nAdded body.\n\n"
            "### 2.1 Numbered\n\nNumbered body.\n",
            "2",
        )

        assert text is not None
        assert "Added body." in text
        assert "Numbered body." not in text
        assert text.splitlines()[-1] == "- 2.1 Numbered"

    def test_fenced_comment_never_resolves_as_a_section(self) -> None:
        assert reference.section_of(_SAMPLE_WITH_FENCE, "0") is None

    def test_a_bare_spec_ref_citation_resolves_unstripped(self) -> None:
        """A citation copied verbatim off a finding must work with no editing by the caller."""

        text = reference.section_of(_SAMPLE, "§0.1")

        assert text is not None
        assert "0.1 What this spec covers" in text


_GUIDE = """\
# Reading a seed-bank print

Opening text.

## Vocabulary

Vocabulary text.

## Fields  that are easy to misread

Misread text.

### `values_coverage`

Coverage text.
"""


class TestGuideSectionOf:
    def test_a_heading_resolves_case_insensitively_with_whitespace_collapsed(self) -> None:
        exact = reference.guide_section_of(_GUIDE, "Vocabulary")
        folded = reference.guide_section_of(_GUIDE, "  vocabulary ")

        assert exact == folded == "## Vocabulary\n\nVocabulary text.\n"

    def test_a_heading_with_subsections_lists_them_by_title(self) -> None:
        text = reference.guide_section_of(_GUIDE, "fields that are easy to misread")

        assert text == (
            "## Fields  that are easy to misread\n\nMisread text.\n\n"
            "Subsections, each read by its own heading:\n\n- `values_coverage`\n"
        )


class TestHeadingTreeOf:
    def test_lists_every_heading_including_unnumbered(self) -> None:
        tree = reference.heading_tree_of(_SAMPLE)

        assert "0. Scope and terminology" in tree
        assert "0.1 What this spec covers" in tree
        assert "Appendix A - Example print" in tree
        assert "Cross-references" in tree

    def test_indents_by_nesting_level(self) -> None:
        lines = reference.heading_tree_of(_SAMPLE).splitlines()
        top = next(line for line in lines if "0. Scope" in line)
        nested = next(line for line in lines if "0.1 What" in line)
        deepest = next(line for line in lines if "Nested detail" in line)

        assert len(nested) - len(nested.lstrip(" ")) > len(top) - len(top.lstrip(" "))
        assert len(deepest) - len(deepest.lstrip(" ")) > len(nested) - len(nested.lstrip(" "))


class TestAgainstRealPackagedContent:
    """The slicing logic against real SPEC.md/ASSERTIONS.md content through the real `_read()` -
    its source-tree fallback resolves them in an editable install without monkeypatching.
    """

    def test_spec_section_resolves(self) -> None:
        text = reference.section("spec", "2.2.9")

        assert text is not None
        assert "2.2.9" in text.splitlines()[0]

    def test_spec_heading_tree_is_not_the_whole_document(self) -> None:
        tree = reference.heading_tree("spec")
        whole = reference.read_document("spec")

        assert len(tree) < len(whole)
        assert "0. Scope and terminology" in tree

    @pytest.mark.parametrize(
        ("document", "pattern", "origin"),
        [
            ("spec", r'"(§[0-9][0-9.]*)"', "source"),
            ("assertions", r'"(ASSERTIONS\.md §[0-9][0-9.]*)"', "source"),
            ("spec", r"(SPEC [0-9][0-9.]*)", "guide"),
        ],
        ids=["a finding's spec_ref", "an assertion's spec_ref", "a reading-guide citation"],
    )
    def test_every_citable_spec_ref_resolves_verbatim(
        self,
        document: reference.ReferenceDocument,
        pattern: str,
        origin: str,
    ) -> None:
        import re

        from dbprint.engine.reading_guide import READING_GUIDE_TEXT

        texts = (
            [READING_GUIDE_TEXT]
            if origin == "guide"
            else [path.read_text() for path in (REPO_ROOT / "src/dbprint").rglob("*.py")]
        )
        cited = {
            match.group(1).rstrip(".") for text in texts for match in re.finditer(pattern, text)
        }

        assert cited, "no citations found - the scan itself is broken"

        for citation in cited:
            assert reference.section(document, citation) is not None, citation

    @pytest.mark.parametrize(
        ("document", "own", "other"),
        [
            ("spec", "SPEC.md §2.2.4", "ASSERTIONS.md §1.2"),
            ("assertions", "ASSERTIONS.md §1.2", "SPEC.md §1.2"),
        ],
    )
    def test_a_citation_naming_the_other_document_matches_no_section(
        self,
        document: reference.ReferenceDocument,
        own: str,
        other: str,
    ) -> None:
        assert reference.section(document, own) is not None
        assert reference.section(document, other) is None


class TestThePackagedGuide:
    """The installed guide, read with no print: `get_reference` serves this copy."""

    def test_its_heading_tree_lists_the_guide(self) -> None:
        tree = reference.guide_heading_tree()

        assert tree.startswith("- Reading a dbprint print\n")
        assert "  - Vocabulary\n" in tree

    def test_every_listed_heading_resolves(self) -> None:
        assert all(reference.guide_section(title) for title in reference.guide_headings())


class TestSourceTreeFallback:
    """`_read`'s own resolution order: the installed package first, a repo-relative fallback
    only once that fails - never the reverse, and never a silent empty read either way.
    """

    def test_falls_back_when_the_package_has_no_copy(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Simulates an editable install directly - the packaged read raises, the fallback
        still resolves the same content a wheel install would have served.
        """

        def _raise(*_args: object, **_kwargs: object) -> None:
            raise FileNotFoundError

        monkeypatch.setattr(reference.resources, "files", _raise)

        text = reference.read_document("spec")

        assert "dbprint format specification" in text

    def test_raises_an_mcp_error_when_neither_path_resolves(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from dbprint.mcp import errors

        def _raise(*_args: object, **_kwargs: object) -> None:
            raise FileNotFoundError

        monkeypatch.setattr(reference.resources, "files", _raise)
        monkeypatch.setattr(reference, "_REPO_ROOT", Path("/nonexistent"))

        with pytest.raises(errors.McpError, match="no spec reference document available"):
            reference.read_document("spec")
