"""`view.py` - every rendering rule the docs site must get right."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from markdown.util import ETX, STX

from dbprint.config import ConnectionConfig
from dbprint.docs import catalogue, view
from dbprint.engine.table_readings import live_annotations
from dbprint.spec.scope import scope_of


def _column(conn: ConnectionConfig, fqn: str, name: str) -> dict[str, Any]:
    found = catalogue.load_connections([conn])[0]
    artifacts = catalogue.load_table(found, fqn)
    assert artifacts is not None
    assert artifacts.statistics is not None

    return artifacts.statistics["columns"][name]


def _empty_conn() -> catalogue.PrintConnection:
    """A connection with no tables - `relationship_rows`' cross-table rejection lookup resolves
    to nothing for it.
    """

    return catalogue.PrintConnection(name="x", root=Path("/nonexistent"), manifest={}, tables={})


def _statistics(conn: ConnectionConfig, fqn: str) -> dict[str, Any]:
    found = catalogue.load_connections([conn])[0]
    artifacts = catalogue.load_table(found, fqn)
    assert artifacts is not None
    assert artifacts.statistics is not None

    return artifacts.statistics


class TestRowCountView:
    def test_fully_scanned_table_still_states_the_share(self, rich_conn: ConnectionConfig) -> None:
        # No `scope` block - SPEC 2.2.8 defines rows_scanned == row_count, so the share is 100%.
        found = catalogue.load_connections([rich_conn])[0]
        artifacts = catalogue.load_table(found, "seedbank.batch")
        assert artifacts is not None

        row_count = view.row_count_view(artifacts.entry, artifacts.statistics)

        assert row_count["rows_scanned"] == 300
        assert row_count["share"] == 1.0  # noqa: RUF069 - the expected value is an exact literal
        assert row_count["filter"] is None

    def test_scoped_table_reports_the_measured_share(self, scoped_conn: ConnectionConfig) -> None:
        found = catalogue.load_connections([scoped_conn])[0]
        artifacts = catalogue.load_table(found, "seedbank.curation_event")
        assert artifacts is not None

        row_count = view.row_count_view(artifacts.entry, artifacts.statistics)

        assert row_count["rows_scanned"] == 10_000
        assert row_count["share"] == 0.01  # noqa: RUF069 - the expected value is an exact literal

    def test_a_sampled_read_carries_its_sample_fraction(
        self,
        scoped_conn: ConnectionConfig,
    ) -> None:
        """`scope_view` already computes `sample`; `row_count_view` must carry it through, or a
        sampled read and a filtered read render identically.
        """

        found = catalogue.load_connections([scoped_conn])[0]
        artifacts = catalogue.load_table(found, "seedbank.curation_event")
        assert artifacts is not None

        row_count = view.row_count_view(artifacts.entry, artifacts.statistics)

        assert row_count["sample"] == 0.01  # noqa: RUF069 - the expected value is an exact literal

    def test_catalog_only_never_reports_a_scanned_share_even_if_row_count_is_set(self) -> None:
        """A catalog-only print never carries `row_count` (SPEC 2.2.15), so this guard only bites
        a hand-edited or foreign one - the scanned share must stay suppressed regardless.
        """

        row_count = view.row_count_view({}, {"catalog_only": True, "row_count": 300})

        assert row_count["row_count"] == 300
        assert row_count["rows_scanned"] is None
        assert row_count["share"] is None


class TestScopeView:
    def test_share_is_rows_scanned_over_row_count_not_sample(
        self,
        scoped_conn: ConnectionConfig,
    ) -> None:
        statistics = _statistics(scoped_conn, "seedbank.curation_event")

        scope = view.scope_view(statistics)

        assert scope is not None
        # 10_000/1_000_000 -> 0.01; sample=0.01 agrees numerically on purpose, so the
        # assertion below pins which field is read.
        assert scope["share"] == 0.01  # noqa: RUF069 - the expected value is an exact literal
        assert scope["rows_scanned"] == 10_000
        assert scope["sample"] == 0.01  # noqa: RUF069 - the expected value is an exact literal

    def test_share_none_when_row_count_absent_or_zero(self) -> None:
        no_row_count = view.scope_view({"scope": {"rows_scanned": 5}})
        zero_row_count = view.scope_view({"scope": {"rows_scanned": 5}, "row_count": 0})

        assert no_row_count is not None
        assert zero_row_count is not None
        assert no_row_count["share"] is None
        assert zero_row_count["share"] is None


class TestNullPatternsView:
    def test_present_when_a_column_has_nulls(self, rich_conn: ConnectionConfig) -> None:
        statistics = _statistics(rich_conn, "seedbank.batch")

        patterns = view.null_patterns_view(statistics)

        assert patterns is not None
        assert patterns["coverage_words"] == "every scanned row"
        assert {"columns": ["notes"], "count": 20} in patterns["patterns"]


class TestNullCompanions:
    def test_multi_column_entry_names_the_other_columns(
        self,
        companion_conn: ConnectionConfig,
    ) -> None:
        statistics = _statistics(companion_conn, "seedbank.botanist")
        patterns = view.null_patterns_view(statistics)

        assert view.null_companions(patterns, "email") == ["phone"]
        assert view.null_companions(patterns, "phone") == ["email"]

    def test_single_column_entry_names_no_companion(self, rich_conn: ConnectionConfig) -> None:
        # The only pattern is ["notes"] - an exact combination (SPEC 2.2.10), so no companion.
        statistics = _statistics(rich_conn, "seedbank.batch")
        patterns = view.null_patterns_view(statistics)

        assert view.null_companions(patterns, "notes") == []


class TestDependenciesView:
    def test_present(self, rich_conn: ConnectionConfig) -> None:
        statistics = _statistics(rich_conn, "seedbank.batch")

        deps = view.dependencies_view(statistics)

        assert deps == [
            {"determinant": "cultivar_id", "dependent": "cultivar_name", "strength": 1.0},
        ]


class TestDependsOnView:
    """SPEC 2.2.17: two encodings, so `None` and `[]` must never collapse into one."""

    def test_present_and_populated(self) -> None:
        assert view.depends_on_view({"depends_on": ["seedbank.taxon", "seedbank.herbarium"]}) == [
            "seedbank.taxon",
            "seedbank.herbarium",
        ]


class TestUnmeasuredView:
    """SPEC 2.2.1: the three table-level blocks whose absence is otherwise a positive claim."""

    def test_names_the_blocks_the_run_could_not_obtain(
        self,
        degraded_conn: ConnectionConfig,
    ) -> None:
        statistics = _statistics(degraded_conn, "seedbank.storage_reading")

        assert list(view.unmeasured_view(statistics)) == [
            "dependencies",
            "null_patterns",
            "physical_layout",
        ]


class TestColumnsEmptyNotice:
    def test_empty_columns_reads_as_not_read(self, empty_columns_conn: ConnectionConfig) -> None:
        statistics = _statistics(empty_columns_conn, "public.narrow")

        notice = view.columns_empty_notice(statistics)

        assert notice is not None
        assert "read" in notice.lower()  # about the READ, never a flat "the table has no columns"
        assert "empty table" not in notice.lower()


class TestCatalogOnlyNotice:
    def test_catalog_only_carries_a_notice(
        self,
        catalog_only_conn: ConnectionConfig,
    ) -> None:
        statistics = _statistics(catalog_only_conn, "public.active_curators_v")

        notice = view.catalog_only_notice(statistics)

        assert notice is not None
        assert "not" in notice.lower()


class TestSummaryCards:
    def test_counts_sensitive_and_redacted(self, rich_conn: ConnectionConfig) -> None:
        found = catalogue.load_connections([rich_conn])[0]
        artifacts = catalogue.load_table(found, "seedbank.batch")
        assert artifacts is not None
        assert artifacts.statistics is not None
        columns = artifacts.statistics["columns"]

        cards = view.summary_cards(columns, artifacts.relationships)

        assert cards["sensitive"] == 1  # cultivar_name carries inferred.sensitivity
        assert cards["n_columns"] == 4
        assert cards["refers_to"] == 1
        assert cards["referenced_by"] == 1


class TestDataThrough:
    """The "data through" card reads a column whose name records a creation or an update."""

    @staticmethod
    def _fresh(maximum: str) -> dict[str, object]:
        return {
            "classification": "temporal",
            "range": {"min": "2026-01-01", "max": maximum},
            "freshness": {"classification": "live", "max_age_days": 0},
        }

    def test_a_future_dated_column_claims_no_currency(self) -> None:
        cards = view.summary_cards({"matures_at": self._fresh("2027-01-01")}, None)

        assert cards["freshest"] is None


class TestCardinalityView:
    def test_averages_the_null_adjusted_ratio(self, companion_conn: ConnectionConfig) -> None:
        # 100/100, 75/(100-25), 40/(100-20) -> avg 0.8333; the raw ratio would give 0.717.
        statistics = _statistics(companion_conn, "seedbank.botanist")

        cardinality = view.cardinality_view(statistics["columns"], statistics["row_count"])

        assert cardinality is not None
        assert cardinality["avg"] == pytest.approx(2.5 / 3)
        assert cardinality["n_columns"] == 3


class TestCompletenessView:
    def test_averages_and_buckets_by_completeness(self, companion_conn: ConnectionConfig) -> None:
        # botanist_id 1.0 (full), email 0.75 (mid), phone 0.8 (mid) -> avg 0.85
        statistics = _statistics(companion_conn, "seedbank.botanist")

        completeness = view.completeness_view(statistics["columns"])

        assert completeness is not None
        assert completeness["avg"] == pytest.approx(0.85)
        assert dict(completeness["buckets"]) == {"full": 1, "high": 0, "mid": 2, "low": 0}


class TestValuesView:
    @pytest.mark.parametrize(
        ("count", "expected"),
        [
            (10.0, [("Gifted", 25), ("field", 20)]),
            ("10", [("field", 20), ("Gifted", 15)]),
            (9.5, [("field", 20), ("Gifted", 15)]),
        ],
    )
    def test_a_count_reads_as_an_integer_or_zero(
        self,
        count: object,
        expected: list[tuple[str, int]],
    ) -> None:
        col = {
            "values": [
                {"value": "field", "count": 20},
                {"value": "Gifted", "count": 15},
                {"value": "gifted", "count": count, "spelling_of": "Gifted"},
            ],
        }

        result = view.values_view(col)

        assert result is not None
        assert [(bar["value"], bar["count"]) for bar in result["bars"]] == expected
        assert all(type(bar["count"]) is int for bar in result["bars"])

    def test_a_dropped_value_reads_as_withheld_and_a_null_as_null(self) -> None:
        col = {
            "values": [{"count": 10}, {"value": None, "count": 5}, {"value": "NULL", "count": 2}],
        }

        result = view.values_view(col)

        assert result is not None
        assert [bar["value"] for bar in result["bars"]] == ["(value withheld)", "NULL", "'NULL'"]

    def test_a_null_value_renders_null_not_withheld(self) -> None:
        """`(withheld)` is redaction vocabulary; a genuine SQL null was never redacted."""

        col = {"values": [{"value": None, "count": 3}]}

        result = view.values_view(col)

        assert result is not None
        assert result["bars"][0]["value"] == "NULL"


class TestRangeView:
    def test_box_present_when_quartiles_and_range_agree(self, rich_conn: ConnectionConfig) -> None:
        col = _column(rich_conn, "seedbank.batch", "batch_id")

        result = view.range_view(col)

        assert result is not None
        assert result["box"] is not None
        assert result["box"]["median"] == pytest.approx(49.83, abs=0.5)

    def test_redacted_column_suppresses_box_and_percentiles_and_range(
        self,
        redacted_conn: ConnectionConfig,
    ) -> None:
        col = _column(redacted_conn, "seedbank.curator_profile", "born_on")

        result = view.range_view(col)

        assert result is not None
        assert result["redacted"] == "mask"
        assert result["box"] is None
        assert result["percentiles"] == []
        assert result["bounds"] is None

    def test_redacted_column_still_carries_freshness_and_frequencies(
        self,
        redacted_conn: ConnectionConfig,
    ) -> None:
        col = _column(redacted_conn, "seedbank.curator_profile", "born_on")

        result = view.range_view(col)

        assert result is not None
        assert result["freshness"] == {"max_age_days": 90, "classification": "dormant"}
        assert result["frequencies"] is not None

    def test_unrepresentable_bound_drops_the_box_but_keeps_the_percentile_list(
        self,
        edge_case_conn: ConnectionConfig,
    ) -> None:
        col = _column(edge_case_conn, "public.legacy_dates", "recorded_at")

        result = view.range_view(col)

        assert result is not None
        assert result["box"] is None  # p99/max fall outside the proleptic Gregorian calendar
        assert result["percentiles"]  # still listed - only the geometry is unrepresentable
        assert result["unrepresentable"] == ("max", "p99")


class TestSketchAvailable:
    def test_true_when_sketch_present(self, rich_conn: ConnectionConfig) -> None:
        col = _column(rich_conn, "seedbank.batch", "cultivar_id")

        assert view.sketch_available(col) is True


class TestColumnView:
    @pytest.mark.parametrize(("cardinality", "expected"), [(0, None), (1, "uniform")])
    def test_a_column_holding_no_value_has_no_distribution(
        self,
        cardinality: int,
        expected: str | None,
    ) -> None:
        stats = {
            "classification": "numeric",
            "null_count": 40,
            "null_rate": 1.0 if cardinality == 0 else 0.5,
            "cardinality": cardinality,
            "distribution": "uniform",
        }

        assert view.column_view("seed_count", stats, 40, None, {})["distribution"] == expected

    def test_a_rejected_field_leaves_the_notes_and_is_marked(self) -> None:
        stats = {
            "classification": "text",
            "null_count": 0,
            "null_rate": 0.0,
            "inferred": {
                "looks_like": "email",
                "sampled": 40,
                "matched": 40,
                "candidate_key": True,
                "sensitivity": "contact",
            },
        }
        annotations = {"email": {"rejected": ["sensitivity", "candidate_key"]}}

        rendered = view.column_view("email", stats, 40, None, annotations)

        assert rendered["notes"] == "looks like: email (40 of 40 sampled)"
        assert rendered["rejected_notes"] == ["candidate key", "detected: contact"]

    def test_a_degraded_column_carries_the_names_it_lost(
        self,
        degraded_conn: ConnectionConfig,
    ) -> None:
        col = _column(degraded_conn, "seedbank.storage_reading", "logged_at")

        rendered = view.column_view("logged_at", col, 300, None, {})

        assert rendered["unmeasured"] == (
            "distribution",
            "freshness",
            "frequencies",
            "percentiles",
            "quantized_count",
            "range",
            "values",
        )


class TestRelationshipRows:
    @pytest.mark.parametrize(("compared", "expected"), [(10, True), (9, False)])
    def test_a_join_measured_empty_reads_no_match_from_ten_compared_values(
        self,
        compared: int,
        expected: bool,
    ) -> None:
        observed = {
            "fanout_avg": 2.0,
            "target_coverage": 0.0,
            "containment": 0.0,
            "answerable_count": compared,
        }
        relationships = {
            "refers_to": [
                {
                    "column": ["a"],
                    "target_table": "t",
                    "target_column": ["b"],
                    "detection": "inferred",
                    "observed": observed,
                },
            ],
            "referenced_by": [
                {
                    "column": ["b"],
                    "referencer_table": "u",
                    "referencer_column": ["a"],
                    "detection": "inferred",
                    "observed": observed,
                },
            ],
        }

        rows = view.relationship_rows(_empty_conn(), "s.t", relationships, None)

        assert rows["refers_to"][0]["no_match"] is expected
        assert rows["referenced_by"][0]["no_match"] is expected

    def test_every_edge_states_detection_both_directions(self, rich_conn: ConnectionConfig) -> None:
        found = catalogue.load_connections([rich_conn])[0]
        artifacts = catalogue.load_table(found, "seedbank.batch")
        assert artifacts is not None

        rows = view.relationship_rows(
            found,
            artifacts.fqn,
            artifacts.relationships,
            artifacts.relationships_annotations,
        )

        assert rows["refers_to"][0]["detection"] == "declared"
        assert rows["referenced_by"][0]["detection"] == "inferred"

    def test_observed_present_when_scope_compatible(self, rich_conn: ConnectionConfig) -> None:
        found = catalogue.load_connections([rich_conn])[0]
        artifacts = catalogue.load_table(found, "seedbank.batch")
        assert artifacts is not None

        rows = view.relationship_rows(
            found,
            artifacts.fqn,
            artifacts.relationships,
            artifacts.relationships_annotations,
        )

        assert rows["refers_to"][0]["observed"]["fanout_avg"] == 7.5  # noqa: RUF069 - the expected value is an exact literal

    def test_observed_states_the_scopes_were_compared_when_incompatible(self) -> None:
        """Distinct from `test_observed_is_none_when_never_measured` below: this edge WAS
        measured, and found incomparable - it must not collapse into the same None."""

        relationships = {
            "refers_to": [
                {
                    "column": ["a"],
                    "target_table": "t",
                    "target_column": ["b"],
                    "detection": "declared",
                    "observed": {"scope_compatible": False},
                },
            ],
            "referenced_by": [],
        }

        rows = view.relationship_rows(_empty_conn(), "s.t", relationships, None)

        assert rows["refers_to"][0]["observed"] == {"scope_compatible": False}

    def test_rejected_edge_carries_a_true_flag_and_its_note(
        self,
        rich_conn: ConnectionConfig,
    ) -> None:
        found = catalogue.load_connections([rich_conn])[0]
        artifacts = catalogue.load_table(found, "seedbank.batch")
        assert artifacts is not None

        rows = view.relationship_rows(
            found,
            artifacts.fqn,
            artifacts.relationships,
            artifacts.relationships_annotations,
        )

        # The rejection addresses seedbank.nonexistent, not the real edge, so it does not apply.
        assert rows["refers_to"][0]["rejected"] is False
        assert rows["refers_to"][0]["rejected_note"] is None

    @pytest.mark.parametrize(("detection", "rejected"), [("inferred", True), ("declared", False)])
    def test_in_rows_reads_the_referencer_tables_own_rejection(
        self,
        tmp_path: Path,
        detection: str,
        rejected: bool,
    ) -> None:
        """SPEC 2.7.2 has no `referenced_by` verdict - a rejection is authored only on the table
        owning the `refers_to` entry, so the target's page reads it from the referencer.
        """

        root = tmp_path / "prints" / "primary"
        (root / "public" / "accession").mkdir(parents=True)
        (root / "public" / "taxon").mkdir(parents=True)
        tables = {
            "public.accession": {
                "path": "public/accession",
                "artifacts": {
                    "relationships": "relationships.yaml",
                    "relationships_annotations": "relationships.annotations.yaml",
                },
            },
            "public.taxon": {
                "path": "public/taxon",
                "artifacts": {"relationships": "relationships.yaml"},
            },
        }
        conn = catalogue.PrintConnection(name="primary", root=root, manifest={}, tables=tables)

        (root / "public/accession/relationships.yaml").write_text(
            yaml.safe_dump(
                {
                    "refers_to": [
                        {
                            "column": ["taxon_id"],
                            "target_table": "public.taxon",
                            "target_column": ["id"],
                            "detection": detection,
                        },
                    ],
                    "referenced_by": [],
                },
            ),
        )
        (root / "public/accession/relationships.annotations.yaml").write_text(
            yaml.safe_dump(
                {
                    "format_version": 1,
                    "refers_to": [
                        {
                            "column": ["taxon_id"],
                            "target_table": "public.taxon",
                            "target_column": ["id"],
                            "verdict": "rejected",
                            "note": "name collision, not a real key",
                        },
                    ],
                },
            ),
        )
        taxon_relationships = {
            "refers_to": [],
            "referenced_by": [
                {
                    "column": ["id"],
                    "referencer_table": "public.accession",
                    "referencer_column": ["taxon_id"],
                    "detection": detection,
                },
            ],
        }

        rows = view.relationship_rows(conn, "public.taxon", taxon_relationships, None)

        # A verdict on a declared edge is void (SPEC 2.7.2): no marker, no note.
        assert rows["referenced_by"][0]["rejected"] is rejected
        assert rows["referenced_by"][0]["rejected_note"] == (
            "name collision, not a real key" if rejected else None
        )


class TestMentionSegments:
    def test_a_word_boundary_mention_is_its_own_run(self) -> None:
        assert view.mention_segments("See cultivar for species.", {"cultivar": "/c"}) == [
            ("See ", None),
            ("cultivar", "/c"),
            (" for species.", None),
        ]

    def test_the_longest_key_wins(self) -> None:
        targets = {"cultivar": "/c", "cultivar_id": "#col-cultivar_id"}

        assert view.mention_segments("cultivar_id", targets) == [
            ("cultivar_id", "#col-cultivar_id"),
        ]

    def test_a_part_of_a_longer_word_is_not_a_mention(self) -> None:
        assert view.mention_segments("cultivars_x", {"cultivar": "/c"}) == [("cultivars_x", None)]

    @pytest.mark.parametrize(
        "text",
        [
            "https://seedbank.example/cultivar/map",
            "www.seedbank.example/cultivar",
            "mailto:cultivar@seedbank.example",
            "cultivar@seedbank.example",
            f"{STX}cultivar{ETX}",
        ],
    )
    def test_a_mention_inside_an_address_or_placeholder_is_passed_over(self, text: str) -> None:
        assert view.mention_segments(f"see {text} now", {"cultivar": "/c"}) == [
            (f"see {text} now", None),
        ]

    def test_no_targets_returns_the_text_as_one_run(self) -> None:
        assert view.mention_segments("plain text", {}) == [("plain text", None)]


class TestBuildTableView:
    def test_composes_every_section(self, rich_conn: ConnectionConfig) -> None:
        found = catalogue.load_connections([rich_conn])[0]
        artifacts = catalogue.load_table(found, "seedbank.batch")
        assert artifacts is not None

        page = view.build_table_view(found, artifacts)

        assert page["fqn"] == "seedbank.batch"
        assert page["adapter"] == "postgres"
        assert page["grain"] is not None
        assert page["null_patterns"] is not None
        assert page["physical_layout"] is not None
        assert page["dependencies"]
        assert len(page["columns"]) == 4
        assert page["diagram"] is not None
        assert page["columns_empty_notice"] is None
        assert page["cardinality"] is not None
        assert page["completeness"] is not None
        assert page["mentions"]["cultivars"] == page["mentions"]["cultivar"]

    def test_composes_both_grains_of_the_marker(self, degraded_conn: ConnectionConfig) -> None:
        found = catalogue.load_connections([degraded_conn])[0]
        artifacts = catalogue.load_table(found, "seedbank.storage_reading")
        assert artifacts is not None

        page = view.build_table_view(found, artifacts)

        assert list(page["unmeasured"]) == ["dependencies", "null_patterns", "physical_layout"]
        assert page["physical_layout"] is None
        assert page["null_patterns"] is None
        assert page["dependencies"] == []
        by_name = {col["name"]: col for col in page["columns"]}
        assert by_name["logged_at"]["unmeasured"]
        assert by_name["reading_id"]["unmeasured"] == ()

    def test_empty_columns_table_composes_the_notice_instead_of_a_skyline(
        self,
        empty_columns_conn: ConnectionConfig,
    ) -> None:
        found = catalogue.load_connections([empty_columns_conn])[0]
        artifacts = catalogue.load_table(found, "public.narrow")
        assert artifacts is not None

        page = view.build_table_view(found, artifacts)

        assert page["columns_empty_notice"] is not None
        assert page["skyline"] == []
        assert page["columns"] == []

    def test_a_column_with_no_cardinality_ratio_is_not_plotted_and_coverage_narrows(
        self,
    ) -> None:
        """An `unsupported` column is not drawn as a fabricated least-unique bar."""

        conn = catalogue.PrintConnection(
            name="primary",
            root=Path("/does/not/matter"),
            manifest={"adapter": "postgres"},
            tables={},
        )
        artifacts = catalogue.TableArtifacts(
            fqn="public.mixed",
            entry={},
            ddl=None,
            statistics={
                "row_count": 10,
                "columns": {
                    "measured": {"classification": "text", "cardinality_ratio": 0.5},
                    "opaque": {"classification": "unsupported"},
                },
            },
            relationships=None,
            description=None,
            statistics_annotations=None,
            relationships_annotations=None,
            missing=(),
        )

        page = view.build_table_view(conn, artifacts)

        names = {s["name"] for s in page["skyline"]}
        assert names == {"measured"}
        assert page["skyline_coverage"] == {"measured": 1, "total": 2}

    def test_a_corrupt_relationships_file_is_named_beside_the_empty_related_tables(
        self,
    ) -> None:
        """The empty "no related tables" state alone would read as a clean absence; the notice
        distinguishes it by saying the file exists and could not be read.
        """

        conn = catalogue.PrintConnection(
            name="primary",
            root=Path("/does/not/matter"),
            manifest={"adapter": "postgres"},
            tables={},
        )
        artifacts = catalogue.TableArtifacts(
            fqn="public.orphan",
            entry={},
            ddl=None,
            statistics={"row_count": 1, "columns": {}},
            relationships=None,
            description=None,
            statistics_annotations=None,
            relationships_annotations=None,
            missing=(),
            corrupted=("relationships",),
        )

        page = view.build_table_view(conn, artifacts)

        assert page["relationships"]["refers_to"] == []
        assert "relationships" in page["corrupted_artifacts_notice"]

    def test_catalog_only_view_suppresses_every_measured_aggregate(
        self,
        catalog_only_conn: ConnectionConfig,
    ) -> None:
        """SPEC 2.2.15: the table-wide aggregates would fabricate a measurement, so none render."""

        found = catalogue.load_connections([catalog_only_conn])[0]
        artifacts = catalogue.load_table(found, "public.active_curators_v")
        assert artifacts is not None

        page = view.build_table_view(found, artifacts)

        assert page["cards"] is None
        assert page["cardinality"] is None
        assert page["completeness"] is None
        assert page["skyline"] == []
        assert len(page["columns"]) == 2
        assert page["columns_empty_notice"] is None
        assert page["catalog_only_notice"] is not None

    def test_a_measured_table_carries_no_catalog_only_notice(
        self,
        rich_conn: ConnectionConfig,
    ) -> None:
        found = catalogue.load_connections([rich_conn])[0]
        artifacts = catalogue.load_table(found, "seedbank.batch")
        assert artifacts is not None

        page = view.build_table_view(found, artifacts)

        assert page["catalog_only_notice"] is None


class TestTheContextView:
    def test_a_table_carries_both_purposes(self, rich_conn: ConnectionConfig) -> None:
        found = catalogue.load_connections([rich_conn])[0]
        artifacts = catalogue.load_table(found, "seedbank.batch")
        assert artifacts is not None

        context = view.build_table_view(found, artifacts)["context"]

        assert set(context) == {"profile", "query"}
        assert context["profile"].startswith("# Table: seedbank.batch")
        assert "## Column values" in context["query"]
        assert "## Column values" not in context["profile"]
        assert context["profile"].endswith("\n") and not context["profile"].endswith("\n\n")

    def test_a_schema_covers_every_table_under_the_connection_header(
        self,
        rich_conn: ConnectionConfig,
    ) -> None:
        found = catalogue.load_connections([rich_conn])[0]
        result = view.build_schema_view(found, "seedbank")

        assert result is not None
        for purpose in ("profile", "query"):
            text = result["context"][purpose]

            assert text.startswith("# Context for connection primary (2 tables)"), purpose
            assert text.index("# Table: seedbank.batch") < text.index("# Table: seedbank.cultivar")


class TestBuildSchemaView:
    def test_counts_intra_schema_edges_only(self, rich_conn: ConnectionConfig) -> None:
        found = catalogue.load_connections([rich_conn])[0]

        result = view.build_schema_view(found, "seedbank")

        assert result is not None
        assert set(result["tables"]) == {"seedbank.batch", "seedbank.cultivar"}
        assert result["n_edges"] == 1

    def test_unknown_schema_is_none(self, rich_conn: ConnectionConfig) -> None:
        found = catalogue.load_connections([rich_conn])[0]

        assert view.build_schema_view(found, "nonexistent") is None


class TestBuildIndexView:
    def test_one_entry_per_connection(self, rich_conn: ConnectionConfig) -> None:
        loaded = catalogue.load_connections([rich_conn])

        result = view.build_index_view(loaded)

        assert len(result) == 1
        assert result[0]["name"] == "primary"
        assert len(result[0]["tables"]) == 2


class TestValueListSpellings:
    """The docs page groups a value list's spellings as `dbprint context` does (SPEC 2.2.4)."""

    def test_a_member_folds_into_its_canonical_bar(self) -> None:
        col = {
            "values": [
                {"value": "Active", "count": 80},
                {"value": "ACTIVE", "count": 15, "spelling_of": "Active"},
                {"value": "dormant", "count": 5, "spelling_of": "Dormant"},
            ],
            "values_coverage": 1.0,
        }
        reading = view.values_view(col)
        assert reading is not None
        bars = reading["bars"]

        assert [(b["value"], b["count"], b["spellings"]) for b in bars] == [
            ("Active", 95, ["ACTIVE"]),
            ("dormant", 5, []),
        ]


_PLAIN_COLUMN = {"classification": "numeric", "null_count": 0, "null_rate": 0.0}
_MEASURED_EDGE = {
    "column": ["a"],
    "target_table": "t",
    "target_column": ["b"],
    "detection": "declared",
}
_INFERRED_EDGE = {**_MEASURED_EDGE, "detection": "inferred"}
_NO_EDGES = {"refers_to": [], "referenced_by": []}


def _present(value: Any) -> Any:
    assert value is not None

    return value


def _scan_share(statistics: dict[str, Any] | None) -> tuple[Any, Any]:
    row_count = view.row_count_view({"row_count": 300}, statistics)

    return row_count["rows_scanned"], row_count["share"]


def _keys(statistics: dict[str, Any], annotations: dict[str, Any] | None = None) -> Any:
    return _present(view.grain_view(statistics, annotations))["key_list"]


def _grain_state(search: dict[str, Any] | None) -> Any:
    grain: dict[str, Any] = {"keys": []}

    if search is not None:
        grain["search"] = search

    return _present(view.grain_view({"grain": grain}))["state"]


def _freshest(columns: dict[str, Any]) -> Any:
    return view.summary_cards(columns, None)["freshest"]["column"]


def _rendered(column: dict[str, Any], row_count: int | None = None, **kwargs: Any) -> Any:
    return view.column_view("c", column, row_count, None, {}, **kwargs)


def _relationship_row(
    relationships: dict[str, Any],
    side: str,
    annotations: dict[str, Any] | None = None,
) -> dict[str, Any]:
    rows = view.relationship_rows(_empty_conn(), "s.t", relationships, annotations)

    return rows[side][0]


def _annotated(entry: dict[str, Any]) -> Any:
    return view.column_view("c", _PLAIN_COLUMN, 10, None, {"c": entry})


def _verdict_on_a_declared_edge() -> tuple[Any, Any, bool]:
    verdict = {**_MEASURED_EDGE, "verdict": "rejected", "note": "a bed code"}
    row = _relationship_row(
        {"refers_to": [_MEASURED_EDGE], "referenced_by": []},
        "refers_to",
        {"refers_to": [verdict]},
    )
    notes = view.column_view(
        "a",
        {"classification": "categorical", "null_count": 0, "null_rate": 0.0},
        10,
        {"refers_to": [_MEASURED_EDGE], "referenced_by": []},
        {},
        relationship_annotations=[verdict],
    )["notes"]

    return row["rejected"], row["rejected_note"], "FK: t.b (declared)" in notes


def _cardinality_counts(columns: dict[str, Any], row_count: int) -> tuple[Any, Any]:
    cardinality = _present(view.cardinality_view(columns, row_count))

    return cardinality["n_columns"], cardinality["n_total"]


def _saturates(column: dict[str, Any], row_count: int | None, scope_block: dict[str, Any]) -> Any:
    scope = scope_of({"row_count": row_count, **scope_block}) if scope_block else None

    return _present(view.cardinality_cell(column, row_count, scope))["saturates"]


_READINGS = [
    pytest.param(lambda: _scan_share(None), (None, None), id="no statistics, no scan share"),
    pytest.param(
        lambda: _keys({"grain": {"keys": [{"columns": ["batch_id"], "detection": "declared"}]}}),
        [{"columns": ["batch_id"], "detection": "declared"}],
        id="declared keys",
    ),
    pytest.param(lambda: _grain_state(None), "not_determined", id="no search is not determined"),
    pytest.param(lambda: _grain_state({}), "not_determined", id="a search with no outcome"),
    pytest.param(lambda: _grain_state({"exhausted": True}), "exhausted", id="nothing was found"),
    pytest.param(lambda: _grain_state({"exhausted": False}), "bounded", id="the search gave up"),
    pytest.param(
        lambda: _keys({}, {"grain": {"keys": [{"columns": ["a", "b"]}]}}),
        [{"columns": ["a", "b"], "detection": "annotated"}],
        id="an annotated key alone still renders, with no note key",
    ),
    pytest.param(
        lambda: _keys(
            {"grain": {"keys": [{"columns": ["id"], "detection": "declared"}]}},
            {"grain": {"keys": [{"columns": ["a", "b"], "note": "business key"}]}},
        ),
        [
            {"columns": ["id"], "detection": "declared"},
            {"columns": ["a", "b"], "detection": "annotated", "note": "business key"},
        ],
        id="an annotated key rides beside the measured one",
    ),
    pytest.param(
        lambda: _present(
            view.null_patterns_view(
                {"null_patterns": {"coverage": 0.5, "coverage_method": "bounded"}},
            ),
        )["coverage_method"],
        "bounded",
        id="the coverage method reaches the view",
    ),
    pytest.param(
        lambda: view.depends_on_view({"depends_on": []}),
        [],
        id="an empty depends_on means the catalog found nothing",
    ),
    pytest.param(
        lambda: view.depends_on_view({}),
        None,
        id="an absent depends_on means the run could not ask",
    ),
    pytest.param(
        lambda: view.unmeasured_view({"unmeasured": "null_patterns"}),
        {},
        id="a bare string marker names no block",
    ),
    pytest.param(
        lambda: _freshest(
            {
                "matures_at": TestDataThrough._fresh("2027-01-01"),
                "updated_at": TestDataThrough._fresh("2026-09-01"),
            },
        ),
        "updated_at",
        id="an update stamp wins over a later future date",
    ),
    pytest.param(
        lambda: _freshest(
            {"updatedat": {**TestDataThrough._fresh("2026-09-01"), "physical_name": "updatedAt"}},
        ),
        "updatedat",
        id="a camel-case update stamp is read through its physical name",
    ),
    pytest.param(
        lambda: view.cardinality_view({"a": {"cardinality": 0, "null_count": 10}}, 10),
        None,
        id="an all-null column contributes no ratio",
    ),
    pytest.param(
        lambda: view.cardinality_view({"a": {"cardinality": 5, "null_count": 0}}, None),
        None,
        id="no rows scanned anywhere, no ratio",
    ),
    pytest.param(
        lambda: [
            bar["pct"]
            for bar in _present(
                view.values_view(
                    {"values": [{"value": "a", "count": 10}, {"value": "b", "count": 5}]},
                ),
            )["bars"]
        ],
        [100.0, 50.0],
        id="value bars are relative to the top entry",
    ),
    pytest.param(
        lambda: [
            key
            for key, _ in _present(
                view.range_view(
                    {
                        "classification": "numeric",
                        "range": {"min": 0, "max": 100},
                        "percentiles": {"p01": 1, "p25": 25, "p50": 50, "p75": 75, "p99": 99},
                    },
                ),
            )["percentiles"]
        ],
        ["p01", "p25", "p50", "p75", "p99"],
        id="the full percentile set is listed, not only the quartiles",
    ),
    pytest.param(
        lambda: dict(view.skyline_legend())["key"],
        "FK candidate",
        id="the key bucket is labelled FK candidate",
    ),
    pytest.param(
        lambda: view.skyline_bar(
            {"classification": "foreign_key_candidate", "null_rate": 0.0},
            50.0,
        )["bucket"],
        "key",
        id="a foreign key candidate buckets under key, not identifier",
    ),
    pytest.param(
        lambda: view.skyline_bar({"classification": "made_up", "null_rate": 0.0}, 10.0)["bucket"],
        "unsupported",
        id="an unknown classification falls back to unsupported",
    ),
    pytest.param(
        lambda: [
            _rendered(
                {"sql_type": "numeric", "classification": "numeric", "zero_count": 60},
            )["zero_count"],
            _rendered({"sql_type": "numeric", "classification": "numeric"})["empty_count"],
        ],
        [60, None],
        id="a degenerate census passes through",
    ),
    pytest.param(
        lambda: _rendered(
            {
                "sql_type": "text",
                "classification": "text",
                "length": {"min": 2, "max": 4000, "avg": 187.4, "p95": 512.0},
            },
        )["length"],
        {"min": 2, "max": 4000, "avg": 187.4, "p95": 512.0},
        id="a length passes through",
    ),
    pytest.param(
        lambda: view.column_view(
            "seed_count",
            _PLAIN_COLUMN,
            40,
            None,
            {"seed_count": {"rejected": ["epoch_unit"]}},
        )["rejected_notes"],
        [],
        id="a stale rejection marks nothing",
    ),
    pytest.param(
        lambda: (
            "500"
            in _rendered(
                {
                    "sql_type": "text",
                    "classification": "text",
                    "inferred": {"looks_like": "uuid", "sampled": 50, "matched": 50},
                },
                profile={"looks_like": {"sample_size": 500}},
            )["notes"]
        ),
        True,
        id="the profile reaches the configured sample size hedge",
    ),
    pytest.param(
        lambda: _relationship_row(
            {
                "refers_to": [],
                "referenced_by": [
                    {**_INFERRED_EDGE, "referencer_table": "t", "referencer_column": ["b"]},
                ],
            },
            "referenced_by",
        )["on_delete"],
        None,
        id="no filler on_delete on an inferred edge",
    ),
    pytest.param(
        lambda: _relationship_row(
            {"refers_to": [_MEASURED_EDGE], "referenced_by": []},
            "refers_to",
        )["observed"],
        None,
        id="observed is none when never measured",
    ),
    pytest.param(
        lambda: _relationship_row(
            {
                "refers_to": [
                    {
                        **_MEASURED_EDGE,
                        "observed": {
                            "fanout_avg": 1.0,
                            "target_coverage": 1.0,
                            "containment": 0.5,
                            "answerable_count": 7,
                            "scope_compatible": True,
                        },
                    },
                ],
                "referenced_by": [],
            },
            "refers_to",
        )["observed"]["answerable_count"],
        7,
        id="observed carries its answerable count",
    ),
    pytest.param(
        lambda: [
            _relationship_row(
                {"refers_to": [_INFERRED_EDGE], "referenced_by": []},
                "refers_to",
                {"refers_to": [{**_INFERRED_EDGE, "verdict": "rejected"}]},
            )[key]
            for key in ("rejected", "rejected_note")
        ],
        [True, None],
        id="a rejection with no note is still flagged",
    ),
    pytest.param(
        _verdict_on_a_declared_edge,
        (False, None, True),
        id="a verdict on a declared edge marks nothing",
    ),
    pytest.param(
        lambda: sorted(
            live_annotations(
                {"cultivar_id": {"note": "n"}, "stale_column_name": {"note": "n"}},
                {"columns": {"cultivar_id": {}}},
            ),
        ),
        ["cultivar_id"],
        id="a stale annotation key is filtered out",
    ),
    pytest.param(
        lambda: sorted(live_annotations({"x": {"note": "n"}}, None)),
        ["x"],
        id="no statistics keeps every annotation key",
    ),
    pytest.param(
        lambda: live_annotations({"x": {"note": "n"}}, {"columns": {}}),
        {},
        id="an empty columns map keeps no annotation key",
    ),
    pytest.param(
        lambda: sorted(
            live_annotations(
                {"x": {"note": "n"}},
                {"scope": {"rows_scanned": 0, "filter": "id < 0"}, "columns": {}},
            ),
        ),
        ["x"],
        id="a scan that read no row keeps every annotation key",
    ),
    pytest.param(
        lambda: _cardinality_counts(
            {"a": {"cardinality": None}, "b": {"cardinality": 5, "null_count": 0}},
            5,
        ),
        (1, 2),
        id="an unsupported column is left out of the cardinality average",
    ),
    pytest.param(
        lambda: dict(
            _present(view.completeness_view({"a": {"null_rate": 0.05}, "b": {"null_rate": 0.9}}))[
                "buckets"
            ],
        ),
        {"full": 0, "high": 1, "mid": 0, "low": 1},
        id="a high and a low completeness bucket",
    ),
    pytest.param(
        lambda: all(
            kind
            in _present(
                view.corrupted_artifacts_notice(("relationships", "statistics_annotations")),
            )
            for kind in ("relationships", "statistics_annotations")
        ),
        True,
        id="every corrupted kind is named",
    ),
    pytest.param(
        lambda: sorted(
            view.skyline_heights(
                {
                    "measured": {"cardinality_ratio": 0.5},
                    "unsupported_col": {"classification": "unsupported"},
                },
            ),
        ),
        ["measured"],
        id="a column with no cardinality ratio is left out of the skyline",
    ),
    pytest.param(
        lambda: view.skyline_heights({"a": {}, "b": {"classification": "unsupported"}}),
        {},
        id="every column unmeasured yields an empty map, not a full height",
    ),
    pytest.param(
        lambda: list(view.skyline_heights({"a": {"cardinality_ratio": 0.0}})),
        ["a"],
        id="a zero ratio is measured and included",
    ),
    pytest.param(
        lambda: _present(
            view.cardinality_cell({"cardinality": 5, "cardinality_method": "approximate"}, 100),
        )["approximate"],
        True,
        id="an approximate count is flagged",
    ),
    pytest.param(
        lambda: _saturates(
            {"cardinality": 10, "rows_scanned": 10},
            1000,
            {"scope": {"rows_scanned": 10}},
        ),
        "scanned_rows",
        id="saturation prefers the rows scanned over the row count",
    ),
    pytest.param(
        lambda: _saturates({"cardinality": 10}, 10, {}),
        "row_count",
        id="an unscoped cell saturates the row count",
    ),
    pytest.param(
        lambda: _saturates({"cardinality": 10}, None, {}),
        None,
        id="a missing row count saturates nothing",
    ),
    pytest.param(lambda: view.grain_view({}), None, id="an absent grain is none"),
    pytest.param(lambda: view.values_view({}), None, id="no value list and no coverage is none"),
    pytest.param(lambda: view.range_view({}), None, id="no range data at all is none"),
    pytest.param(lambda: view.cardinality_cell({}, 100), None, id="no cardinality is no cell"),
    pytest.param(lambda: view.sketch_available(_PLAIN_COLUMN), False, id="no sketch is no badge"),
    pytest.param(
        lambda: view.corrupted_artifacts_notice(()),
        None,
        id="nothing unreadable carries no notice",
    ),
    pytest.param(
        lambda: view.physical_layout_view(
            {
                "physical_layout": {
                    "mechanism": "cluster",
                    "keys": [{"expression": "cultivar_id", "column": "cultivar_id"}],
                },
            },
        ),
        {
            "mechanism": "cluster",
            "key_list": [{"expression": "cultivar_id", "column": "cultivar_id"}],
        },
        id="a declared layout names its mechanism and keys",
    ),
    pytest.param(
        lambda: _rendered(
            _PLAIN_COLUMN,
            null_patterns={"patterns": [{"columns": ["c", "phone"]}]},
        )["null_companions"],
        ["phone"],
        id="a column names the columns null on the same rows",
    ),
    pytest.param(
        lambda: _relationship_row(
            {"refers_to": [{**_MEASURED_EDGE, "on_delete": "RESTRICT"}], "referenced_by": []},
            "refers_to",
        )["on_delete"],
        "RESTRICT",
        id="a declared edge keeps its on_delete",
    ),
    pytest.param(
        lambda: _annotated({"note": "sown first"})["annotation_note"],
        "sown first",
        id="an authored note reaches the column view",
    ),
    pytest.param(
        lambda: _annotated({"claims": {"cardinality_ratio": "> 0.1"}})["annotation_claims"],
        [("cardinality_ratio", "> 0.1")],
        id="authored claims reach the column view",
    ),
    pytest.param(
        lambda: _annotated({"values": [{"value": 1, "note": "the type specimen"}]})[
            "annotation_values"
        ],
        [("1", "the type specimen")],
        id="authored value notes reach the column view",
    ),
]


@pytest.mark.parametrize(("reading", "expected"), _READINGS)
def test_a_view_does_not_claim_more_than_its_print_states(reading: Any, expected: Any) -> None:
    assert reading() == expected
