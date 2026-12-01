"""Times of day with a UTC offset, and the text the driver spells for each."""

from __future__ import annotations

from datetime import time, timedelta, timezone

from hypothesis import strategies as st


_OFFSET_LIMIT = 15 * 3600 + 59 * 60

ZONED_CLOCKS = st.lists(
    st.tuples(st.times(), st.integers(min_value=-_OFFSET_LIMIT, max_value=_OFFSET_LIMIT)),
    min_size=1,
    max_size=20,
)


def literals_and_spellings(drawn: list[tuple[time, int]]) -> tuple[list[str], list[str]]:
    """`HH:MM:SS.ffffff+HH:MM:SS` literals, and `time.isoformat()` of each with `Z` for a zero offset."""

    literals = []
    spellings = []

    for clock, seconds in drawn:
        sign = "-" if seconds < 0 else "+"
        hours, rest = divmod(abs(seconds), 3600)
        literals.append(f"{clock.isoformat()}{sign}{hours:02d}:{rest // 60:02d}:{rest % 60:02d}")
        spelling = clock.replace(tzinfo=timezone(timedelta(seconds=seconds))).isoformat()
        spellings.append(spelling[:-6] + "Z" if seconds == 0 else spelling)

    return literals, spellings
