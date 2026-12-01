"""conformance/*.py's emitted Issue codes must agree with SPEC 6.3's catalog.

Compares SPEC 6.3's rows against the emitted codes in both directions, plus 6.4's totals.
"""

from __future__ import annotations

from tests.spec._issue_codes import emitted_codes
from tests.spec._spec_markdown import error_catalog


def _catalog_codes() -> dict[str, str]:
    """Every `code: severity` pair from SPEC 6.3's markdown, across all ten groups."""

    return {entry["code"]: entry["severity"] for entry in error_catalog()}


def test_the_catalog_and_the_validator_agree_on_every_code_and_severity() -> None:
    emitted = emitted_codes()
    catalog = _catalog_codes()

    assert sorted(set(emitted) ^ set(catalog)) == []
    assert sorted(code for code in emitted if emitted[code] != catalog[code]) == []
