"""What the engine writes and renders for a table's grain - what identifies a row (SPEC 2.2.12).

The bounded search belongs to the adapters (`probe_grain`); these cover the half after it,
including the pruning and cap applied before the probe is called and the skips that leave
`search` absent rather than falsely `exhausted`.
"""

from __future__ import annotations

from itertools import combinations
from pathlib import Path
from typing import Any

import pytest
import yaml

from dbprint.adapters import (
    ColumnStats,
    MockAdapter,
    MockTable,
    UniqueKeyMeta,
)
from dbprint.config import ConnectionConfig, ProfileConfig, RelationshipsProfile, RuleConfig
from dbprint.engine import Engine, GenerateRequest
from dbprint.engine.context_assembler import AssemblyOptions, assemble
from tests._engine_run import artifact
from tests._prints import columns, mock_table


class TestDeclaredKeys:
    @pytest.mark.parametrize(
        ("kwargs", "grain"),
        [
            pytest.param(
                {
                    "unique_keys": [
                        UniqueKeyMeta(columns=("id",), primary=True),
                        UniqueKeyMeta(columns=("a", "b")),
                    ],
                },
                {
                    "keys": [
                        {"columns": ["id"], "detection": "declared"},
                        {"columns": ["a", "b"], "detection": "declared"},
                    ],
                },
                id="every arity, in declaration order",
            ),
            pytest.param(
                {
                    "unique_keys": [UniqueKeyMeta(columns=("id",), primary=True)],
                    "candidate_key_column": "id",
                },
                {"keys": [{"columns": ["id"], "detection": "declared"}]},
                id="a single-column key still emits beside candidate_key",
            ),
            pytest.param(
                {"unique_keys": [], "candidate_key_column": "id"},
                {"keys": []},
                id="no key and no measured grain is an empty list, not absence",
            ),
        ],
    )
    def test_declared_keys_are_emitted_whole(
        self,
        tmp_path: Path,
        kwargs: dict[str, Any],
        grain: dict[str, Any],
    ) -> None:
        options = dict(kwargs)
        payload = _generate(tmp_path, options.pop("unique_keys"), **options)

        assert payload["grain"]["keys"] == grain["keys"]


class TestMeasuredSearch:
    @pytest.mark.parametrize(
        ("kwargs", "grain"),
        [
            pytest.param(
                {"measured_pairs": {("a", "b")}},
                {
                    "keys": [{"columns": ["a", "b"], "detection": "measured"}],
                    "search": {"exhausted": True},
                },
                id="a measured pair is emitted and marked measured",
            ),
            pytest.param(
                {"measured_pairs": {("a", "lo"), ("b", "lo")}, "mode": "prune"},
                {"keys": [], "search": {"exhausted": True}},
                id="arithmetic pruning excludes a pair before any probe",
            ),
            pytest.param(
                {"measured_pairs": {("a", "e")}},
                {"keys": [], "search": {"exhausted": True}},
                id="a null-bearing column never enters a pair",
            ),
            pytest.param(
                {
                    "unique_keys": [UniqueKeyMeta(columns=("a", "b"))],
                    "measured_pairs": {("a", "b")},
                },
                {
                    "keys": [{"columns": ["a", "b"], "detection": "declared"}],
                    "search": {"exhausted": True},
                },
                id="a declared pair is not duplicated by the measured search",
            ),
            pytest.param(
                {},
                {"keys": [], "search": {"exhausted": True}},
                id="a space that fits the cap is exhausted",
            ),
        ],
    )
    def test_the_measured_search_emits_what_it_found_and_whether_it_finished(
        self,
        tmp_path: Path,
        kwargs: dict[str, Any],
        grain: dict[str, Any],
    ) -> None:
        options = dict(kwargs)
        payload = _generate(tmp_path, options.pop("unique_keys", []), **options)

        assert payload["grain"] == grain

    def test_exhausted_false_when_the_cap_cuts_the_search_short(self, tmp_path: Path) -> None:
        """9 null-free columns of equal cardinality make 36 prunable pairs - over the cap of 32."""

        # Every one of the 36 pairs is unique, so only the cap can stop at 32 reported keys.
        every_pair = set(combinations(_MODE_COLUMNS["wide"], 2))
        payload = _generate(tmp_path, unique_keys=[], measured_pairs=every_pair, mode="wide")

        assert payload["grain"]["search"] == {"exhausted": False}
        assert len(payload["grain"]["keys"]) == 32


class TestSkipConditions:
    @pytest.mark.parametrize(
        ("kwargs", "keys"),
        [
            pytest.param(
                {"unique_keys": [UniqueKeyMeta(columns=("id",), primary=True)], "sample": 0.5},
                [{"columns": ["id"], "detection": "declared"}],
                id="a narrowed read keeps declared keys",
            ),
            pytest.param({"unique_keys": [], "row_count": 0}, [], id="an empty table"),
            pytest.param(
                {"unique_keys": [], "candidate_key_column": "id"},
                [],
                id="an existing candidate key already answers the question",
            ),
        ],
    )
    def test_the_measured_search_is_skipped_and_leaves_search_absent(
        self,
        tmp_path: Path,
        kwargs: dict[str, Any],
        keys: list[dict[str, Any]],
    ) -> None:
        payload = _generate(tmp_path, measured_pairs={("a", "b")}, **kwargs)

        assert payload["grain"]["keys"] == keys
        assert "search" not in payload["grain"]

    def test_a_near_unique_candidate_key_does_not_suppress_the_measured_search(
        self,
        tmp_path: Path,
    ) -> None:
        """A flag carrying `candidate_key_exception` is a near-uniqueness ratio, not the
        answer a pair search gives (SPEC 4.2) - unlike an exact flag, it suppresses nothing.
        """

        payload = _generate(
            tmp_path,
            unique_keys=[],
            measured_pairs={("a", "b")},
            near_unique_column="id",
            row_count=100_000,
        )

        assert (
            payload["columns"]["id"]["inferred"]["candidate_key_exception"] == "measured_duplicates"
        )
        assert payload["grain"]["keys"] == [{"columns": ["a", "b"], "detection": "measured"}]
        assert payload["grain"]["search"] == {"exhausted": True}

    def test_an_approximate_candidate_key_is_an_estimate_and_suppresses_no_search(
        self,
        tmp_path: Path,
    ) -> None:
        payload = _generate(
            tmp_path,
            unique_keys=[],
            measured_pairs={("a", "b")},
            approximate_column="id",
            row_count=100_000,
        )

        assert payload["columns"]["id"]["inferred"]["candidate_key_exception"] == "estimated"
        assert payload["grain"]["keys"] == [{"columns": ["a", "b"], "detection": "measured"}]
        assert payload["grain"]["search"] == {"exhausted": True}


class TestContextRendering:
    def test_a_human_authored_grain_key_reaches_the_structured_formats(
        self,
        tmp_path: Path,
    ) -> None:
        root = _with_annotated_grain(tmp_path)
        manifest = yaml.safe_load((root / "manifest.yaml").read_text())
        rendered = yaml.safe_load(
            assemble(
                manifest,
                root,
                ["public.wide"],
                AssemblyOptions(format="yaml", include_ddl=False),
            ).text,
        )

        assert rendered["grain_annotations"]["keys"] == [
            {"columns": ["a", "b"], "note": "business key"},
        ]
        # The producer's own measurement is unchanged - still exactly the declared key.
        assert rendered["statistics"]["grain"]["keys"] == [
            {"columns": ["id"], "detection": "declared"},
        ]


def _with_annotated_grain(tmp_path: Path) -> Path:
    unique_keys = [UniqueKeyMeta(columns=("id",), primary=True)]
    _generate(tmp_path, unique_keys=unique_keys)
    root = tmp_path / "w"
    (root / "public" / "wide" / "statistics.annotations.yaml").write_text(
        yaml.safe_dump(
            {
                "format_version": 1,
                "columns": {},
                "grain": {"keys": [{"columns": ["a", "b"], "note": "business key"}]},
            },
        ),
    )
    _regenerate(tmp_path, unique_keys)

    return root


def _regenerate(tmp_path: Path, unique_keys: list[UniqueKeyMeta]) -> None:
    """Force a second run: only `generate` probes disk for a new annotation file (SPEC 2.7)."""

    conn = ConnectionConfig(
        name="w",
        adapter="postgres",
        output=tmp_path,
        profile=ProfileConfig(relationships=RelationshipsProfile(infer=False)),
    )
    fixture = _fixture(unique_keys, set(), None, 1000, "base")
    Engine(MockAdapter(fixture), conn, tmp_path).generate(GenerateRequest(force=True))


def _generate(
    tmp_path: Path,
    unique_keys: list[UniqueKeyMeta],
    *,
    measured_pairs: set[tuple[str, str]] | None = None,
    candidate_key_column: str | None = None,
    near_unique_column: str | None = None,
    approximate_column: str | None = None,
    sample: float | None = None,
    row_count: int = 1000,
    mode: str = "base",
) -> dict[str, Any]:
    rules = (
        (RuleConfig(profile={"read": {"tables": {"mode": "sample", "fraction": sample}}}),)
        if sample is not None
        else ()
    )
    conn = ConnectionConfig(
        name="w",
        adapter="postgres",
        output=tmp_path,
        rules=rules,
        profile=ProfileConfig(relationships=RelationshipsProfile(infer=False)),
    )
    fixture = _fixture(
        unique_keys,
        measured_pairs or set(),
        candidate_key_column,
        row_count,
        mode,
        near_unique_column,
        approximate_column,
    )
    Engine(MockAdapter(fixture), conn, tmp_path).generate()

    return artifact(tmp_path / "w", "public.wide")


# Per `mode`, the null-free columns a candidate pair is drawn from - "base" stays under the
# cap, "prune" adds a pruned column, "wide" exceeds it; `e` carries a null in every mode.
_MODE_COLUMNS: dict[str, tuple[str, ...]] = {
    "base": ("id", "a", "b"),
    "prune": ("a", "b", "lo"),
    "wide": ("w1", "w2", "w3", "w4", "w5", "w6", "w7", "w8", "w9"),
}


def _fixture(
    unique_keys: list[UniqueKeyMeta],
    measured_pairs: set[tuple[str, str]],
    candidate_key_column: str | None,
    row_count: int,
    mode: str,
    near_unique_column: str | None = None,
    approximate_column: str | None = None,
) -> dict[str, MockTable]:
    # The engine recomputes `candidate_key` from `cardinality`/`rows_scanned` (SPEC 4.2), never
    # from `ColumnStats.inferred`, so `candidate_key_column` works only through cardinality.
    def _column(cardinality: int, *, null_count: int = 0, approximate: bool = False) -> ColumnStats:
        return ColumnStats(
            sql_type="text",
            nullable=null_count > 0,
            null_count=null_count,
            null_rate=null_count / row_count if row_count else 0.0,
            cardinality=cardinality,
            cardinality_ratio=cardinality / row_count if row_count else 0.0,
            cardinality_method="approximate" if approximate else "exact",
            values=(),
            values_coverage=1.0,
            distribution="uniform",
        )

    names = (*_MODE_COLUMNS[mode], "e")
    # Half of row_count for an ordinary column, so mutual products clear row_count; 1 for `lo`,
    # whose products fall short. `id` becomes a genuine candidate key when a test asks.
    cardinalities = {name: max(row_count // 2, 1) for name in names}
    cardinalities["lo"] = 1
    cardinalities["e"] = max(row_count // 2, 1)

    if candidate_key_column is not None:
        cardinalities[candidate_key_column] = row_count

    # One short of unique: the ratio still clears SPEC 4.2's threshold, but an exact count short
    # of `row_count` earns `candidate_key_exception: measured_duplicates`, not a clean flag.
    if near_unique_column is not None:
        cardinalities[near_unique_column] = row_count - 1

    if approximate_column is not None:
        cardinalities[approximate_column] = row_count

    stats = {
        name: _column(
            cardinalities[name],
            null_count=(1 if name == "e" else 0),
            approximate=name == approximate_column,
        )
        for name in names
    }

    return {
        "public.wide": mock_table(
            "public.wide",
            columns(*((name, "text") for name in names)),
            stats,
            ddl="CREATE TABLE public.wide (placeholder text);\n",
            unique_keys=unique_keys,
            measured_unique_pairs=frozenset(measured_pairs),
            row_count=row_count,
        ),
    }
