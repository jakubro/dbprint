"""The reference example must conform to v1 and match what the producer emits."""

from __future__ import annotations

from pathlib import Path
from typing import Any, get_args

import pytest
import yaml

from dbprint.adapters.base import Distribution
from dbprint.spec.classification import Classification
from dbprint.spec.looks_like import LooksLike
from dbprint.spec.redaction import MASK_PLACEHOLDER, Primitive
from dbprint.spec.sensitivity import Sensitivity
from tests._engine_run import conformance_errors
from tests._scripts import REPO_ROOT, load_script
from tests.conftest import PostgresCluster, normalize_print_tree


EXAMPLE = REPO_ROOT / "docs/format/v1/examples/production/prints/production"
EXAMPLE_VOCABULARY = REPO_ROOT / "docs/format/v1/examples/vocabulary/prints/vocabulary"


def test_reference_example_has_zero_errors() -> None:
    errors = conformance_errors(EXAMPLE)
    assert errors == [], "Reference example must conform with zero errors. Got:\n" + "\n".join(
        f"  {e.code} at {e.path}: {e.detail}" for e in errors
    )


def test_vocabulary_example_has_zero_errors() -> None:
    errors = conformance_errors(EXAMPLE_VOCABULARY)
    assert errors == [], "Vocabulary example must conform with zero errors. Got:\n" + "\n".join(
        f"  {e.code} at {e.path}: {e.detail}" for e in errors
    )


class TestTheExampleTeachesTheFieldsItIsTheDemonstrationOf:
    """An independent producer learns v1 from this directory and from nothing else.

    A normative field no committed artifact carries cannot be learned here.
    """

    def test_a_committed_column_declares_a_redaction(self) -> None:
        assert _marked_columns(), "no committed column carries a `redacted` marker"

    def test_a_redacted_column_names_the_category_it_was_matched_on(self) -> None:
        """A sensitivity-keyed rule redacts a column whose artifact shows what was detected."""

        sensitivity_matched = [
            name
            for name, column in _marked_columns()
            if column.get("inferred", {}).get("sensitivity")
        ]

        assert sensitivity_matched, "no redacted column was matched via a detected sensitivity"

    def test_a_redacted_column_can_be_matched_by_glob_alone(self) -> None:
        """A column-glob rule redacts a column with no sensitivity category - the escape hatch."""

        glob_matched = [
            name
            for name, column in _marked_columns()
            if not column.get("inferred", {}).get("sensitivity")
        ]

        assert glob_matched, "no redacted column demonstrates the column-glob escape hatch"

    def test_a_redaction_withholds_the_literals_and_keeps_the_measurements(self) -> None:
        """SPEC 2.2.9: a primitive withholds `value`, never the counts or cardinality."""

        checked = set()

        for payload in _statistics().values():
            for name, column in payload["columns"].items():
                values = column.get("values")
                primitive = column.get("redacted")

                if primitive is None or values is None:
                    continue

                non_null = payload["row_count"] - column["null_count"]

                if primitive == "mask":
                    assert {e["value"] for e in values} == {MASK_PLACEHOLDER}, name
                elif primitive == "drop":
                    assert all("value" not in e for e in values), name
                elif primitive == "hash":
                    literals = [e["value"] for e in values]
                    assert MASK_PLACEHOLDER not in literals, name
                    assert len(set(literals)) == len(literals), name

                assert column["cardinality"] >= len(values), name
                assert (
                    abs(column["values_coverage"] - sum(e["count"] for e in values) / non_null)
                    < 1e-6
                ), name
                checked.add(primitive)

        assert checked == {"mask", "drop", "hash"}, f"not all primitives exercised: {checked}"

    def test_every_marked_column_publishes_a_literal(self) -> None:
        """This print holds no covered column without a cell value, so every marker replaces one."""

        for name, column in _marked_columns():
            assert any(key in column for key in ("values", "range", "percentiles")), name

    def test_a_fully_enumerated_column_carries_a_shape(self) -> None:
        """The small-column case: every literal published, and a claim about their shape."""

        enumerated = [
            name
            for payload in _statistics().values()
            for name, column in payload["columns"].items()
            if column.get("values_coverage") == 1.0 and column.get("inferred", {}).get("looks_like")  # noqa: RUF069 - the expected value is an exact literal
        ]

        assert enumerated, "no column pairs an exhaustive value list with a `looks_like`"

    @pytest.mark.parametrize(
        ("vocabulary", "read", "spec_values"),
        [
            ("classification", lambda c: c["classification"], get_args(Classification)),
            ("looks_like", lambda c: c.get("inferred", {}).get("looks_like"), get_args(LooksLike)),
            (
                "sensitivity",
                lambda c: c.get("inferred", {}).get("sensitivity"),
                get_args(Sensitivity),
            ),
            ("redacted", lambda c: c.get("redacted"), get_args(Primitive)),
            ("distribution", lambda c: c.get("distribution"), get_args(Distribution)),
        ],
    )
    def test_every_value_of_each_vocabulary_the_spec_defines_appears(
        self,
        vocabulary: str,
        read: Any,
        spec_values: tuple[str, ...],
    ) -> None:
        """examples/README.md claims every one; the two examples together must show them all."""

        present = {
            read(column)
            for example in (EXAMPLE, EXAMPLE_VOCABULARY)
            for payload in _statistics(example).values()
            for column in payload["columns"].values()
        } - {None}

        assert present == set(spec_values), vocabulary

    def test_the_manifest_declares_every_file_the_print_holds(self) -> None:
        """SPEC 2.5: a manifest disagreeing with the directory is an inconsistent print."""

        manifest = yaml.safe_load((EXAMPLE / "manifest.yaml").read_text())

        for fqn, entry in manifest["tables"].items():
            on_disk = {p.name for p in (EXAMPLE / entry["path"]).iterdir() if p.is_file()}

            assert on_disk == set(entry.get("artifacts", {}).values()), fqn


class TestProducerAgreement:
    """The committed example must be what a real run emits, byte for byte.

    DDL is compared too, so a failure can mean `pg_dump`'s output moved: re-run `just example`.
    """

    def test_regenerating_reproduces_the_committed_tree(
        self,
        postgis: PostgresCluster,
        pgvector: PostgresCluster,
        tmp_path: Path,
    ) -> None:
        del pgvector
        generator = load_script("gen_reference_example")
        credentials = _fresh_database(postgis, generator)

        generator.build_example(credentials, tmp_path / "example")
        regenerated = normalize_print_tree(
            tmp_path / "example" / "prints" / generator.CONNECTION,
        )
        committed = normalize_print_tree(EXAMPLE)

        assert sorted(regenerated) == sorted(committed), "the set of emitted files moved"

        differing = [path for path in committed if committed[path] != regenerated[path]]
        assert not differing, (
            "the committed example is not what the producer emits; run `just example`.\n"
            + "\n".join(f"  {path}" for path in differing)
        )


class TestVocabularyProducerAgreement:
    """The committed vocabulary example must be what a real run emits, byte for byte."""

    def test_regenerating_reproduces_the_committed_tree(
        self,
        postgres_cluster: PostgresCluster,
        tmp_path: Path,
    ) -> None:
        generator = load_script("gen_vocabulary_example")
        credentials = _fresh_database(postgres_cluster, generator)

        generator.build_example(credentials, tmp_path / "example")
        regenerated = normalize_print_tree(
            tmp_path / "example" / "prints" / generator.CONNECTION,
        )
        committed = normalize_print_tree(EXAMPLE_VOCABULARY)

        assert sorted(regenerated) == sorted(committed), "the set of emitted files moved"

        differing = [path for path in committed if committed[path] != regenerated[path]]
        assert not differing, (
            "the committed vocabulary example is not what the producer emits; "
            "run `just example-vocabulary`.\n" + "\n".join(f"  {path}" for path in differing)
        )


def _statistics(example: Path = EXAMPLE) -> dict[str, dict[str, Any]]:
    """Every committed statistics.yaml the manifest declares, keyed by table."""

    manifest = yaml.safe_load((example / "manifest.yaml").read_text())
    out: dict[str, dict[str, Any]] = {}

    for fqn, entry in manifest["tables"].items():
        artifacts = entry.get("artifacts", {})

        if "statistics" in artifacts:
            out[fqn] = yaml.safe_load(
                (example / entry["path"] / artifacts["statistics"]).read_text(),
            )

    return out


def _marked_columns() -> list[tuple[str, dict[str, Any]]]:
    """Every committed column carrying a `redacted` marker, as (name, payload)."""

    return [
        (name, column)
        for payload in _statistics().values()
        for name, column in payload["columns"].items()
        if "redacted" in column
    ]


def _fresh_database(cluster: PostgresCluster, generator: Any) -> dict[str, str]:
    credentials = {
        "host": "127.0.0.1",
        "port": str(cluster.port),
        "database": generator.DATABASE,
        "user": cluster.superuser,
        "password": "postgres",
    }
    generator.support.create_database(credentials)

    return credentials


def _manifest() -> dict[str, Any]:
    return yaml.safe_load((EXAMPLE / "manifest.yaml").read_text())


def test_the_example_shows_a_switched_off_measurement() -> None:
    disabled = {
        path.parent.name: yaml.safe_load(path.read_text(encoding="utf-8")).get("disabled")
        for path in EXAMPLE.rglob("statistics.yaml")
    }

    assert {name: names for name, names in disabled.items() if names} == {
        "germination_by_taxon_mv": ["timeline"],
    }
