"""`dbprint context` over the shipped reference print, byte for byte, in each of its forms."""

from __future__ import annotations

import pytest

from tests.fixtures import context_golden


@pytest.fixture(scope="module")
def rendered() -> dict[str, str]:
    return context_golden.render()


@pytest.mark.parametrize("name", sorted(context_golden.GOLDENS))
def test_context_renders_to_its_golden(rendered: dict[str, str], name: str) -> None:
    golden = (context_golden.GOLDEN_DIR / name).read_text(encoding="utf-8")

    assert rendered[name] == golden, (
        "Run `python -m tests.fixtures.context_golden` and review the diff."
    )
