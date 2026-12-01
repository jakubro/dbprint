"""Per-classification Notes synthesis templates."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from dbprint.engine import notes_synthesis
from dbprint.spec.scope import scope_of


def synthesize(column: dict[str, Any], fk_target: str | None = None, **kwargs: Any) -> str:
    """The Notes text alone for at most one edge; term keys are asserted in test_context_terms."""

    return notes_synthesis.synthesize(column, [fk_target] if fk_target else None, **kwargs).text


def _stats(classification: str, **fields: object) -> dict[str, object]:
    base: dict[str, object] = {
        "classification": classification,
        "null_rate": 0.0,
    }
    base.update(fields)

    return base


class TestNotesLeaveOutWhatCarriesNothing:
    """A fact a reader cannot act on costs its line and teaches the reader to skip lines."""

    def test_a_column_holding_no_value_has_no_distribution(self) -> None:
        s = _stats("categorical", values=[], values_coverage=1.0, cardinality=0)
        s["distribution"] = "uniform"

        assert "distribution" not in synthesize(s)


class TestCategorical:
    def test_full_enum_above_the_old_count_limit(self) -> None:
        """Exhaustiveness, not a count, decides - an 8-value complete domain renders in full."""

        values = [{"value": f"v{i}", "count": 1} for i in range(8)]
        s = _stats("categorical", cardinality=8, values=values, values_coverage=1.0)
        out = synthesize(s)

        assert out == "values (complete): " + ", ".join(f"'v{i}' (12.5%)" for i in range(8))
        assert "..." not in out

    def test_a_truncated_list_shows_its_top_5_and_the_share_they_cover(self) -> None:
        values = [{"value": f"v{i}", "count": 10 - i} for i in range(10)]
        s = _stats("categorical", cardinality=10, values=values, values_coverage=0.42)

        assert synthesize(s) == (
            "values (top 5, covering 30.5%): 'v0' (7.6%), 'v1' (6.9%), 'v2' (6.1%), "
            "'v3' (5.3%), 'v4' (4.6%)"
        )

    def test_a_truncated_list_mentions_no_entry_it_does_not_show(self) -> None:
        values = [{"value": f"v{i}", "count": 10 - i} for i in range(10)]
        s = _stats("categorical", cardinality=10, values=values, values_coverage=0.42)
        out = synthesize(s, profile={"statistics": {"top_n_values": 3}})

        assert "configured" not in out
        assert "total" not in out
        assert "..." not in out
        assert "distinct" not in out


class TestTemporal:
    def test_range_and_freshness(self) -> None:
        s = _stats(
            "temporal",
            range={"min": "2024-01-01", "max": "2026-06-08", "span_days": 889},
            percentiles={"p01": "2024-01-01", "p99": "2026-06-08"},
            freshness={"max_age_days": 1, "classification": "live"},
        )
        out = synthesize(s)
        assert "range: '2024-01-01' -> '2026-06-08' (889 days)" in out
        assert "freshness: live" in out


class TestText:
    def test_full_enum_when_exhaustive_takes_the_categorical_shape(self) -> None:
        """One criterion, one shape - `top:` says the opposite of a complete domain."""

        values = [{"value": f"v{i}", "count": 1} for i in range(6)]
        s = _stats("text", cardinality=6, values=values, values_coverage=1.0)
        out = synthesize(s)

        assert out == "values (complete): " + ", ".join(f"'v{i}' (16.7%)" for i in range(6))
        assert "top:" not in out


class TestSpatial:
    def test_a_withheld_extent_leaves_the_geometry(self) -> None:
        s = _stats(
            "spatial",
            sql_type="geometry",
            redacted="mask",
            geometry={
                "kinds": [{"kind": "point", "count": 3}],
                "dimensions": [{"dimensions": "xy", "count": 3}],
                "empty_count": 0,
            },
        )

        assert synthesize(s).startswith("spatial; point: 3")
        assert "extent" not in synthesize(s)


class TestTheNullsFact:
    """A nullable column states its measured null share or `none`; a NOT NULL one, nothing."""

    def test_a_share_under_one_percent_is_stated(self) -> None:
        s = _stats("numeric", nullable=True, null_count=8, null_rate=0.004)

        assert synthesize(s).endswith("; nulls: 0.4%")
        assert "nullable" not in synthesize(s)

    def test_a_scoped_none_carries_the_clause(self) -> None:
        scope = scope_of({"scope": {"rows_scanned": 90, "sample": 0.1}})
        s = _stats("numeric", nullable=True, null_count=0)

        assert synthesize(s, scope=scope) == "numeric; nulls: none over the rows scanned"

    def test_a_parts_null_share_under_scope_is_its_own_and_unqualified(self) -> None:
        scope = scope_of({"scope": {"rows_scanned": 90, "sample": 0.1}})
        part = _stats("categorical", occurrences=50, null_count=10, null_rate=0.2)

        assert synthesize(part, scope=scope) == "nulls: 20%"

    def test_an_unmeasured_null_count_states_nothing(self) -> None:
        s = _stats("numeric", nullable=True, unmeasured=["null_count", "null_rate"])
        s.pop("null_rate")

        assert synthesize(s) == "numeric; unmeasured: null_count, null_rate"


class TestDistribution:
    """`distribution` (SPEC 2.2.5) reaches every cell schema-required to carry it, redacted or not."""

    def test_temporal_carries_the_shape_word(self) -> None:
        s = _stats(
            "temporal",
            range={"min": "2024-01-01", "max": "2026-06-08", "span_days": 889},
            percentiles={"p01": "2024-01-01", "p99": "2026-06-08"},
            distribution="dominant_value",
        )
        out = synthesize(s)
        assert out.endswith("; distribution: dominant value")

    def test_fk_candidate_hints_only_mode_is_unaffected(self) -> None:
        """The docs site already renders `distribution` as its own badge - not repeated here."""

        s = _stats("foreign_key_candidate", distribution="imbalanced")
        out = synthesize(s, fk_target="public.a.id", hints_only=True)

        assert "imbalanced" not in out
        assert out == "FK: public.a.id"


class TestLooksLikeSuffix:
    def test_appended_when_detected(self) -> None:
        s = _stats(
            "text",
            values=[{"value": "a@b.com", "count": 2}],
            inferred={"looks_like": "email"},
        )
        assert synthesize(s).endswith("; looks like: email")

    def test_looks_like_sample_size_rides_the_verdict(self) -> None:
        s = _stats(
            "text",
            values=[{"value": "a@b.com", "count": 2}],
            inferred={"looks_like": "email"},
        )
        out = synthesize(s, profile={"looks_like": {"sample_size": 500}})

        assert out.endswith("; looks like: email (drawn 500)")

    @pytest.mark.parametrize("matched", [998, 3])
    def test_the_evidence_a_verdict_rests_on_rides_beside_it(self, matched: int) -> None:
        """The same `sampled`/`matched` pair `search_columns` already carries (SPEC 4.1.3)."""

        s = _stats(
            "text",
            values=[{"value": "a@b.com", "count": 2}],
            inferred={"looks_like": "email", "sampled": 1000, "matched": matched},
        )

        assert synthesize(s).endswith(f"; looks like: email ({matched} of 1000 sampled)")

    def test_evidence_and_the_configured_cap_ride_together(self) -> None:
        s = _stats(
            "text",
            values=[{"value": "a@b.com", "count": 2}],
            inferred={"looks_like": "email", "sampled": 500, "matched": 480},
        )
        out = synthesize(s, profile={"looks_like": {"sample_size": 500}})

        assert out.endswith("; looks like: email (480 of 500 sampled, 500 configured)")


class TestLooksLikeCandidateSuffix:
    """SPEC 4.1.3's near-miss: `looks_like_candidate_share` is a share of the sample, never a
    row-grain figure, so the sentence must name its population.
    """

    def test_the_share_names_its_population_as_sampled_values(self) -> None:
        s = _stats(
            "text",
            values=[{"value": "x", "count": 2}],
            inferred={"looks_like_candidate": "email", "looks_like_candidate_share": 0.53},
        )
        assert synthesize(s).endswith("; near: email (53% of sampled values, no verdict)")


class TestInferredFact:
    """One inferred field worded alone, as the Notes cell words it beside the rest."""

    _COLUMN = _stats(
        "text",
        values=[{"value": "a@b.org", "count": 1}],
        inferred={
            "looks_like": "email",
            "sampled": 9,
            "matched": 9,
            "candidate_key": True,
            "candidate_key_exception": "measured_duplicates",
            "sensitivity": "contact",
            "epoch_unit": "seconds",
        },
    )

    @pytest.mark.parametrize(
        ("field", "text"),
        [
            ("candidate_key", "candidate key (measured duplicates)"),
            ("looks_like", "looks like: email (9 of 9 sampled)"),
            ("looks_like_candidate", ""),
            ("sensitivity", "detected: contact"),
            ("epoch_unit", "epoch: seconds"),
        ],
    )
    def test_each_field_alone(self, field: Any, text: str) -> None:
        assert notes_synthesis.inferred_fact(self._COLUMN, field).text == text

    def test_a_near_miss_alone(self) -> None:
        column = _stats(
            "text",
            inferred={"looks_like_candidate": "email", "looks_like_candidate_share": 0.53},
        )

        assert notes_synthesis.inferred_fact(column, "looks_like_candidate").text == (
            "near: email (53% of sampled values, no verdict)"
        )

    def test_a_field_the_column_lacks_is_empty(self) -> None:
        column = _stats("numeric", range={"min": 1, "max": 9})

        assert notes_synthesis.inferred_fact(column, "epoch_unit").text == ""
        assert notes_synthesis.inferred_fact(column, "candidate_key").text == ""

    def test_the_profile_and_the_scope_shape_it_as_they_shape_the_cell(self) -> None:
        scope = scope_of({"scope": {"rows_scanned": 90, "sample": 0.1}})
        profile = {"looks_like": {"sample_size": 1000}}

        assert notes_synthesis.inferred_fact(self._COLUMN, "looks_like", profile=profile).text == (
            "looks like: email (9 of 9 sampled, 1000 configured)"
        )
        assert notes_synthesis.inferred_fact(self._COLUMN, "candidate_key", scope=scope).text == (
            "candidate key (measured duplicates) over the rows scanned"
        )


class TestCoverageMethodSuffix:
    """SPEC 2.2.4: `bounded` means the coverage figure is a clamp, not a raw measurement."""

    def test_bounded_is_stated(self) -> None:
        s = _stats(
            "categorical",
            cardinality=2,
            values=[{"value": "a", "count": 1}, {"value": "b", "count": 1}],
            values_coverage=1.0,
            values_coverage_method="bounded",
        )
        assert synthesize(s).endswith("; coverage bounded")

    def test_dropped_in_hints_only_mode(self) -> None:
        """The docs site carries its own `coverage_method` badge; notes should not repeat it."""

        s = _stats(
            "categorical",
            cardinality=2,
            values=[{"value": "a", "count": 1}, {"value": "b", "count": 1}],
            values_coverage=1.0,
            values_coverage_method="bounded",
            inferred={"candidate_key": True},
        )
        out = synthesize(s, hints_only=True)

        assert "candidate key" in out
        assert "bounded" not in out


class TestSensitivitySuffix:
    def test_phrased_as_a_detection(self) -> None:
        s = _stats(
            "categorical",
            cardinality=0,
            values=[],
            values_coverage=1.0,
            inferred={"sensitivity": "contact"},
        )
        assert synthesize(s).endswith("; detected: contact")


class TestEpochUnitSuffix:
    def test_appended_when_detected(self) -> None:
        s = _stats("numeric", range={"min": 1, "max": 9}, inferred={"epoch_unit": "seconds"})
        assert synthesize(s).endswith("; epoch: seconds")


class TestUnmeasuredSuffix:
    """SPEC 2.2.4: the one absence a reader must not take as a property of the column."""

    def test_it_leads_the_other_qualifiers(self) -> None:
        """It says the rest of the line describes a partial read, so it cannot trail one."""

        s = _stats(
            "temporal",
            null_rate=0.25,
            null_count=25,
            unmeasured=["distribution"],
        )
        line = synthesize(s)

        assert line.index("unmeasured") < line.index("null")


class TestUnrepresentableSuffix:
    def test_names_the_affected_fields(self) -> None:
        s = _stats(
            "temporal",
            range={"min": "1970-01-01", "max": "52030-01-01", "span_days": 15376234},
            unrepresentable=["max"],
        )
        assert synthesize(s).endswith("; unrepresentable: max")


class TestPhysicalLayoutKeySuffix:
    def test_suffix_added_when_marked(self) -> None:
        s = _stats(
            "numeric",
            range={"min": 0, "max": 1},
            percentiles={"p50": 0},
            physical_layout_key=True,
        )
        assert synthesize(s).endswith("; cluster/partition key")

    def test_suffix_precedes_the_null_rate_suffix(self) -> None:
        s = _stats(
            "numeric",
            range={"min": 0, "max": 1},
            percentiles={"p50": 0},
            physical_layout_key=True,
            null_rate=0.123,
            null_count=123,
        )
        assert synthesize(s).endswith("; cluster/partition key; nulls: 12.3%")


class TestARedactedColumnIsNotRenderedAsMeasured:
    """SPEC 2.2.9: a redacted value must never render as a measured NULL or zero."""

    @pytest.mark.parametrize("primitive", ["mask", "drop", "hash"])
    def test_a_populated_boolean_names_its_primitive_and_never_reports_zero_of_both(
        self,
        primitive: str,
    ) -> None:
        """An entry with no `value` key means dropped, not null - the two must stay distinct."""

        s = _stats(
            "boolean",
            redacted=primitive,
            values=[{"count": 270}, {"count": 10}],
        )
        out = synthesize(s)

        assert f"redacted: {primitive}" in out
        assert "true: 0" not in out
        assert "NULL" not in out
        assert "withheld (270), withheld (10)" in out

    @pytest.mark.parametrize("primitive", ["mask", "drop", "hash"])
    def test_a_categorical_shows_counts_and_no_literal(
        self,
        primitive: str,
    ) -> None:
        s = _stats(
            "categorical",
            redacted=primitive,
            cardinality=5,
            values=[{"count": 5}, {"count": 4}, {"count": 1}],
        )
        out = synthesize(s)

        assert out == (
            f"redacted: {primitive}; values (top 3, covering 100%): withheld (50%), "
            "withheld (40%), withheld (10%)"
        )
        assert "NULL" not in out

    @pytest.mark.parametrize("primitive", ["mask", "drop", "hash"])
    def test_a_text_column_shows_counts_without_fabricated_literals(self, primitive: str) -> None:
        s = _stats("text", redacted=primitive, values=[{"count": 412}, {"count": 98}])
        out = synthesize(s)

        assert "NULL" not in out
        assert "withheld (80.8%), withheld (19.2%)" in out

    @pytest.mark.parametrize("primitive", ["mask", "hash"])
    def test_substituted_bounds_are_not_presented_as_a_range(self, primitive: str) -> None:
        """A masked maximum still looks like a maximum; SPEC 2.2.9 forbids ordering it."""

        substitute = "[redacted]" if primitive == "mask" else "3f2a9c1e"
        s = _stats(
            "temporal",
            redacted=primitive,
            range={"min": substitute, "max": substitute, "span_days": 889},
            percentiles={"p01": substitute, "p99": substitute},
            freshness={"max_age_days": 1, "classification": "live"},
        )
        out = synthesize(s)

        assert "range" not in out
        assert substitute not in out
        assert "span: 889 days" in out
        assert "freshness: live" in out

    @pytest.mark.parametrize("primitive", ["mask", "hash"])
    def test_a_numeric_column_shows_no_substituted_bound(self, primitive: str) -> None:
        substitute = "[redacted]" if primitive == "mask" else "b70d5518"
        s = _stats(
            "numeric",
            redacted=primitive,
            range={"min": substitute, "max": substitute},
            percentiles={"p50": substitute},
        )
        out = synthesize(s)

        assert substitute not in out
        assert "range" not in out

    def test_the_null_rate_suffix_still_renders(self) -> None:
        """`null_rate` is untouched by redaction and is the one place NULL belongs."""

        s = _stats(
            "categorical",
            redacted="drop",
            cardinality=3,
            values=[{"count": 5}],
            null_rate=0.25,
            null_count=25,
        )

        assert synthesize(s).endswith("; nulls: 25%")

    def test_a_redacted_column_still_reports_its_candidate_key(self) -> None:
        """SPEC 2.2.9: detection describes the column, not the emitted literals."""

        s = _stats(
            "text",
            redacted="hash",
            values=[{"count": 1}],
            inferred={"candidate_key": True},
        )

        assert synthesize(s).endswith("; candidate key")

    @pytest.mark.parametrize(
        ("classification", "fields"),
        [
            ("boolean", {"values": [{"value": True, "count": 270}, {"value": False, "count": 10}]}),
            (
                "categorical",
                {"cardinality": 3, "values": [{"value": "a", "count": 5}]},
            ),
            ("text", {"values": [{"value": "a", "count": 200}]}),
            ("numeric", {"range": {"min": 0, "max": 100}, "percentiles": {"p50": 42}}),
        ],
    )
    def test_an_unredacted_column_is_untouched(
        self,
        classification: str,
        fields: dict[str, object],
    ) -> None:
        """The marker gates every branch; a column carrying none renders unmodified."""

        plain = synthesize(_stats(classification, **fields))
        marked = synthesize(_stats(classification, redacted="mask", **fields))

        assert plain != marked
        assert "redacted" not in plain

    def test_a_malformed_marker_is_not_rendered_as_a_primitive(self) -> None:
        """The marker comes from parsed YAML, which a hand can edit."""

        s = _stats("categorical", redacted=True, cardinality=2, values=[{"value": "a", "count": 2}])

        assert "redacted" not in synthesize(s)


class TestSpellingGroups:
    """SPEC 2.2.4: a group is one category, on a sampled list as much as an exhaustive one."""

    def test_a_sampled_list_marks_the_group_too(self) -> None:
        s = _stats(
            "categorical",
            cardinality=40,
            rows_scanned=200,
            values=[
                {"value": "Active", "count": 90},
                {"value": "Retired", "count": 50},
                {"value": "ACTIVE", "count": 10, "spelling_of": "Active"},
            ],
            values_coverage=0.75,
        )
        notes = synthesize(s)

        assert "'Active' (50%, 2 spellings)" in notes
        assert "ACTIVE" not in notes.replace("Active", "")


class TestScopedClaims:
    """Each claim one unread row could falsify carries the clause; measurements do not."""

    _SCOPE = scope_of({"scope": {"rows_scanned": 90, "sample": 0.1}})

    def test_a_complete_list_carries_the_clause(self) -> None:
        column = {
            "classification": "categorical",
            "cardinality": 2,
            "values": [{"value": "open", "count": 60}, {"value": "closed", "count": 30}],
            "values_coverage": 1.0,
        }

        assert synthesize(column, scope=self._SCOPE).startswith(
            "values (complete over the rows scanned): 'open' (66.7%), 'closed' (33.3%)",
        )
        assert synthesize(column).startswith("values (complete): 'open' (66.7%), 'closed' (33.3%)")

    def test_a_freshness_verdict_carries_the_clause_and_a_range_does_not(self) -> None:
        column = {
            "classification": "temporal",
            "range": {"min": "2020-01-01", "max": "2020-02-01"},
            "freshness": {"classification": "dormant", "max_age_days": 900},
        }
        note = synthesize(column, scope=self._SCOPE)

        assert "freshness: dormant over the rows scanned" in note
        assert "range: '2020-01-01' -> '2020-02-01'" in note


class TestTheFactGrammar:
    """Facts split on `; `, list entries on `, `; every string or timestamp is an SQL literal."""

    def test_separators_and_quotes_inside_a_value_stay_inside_its_literal(self) -> None:
        s = _stats(
            "categorical",
            cardinality=4,
            values=[
                {"value": "collector's pick", "count": 1},
                {"value": "sub; species", "count": 1},
                {"value": "variety, wild", "count": 1},
                {"value": "rank: form", "count": 1},
            ],
            values_coverage=1.0,
        )

        assert synthesize(s) == (
            "values (complete): 'collector''s pick' (25%), 'sub; species' (25%), "
            "'variety, wild' (25%), 'rank: form' (25%)"
        )

    def test_a_timestamp_loaded_as_a_datetime_keeps_the_artifact_spelling(self) -> None:
        s = _stats(
            "temporal",
            range={
                "min": datetime(2024, 1, 3, tzinfo=UTC),
                "max": datetime(2024, 10, 23, tzinfo=UTC),
            },
        )

        assert synthesize(s) == "range: '2024-01-03T00:00:00Z' -> '2024-10-23T00:00:00Z'"

    def test_a_control_character_is_double_quoted_with_escapes(self) -> None:
        s = _stats("text", values=[{"value": "dry\nseed", "count": 3}], values_coverage=0.5)

        assert synthesize(s) == 'values (top 1, covering 50%): "dry\\nseed" (50%)'

    def test_a_numeric_string_reads_apart_from_the_number(self) -> None:
        s = _stats(
            "categorical",
            cardinality=2,
            values=[{"value": "10", "count": 2}, {"value": 10, "count": 1}],
            values_coverage=1.0,
        )

        assert synthesize(s) == "values (complete): '10' (66.7%), 10 (33.3%)"

    @pytest.mark.parametrize(
        ("fields", "fact"),
        [
            ({"distribution": "long_tail"}, "distribution: long tail"),
            ({"distribution": "dominant_value"}, "distribution: dominant value"),
            ({"inferred": {"looks_like": "country_code"}}, "looks like: country code"),
            ({"inferred": {"sensitivity": "personal_name"}}, "detected: personal name"),
            (
                {
                    "inferred": {
                        "candidate_key": True,
                        "candidate_key_exception": "measured_duplicates",
                    },
                },
                "candidate key (measured duplicates)",
            ),
            ({"inferred": {"epoch_unit": "milliseconds"}}, "epoch: milliseconds"),
            (
                {
                    "inferred": {
                        "looks_like_candidate": "postal_code",
                        "looks_like_candidate_share": 0.5,
                    },
                },
                "near: postal code (50% of sampled values, no verdict)",
            ),
        ],
    )
    def test_an_enum_value_prints_as_words(self, fields: dict[str, object], fact: str) -> None:
        facts = synthesize(_stats("numeric", range={"min": 1, "max": 9}, **fields)).split("; ")

        assert fact in facts

    def test_a_freshness_verdict_prints_as_a_word(self) -> None:
        s = _stats("temporal", freshness={"classification": "live", "max_age_days": 1})

        assert synthesize(s) == "freshness: live"

    def test_a_percentile_field_takes_its_label_in_a_field_list(self) -> None:
        s = _stats("temporal", unrepresentable=["max", "p99", "p01"])

        assert synthesize(s).endswith("; unrepresentable: max, P99, P1")


class TestAValueCountReadsAsAnInteger:
    @pytest.mark.parametrize(
        ("count", "expected"),
        [
            (2.0, "values (complete): 'a' (60%), 'b' (40%)"),
            ("2", "values (complete): 'a' (100%), 'b' (0%)"),
            ("many", "values (complete): 'a' (100%), 'b' (0%)"),
            (False, "values (complete): 'a' (100%), 'b' (0%)"),
        ],
    )
    def test_a_whole_float_counts_and_anything_else_reads_zero(
        self,
        count: object,
        expected: str,
    ) -> None:
        s = _stats(
            "categorical",
            values=[{"value": "a", "count": 3}, {"value": "b", "count": count}],
            values_coverage=1.0,
        )

        assert synthesize(s).startswith(expected)


class TestEveryEdgeOfAColumn:
    """The FK fact lists each edge a human left standing, on whatever classification carries it."""

    def test_several_edges_form_one_list_in_the_order_given(self) -> None:
        targets = ["public.herbarium.id (declared)", "public.vault.id (measured)"]
        s = _stats("numeric", range={"min": 1, "max": 9})

        assert notes_synthesis.synthesize(s, targets).text == (
            "FK: public.herbarium.id (declared), public.vault.id (measured); range: 1 -> 9"
        )

    def test_a_composite_entry_stays_one_entry(self) -> None:
        targets = ["(site_id, plot_no) -> public.plot.(site_id, plot_no) (declared)"]

        assert notes_synthesis.synthesize(_stats("foreign_key_candidate"), targets).text == (
            "FK: (site_id, plot_no) -> public.plot.(site_id, plot_no) (declared)"
        )

    def test_a_join_measured_empty_records_its_detection_and_no_match(self) -> None:
        targets = ["public.garden.garden_code (inferred, no match)"]

        notes = notes_synthesis.synthesize(_stats("numeric"), targets)

        assert {"fk", "detection:inferred", "no_match"} <= notes.terms

    @pytest.mark.parametrize("detection", ["declared", "inferred", "measured"])
    def test_a_usable_join_records_its_detection_alone(self, detection: str) -> None:
        notes = notes_synthesis.synthesize(_stats("numeric"), [f"public.garden.id ({detection})"])

        assert f"detection:{detection}" in notes.terms
        assert "no_match" not in notes.terms

    def test_a_column_of_another_classification_with_no_edge_states_none(self) -> None:
        assert (
            "FK"
            not in notes_synthesis.synthesize(_stats("numeric", range={"min": 1, "max": 9})).text
        )


class TestADominantValueIsNamed:
    """`dominant_value` names the value and its share of the non-null scanned rows."""

    def test_on_a_categorical_column(self) -> None:
        s = _stats(
            "categorical",
            cardinality=2,
            values=[{"value": "species", "count": 95}, {"value": "genus", "count": 5}],
            values_coverage=1.0,
            distribution="dominant_value",
        )

        assert synthesize(s).endswith("; distribution: dominant value 'species' (95%)")

    def test_on_a_numeric_column_over_the_table_row_count(self) -> None:
        s = _stats(
            "numeric",
            null_count=0,
            values=[{"value": 0, "count": 1920}, {"value": 7, "count": 3}],
            distribution="dominant_value",
        )

        out = notes_synthesis.synthesize(s, row_count=2000).text

        assert out.endswith("; distribution: dominant value 0 (96%)")

    def test_a_redacted_column_with_no_list_still_names_its_primitive(self) -> None:
        s = _stats("categorical", cardinality=40, redacted="hash")

        assert synthesize(s).startswith("redacted: hash; distinct: 40")

    def test_a_redacted_fk_candidate_names_its_primitive_and_withholds_its_list(self) -> None:
        s = _stats(
            "foreign_key_candidate",
            cardinality=2,
            redacted="mask",
            values=[{"count": 1950}, {"count": 50}],
            values_coverage=1.0,
            distribution="dominant_value",
        )

        assert synthesize(s).startswith(
            "FK candidate; redacted: mask; values (complete): withheld (97.5%), withheld (2.5%)",
        )


class TestATruncatedListOnEveryClassification:
    def test_a_numeric_frequency_list_shows_its_top_values(self) -> None:
        s = _stats(
            "numeric",
            range={"min": 0, "max": 59},
            null_count=200,
            null_rate=0.2,
            values=[{"value": v, "count": 14} for v in range(21, 27)],
        )

        assert notes_synthesis.synthesize(s, row_count=1000).text == (
            "range: 0 -> 59; values (top 5, covering 8.8%): 21 (1.8%), 22 (1.8%), 23 (1.8%), "
            "24 (1.8%), 25 (1.8%); nulls: 20%"
        )


class TestTheCensusAsShares:
    def test_each_member_is_a_share_of_the_non_null_scanned_rows(self) -> None:
        s = _stats(
            "numeric",
            sql_type="double precision",
            null_count=0,
            zero_count=100,
            negative_count=60,
            quantized_count=560,
        )

        assert notes_synthesis.synthesize(s, row_count=2000).text == (
            "zeros: 5%; negatives: 3%; whole numbers: 28%"
        )

    def test_an_integer_type_states_no_whole_numbers(self) -> None:
        s = _stats("numeric", sql_type="NUMBER(38,0)", null_count=0, quantized_count=2000)

        assert "whole numbers" not in notes_synthesis.synthesize(s, row_count=2000).text

    def test_a_temporal_census_counts_midnights(self) -> None:
        s = _stats("temporal", null_count=1000, null_rate=0.5, quantized_count=200)

        assert notes_synthesis.synthesize(s, row_count=2000).text == "at midnight: 20%; nulls: 50%"

    def test_a_part_takes_its_own_occurrences_as_the_population(self) -> None:
        part = {"classification": "text", "occurrences": 40, "null_count": 8, "empty_count": 8}

        assert notes_synthesis.synthesize(part).text == "text; empty strings: 25%"


@pytest.mark.parametrize(
    ("column", "args", "kwargs", "cell"),
    [
        pytest.param(
            _stats("text", values=[]),
            (),
            {},
            "text",
            id="absent_without_the_flag",
        ),
        pytest.param(
            _stats(
                "text",
                values=[{"value": "a1b2", "count": 1}],
                inferred={"candidate_key": True},
            ),
            (),
            {},
            "candidate key",
            id="appended_when_the_flag_is_set",
        ),
        pytest.param(
            _stats(
                "text",
                values=[{"value": "a1b2", "count": 1}],
                inferred={"candidate_key": True, "candidate_key_exception": "measured_duplicates"},
            ),
            (),
            {},
            "candidate key (measured duplicates)",
            id="names_the_exception",
        ),
        pytest.param(
            _stats("numeric", range={"min": 1, "max": 9}, inferred={"candidate_key": True}),
            (),
            {},
            "range: 1 -> 9; candidate key",
            id="rides_a_classification_other_than_text_too",
        ),
        pytest.param(
            _stats("numeric", range={"min": 1, "max": 900}, percentiles={"p50": 450}, mean=450.5),
            (),
            {"key": True},
            "range: 1 -> 900",
            id="a_declared_key_carries_no_median_or_mean",
        ),
        pytest.param(
            _stats(
                "numeric",
                range={"min": 1, "max": 900},
                percentiles={"p50": 450},
                mean=450.5,
                inferred={"candidate_key": True},
            ),
            (),
            {},
            "range: 1 -> 900; P50: 450; mean: 450.5; candidate key",
            id="a_unique_measure_keeps_its_median_and_mean",
        ),
        pytest.param(
            _stats("numeric", range={"min": 1, "max": 900}, percentiles={"p50": 450}, mean=450.5),
            ("public.herbarium.id (inferred)",),
            {},
            "FK: public.herbarium.id (inferred); range: 1 -> 900",
            id="a_foreign_key_carries_no_median_or_mean",
        ),
        pytest.param(
            _stats("numeric", range={"min": 1, "max": 900}, percentiles={"p50": 450}, mean=450.5),
            (),
            {},
            "range: 1 -> 900; P50: 450; mean: 450.5",
            id="a_measure_keeps_its_median_and_mean",
        ),
        pytest.param(
            _stats(
                "boolean",
                values=[{"value": True, "count": 270}, {"value": False, "count": 10}],
            ),
            (),
            {},
            "true: 270; false: 10",
            id="true_false_counts",
        ),
        pytest.param(
            _stats(
                "categorical",
                cardinality=3,
                values=[
                    {"value": "a", "count": 5},
                    {"value": "b", "count": 4},
                    {"value": "c", "count": 1},
                ],
                values_coverage=1.0,
            ),
            (),
            {},
            "values (complete): 'a' (50%), 'b' (40%), 'c' (10%)",
            id="full_enum_when_exhaustive",
        ),
        pytest.param(
            _stats("categorical", cardinality=0, values=[], values_coverage=1.0),
            (),
            {},
            "values (complete): none",
            id="an_empty_exhaustive_domain_shows_no_enumeration",
        ),
        pytest.param(
            _stats("foreign_key_candidate"),
            (),
            {"fk_target": "herbarium.public.herbarium.id"},
            "FK: herbarium.public.herbarium.id",
            id="uses_supplied_target",
        ),
        pytest.param(
            _stats("foreign_key_candidate"),
            (),
            {},
            "FK candidate",
            id="no_target_falls_back",
        ),
        pytest.param(
            _stats(
                "temporal",
                range={"min": "2024-01-01", "max": "2026-06-08", "span_days": 889},
                percentiles={"p01": "2024-01-01", "p99": "2026-06-08"},
            ),
            (),
            {},
            "range: '2024-01-01' -> '2026-06-08' (889 days)",
            id="a_missing_freshness_block_publishes_no_age_verdict",
        ),
        pytest.param(
            _stats(
                "temporal",
                range={"min": "2001-01-01", "max": "2030-06-01", "span_days": 10743},
                percentiles={"p01": "2020-01-11", "p99": "2022-09-17"},
            ),
            (),
            {},
            "range: '2001-01-01' -> '2030-06-01' (10743 days); P1-P99: '2020-01-11' -> '2022-09-17'",
            id="percentiles_inside_the_range_ride_beside_the_true_bounds",
        ),
        pytest.param(
            _stats(
                "temporal",
                range={"min": "2001-01-01", "max": "2030-06-01"},
                percentiles={"p01": "2001-01-01", "p99": "2022-09-17"},
            ),
            (),
            {},
            "range: '2001-01-01' -> '2030-06-01'; P1-P99: '2001-01-01' -> '2022-09-17'",
            id="one_differing_percentile_shows_the_whole_band",
        ),
        pytest.param(
            _stats("temporal", percentiles={"p01": "2020-01-11", "p99": "2022-09-17"}),
            (),
            {},
            "P1-P99: '2020-01-11' -> '2022-09-17'",
            id="percentiles_without_a_range_are_never_labelled_range",
        ),
        pytest.param(
            _stats("temporal"),
            (),
            {},
            "temporal",
            id="a_column_with_nothing_measured_names_its_classification",
        ),
        pytest.param(
            _stats("numeric", range={"min": 0, "max": 100}, percentiles={"p50": 42}),
            (),
            {},
            "range: 0 -> 100; P50: 42",
            id="range_and_median",
        ),
        pytest.param(
            _stats("numeric", range={"min": 0, "max": 100}, percentiles={"p50": 42}, mean=51.5),
            (),
            {},
            "range: 0 -> 100; P50: 42; mean: 51.5",
            id="mean_follows_the_median",
        ),
        pytest.param(
            _stats(
                "numeric",
                range={"min": 0, "max": 100},
                percentiles={"p50": 42},
                mean=51.5,
                redacted="mask",
            ),
            (),
            {},
            "redacted: mask; mean: 51.5",
            id="mean_survives_redaction",
        ),
        pytest.param(
            _stats(
                "numeric",
                range={"min": -10, "max": 100},
                percentiles={"p50": 42},
                mean=51.5,
                zero_count=6,
                negative_count=3,
            ),
            (),
            {},
            "range: -10 -> 100; P50: 42; mean: 51.5; zeros: 6; negatives: 3",
            id="zero_and_negative_counts_follow_mean",
        ),
        pytest.param(
            _stats(
                "text",
                values=[
                    {"value": "a", "count": 200},
                    {"value": "b", "count": 150},
                    {"value": "c", "count": 80},
                ],
                values_coverage=0.86,
            ),
            (),
            {},
            "values (top 3, covering 86%): 'a' (40%), 'b' (30%), 'c' (16%)",
            id="top_two_when_truncated",
        ),
        pytest.param(
            _stats(
                "text",
                values=[{"value": "a", "count": 200}, {"value": "b", "count": 150}],
                values_coverage=0.86,
                empty_count=40,
            ),
            (),
            {},
            "values (top 2, covering 86%): 'a' (49.1%), 'b' (36.9%); empty strings: 40",
            id="empty_count_follows_the_top_list",
        ),
        pytest.param(
            _stats("text", values=[], empty_count=12),
            (),
            {},
            "text; empty strings: 12",
            id="empty_count_reaches_a_prose_column_with_no_value_list",
        ),
        pytest.param(
            _stats("text", values=[], values_coverage=1.0),
            (),
            {},
            "text",
            id="prose_publishes_no_list_regardless_of_coverage",
        ),
        pytest.param(
            _stats("json"),
            (),
            {},
            "json",
            id="label_only",
        ),
        pytest.param(
            _stats(
                "binary",
                sql_type="bytea",
                length={"min": 16, "max": 16, "avg": 16.0, "p95": 16.0},
            ),
            (),
            {},
            "binary; length: 16 -> 16 bytes (avg 16.0)",
            id="the_length_reads_as_bytes",
        ),
        pytest.param(
            _stats(
                "foreign_key_candidate",
                sql_type="BINARY(16)",
                length={"min": 16, "max": 16, "avg": 16.0, "p95": 16.0},
            ),
            (),
            {},
            "FK candidate; length: 16 -> 16 bytes (avg 16.0)",
            id="a_binary_key_reads_its_length_as_bytes_too",
        ),
        pytest.param(
            _stats(
                "spatial",
                sql_type="geometry",
                geometry={
                    "kinds": [{"kind": "point", "count": 39}, {"kind": "polygon", "count": 6}],
                    "srids": [{"srid": 4326, "count": 45}],
                    "dimensions": [{"dimensions": "xy", "count": 45}],
                    "empty_count": 1,
                },
                extent={"min_x": 16.601, "min_y": 49.2, "max_x": 16.649, "max_y": 49.206},
            ),
            (),
            {},
            "spatial; point: 39; polygon: 6; srid: 4326; extent x: 16.601 -> 16.649; "
            "extent y: 49.2 -> 49.206",
            id="kinds_srids_and_extent",
        ),
        pytest.param(
            _stats(
                "vector",
                sql_type="vector(768)",
                dimension={"min": 768, "max": 768},
                norm={"min": 0.999999, "max": 1.000001},
                zero_count=0,
            ),
            (),
            {},
            "vector; dimension: 768; unit-normalized",
            id="unit_normalized_embeddings_name_the_cheaper_operator",
        ),
        pytest.param(
            _stats(
                "vector",
                sql_type="vector",
                dimension={"min": 384, "max": 1536},
                norm={"min": 0.4, "max": 12.0},
                zero_count=3,
            ),
            (),
            {},
            "vector; mixed dimension: 384 -> 1536; zero vectors: 3",
            id="mixed_dimensions_and_zero_vectors",
        ),
        pytest.param(
            _stats("unsupported", sql_type="bytea"),
            (),
            {},
            "bytea",
            id="shows_sql_type",
        ),
    ],
)
def test_a_column_reads_as_its_cell(
    column: dict[str, Any],
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    cell: str,
) -> None:
    assert synthesize(column, *args, **kwargs) == cell


@pytest.mark.parametrize(
    ("column", "args", "kwargs", "says", "withholds"),
    [
        pytest.param(
            _stats(
                "text",
                values=[{"value": "s-001", "count": 1}, {"value": "s-002", "count": 1}],
            ),
            (),
            {},
            [],
            ["values (top"],
            id="a_list_of_values_each_holding_one_row_is_left_out",
        ),
        pytest.param(
            _stats(
                "text",
                values=[{"value": "s-001", "count": 3}, {"value": "s-002", "count": 1}],
            ),
            (),
            {},
            ["values (top 2, covering"],
            [],
            id="a_list_with_a_repeated_value_stays",
        ),
        pytest.param(
            _stats(
                "text",
                values=[{"value": "s-001", "count": 1}, {"value": "s-002", "count": 1}],
                distribution="long_tail",
            ),
            (),
            {},
            [],
            ["long tail"],
            id="a_long_tail_of_single_row_values_goes_with_its_list",
        ),
        pytest.param(
            _stats(
                "text",
                values=[
                    {"value": "Field", "count": 1},
                    {"value": "field", "count": 1, "spelling_of": "Field"},
                ],
            ),
            (),
            {},
            ["'Field' ("],
            [],
            id="two_single_row_spellings_of_one_value_are_a_repeated_value",
        ),
        pytest.param(
            _stats("numeric", mean=450.5, redacted="hash"),
            (),
            {"key": True},
            [],
            ["mean"],
            id="a_redacted_key_carries_no_mean",
        ),
        pytest.param(
            _stats(
                "categorical",
                cardinality=40,
                values=[{"value": "a", "count": 100}, {"value": "b", "count": 100}],
                values_coverage=0.2,
            ),
            (),
            {},
            ["'a' (10%)"],
            [],
            id="shares_are_taken_against_the_column_not_the_listed_rows",
        ),
        pytest.param(
            _stats(
                "categorical",
                cardinality=2,
                values=[{"value": "a", "count": 1}, {"value": "b", "count": 1}],
                values_coverage=1.0,
            ),
            (),
            {"profile": {"statistics": {"top_n_values": 3}}},
            [],
            ["configured"],
            id="no_top_n_values_note_when_the_list_is_exhaustive",
        ),
        pytest.param(
            _stats("numeric", range={"min": 0, "max": 100}, percentiles={"p50": 42}, zero_count=0),
            (),
            {},
            [],
            ["zero"],
            id="a_zero_count_of_zero_is_silent",
        ),
        pytest.param(
            _stats(
                "text",
                values=[{"value": "a", "count": 200}, {"value": "b", "count": 150}],
                values_coverage=0.86,
            ),
            (),
            {"profile": {"statistics": {"top_n_values": 2}}},
            [],
            ["configured"],
            id="a_truncated_text_list_names_no_configured_limit",
        ),
    ],
)
def test_a_cell_states_and_withholds(
    column: dict[str, Any],
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    says: list[str],
    withholds: list[str],
) -> None:
    cell = synthesize(column, *args, **kwargs)

    assert all(fragment in cell for fragment in says)
    assert not [fragment for fragment in withholds if fragment in cell]


@pytest.mark.parametrize(
    ("column", "args", "kwargs", "cell"),
    [
        pytest.param(
            _stats("numeric", nullable=True, null_count=400, null_rate=0.2),
            (),
            {},
            "numeric; nulls: 20%",
            id="a_larger_share_is_stated",
        ),
        pytest.param(
            _stats("numeric", nullable=True, null_count=0),
            (),
            {},
            "numeric; nulls: none",
            id="a_nullable_column_with_no_nulls_says_none",
        ),
        pytest.param(
            _stats("numeric", nullable=True, null_count=9996, null_rate=0.9996),
            (),
            {},
            "numeric; nulls: 99.96%",
            id="a_share_near_every_row_never_reads_as_every_row",
        ),
        pytest.param(
            _stats("numeric", nullable=False, null_count=0),
            (),
            {},
            "numeric",
            id="a_not_null_column_states_nothing",
        ),
        pytest.param(
            _stats("numeric", nullable=False, null_count=3, null_rate=0.03),
            (),
            {},
            "numeric; nulls: 3%",
            id="a_not_null_column_that_measured_nulls_shows_them",
        ),
        pytest.param(
            _stats(
                "numeric",
                range={"min": 0, "max": 100},
                percentiles={"p50": 42},
                distribution="imbalanced",
            ),
            (),
            {},
            "range: 0 -> 100; P50: 42; distribution: imbalanced",
            id="numeric_carries_the_shape_word",
        ),
        pytest.param(
            _stats(
                "numeric",
                range={"min": 0, "max": 100},
                percentiles={"p50": 42},
                distribution="long_tail",
                redacted="mask",
            ),
            (),
            {},
            "redacted: mask; distribution: long tail",
            id="numeric_survives_redaction",
        ),
        pytest.param(
            _stats(
                "categorical",
                cardinality=2,
                values=[{"value": "a", "count": 1}, {"value": "b", "count": 1}],
                values_coverage=1.0,
                distribution="imbalanced",
            ),
            (),
            {},
            "values (complete): 'a' (50%), 'b' (50%); distribution: imbalanced",
            id="categorical_carries_the_shape_word",
        ),
        pytest.param(
            _stats(
                "categorical",
                cardinality=2,
                values=[{"value": "a", "count": 1}, {"value": "b", "count": 1}],
                values_coverage=1.0,
                distribution="uniform",
                redacted="mask",
            ),
            (),
            {},
            "redacted: mask; values (complete): withheld (50%), withheld (50%); distribution: uniform",
            id="categorical_survives_redaction",
        ),
        pytest.param(
            _stats(
                "text",
                values=[{"value": "a", "count": 200}, {"value": "b", "count": 150}],
                values_coverage=0.86,
                distribution="long_tail",
            ),
            (),
            {},
            "values (top 2, covering 86%): 'a' (49.1%), 'b' (36.9%); distribution: long tail",
            id="text_carries_the_shape_word",
        ),
        pytest.param(
            _stats(
                "text",
                values=[{"value": "a", "count": 200}, {"value": "b", "count": 150}],
                values_coverage=0.86,
                distribution="imbalanced",
                redacted="drop",
            ),
            (),
            {},
            "redacted: drop; values (top 2, covering 86%): withheld (49.1%), withheld (36.9%); "
            "distribution: imbalanced",
            id="text_survives_redaction",
        ),
        pytest.param(
            _stats("foreign_key_candidate", distribution="imbalanced"),
            (),
            {"fk_target": "public.a.id"},
            "FK: public.a.id; distribution: imbalanced",
            id="fk_candidate_carries_only_the_shape_word",
        ),
        pytest.param(
            _stats("foreign_key_candidate"),
            (),
            {"fk_target": "public.a.id"},
            "FK: public.a.id",
            id="fk_candidate_absent_when_not_measured",
        ),
        pytest.param(
            _stats("numeric", range={"min": 0, "max": 100}, percentiles={"p50": 42}),
            (),
            {"hints_only": True},
            "",
            id="drops_the_classification_dispatched_base",
        ),
        pytest.param(
            _stats("foreign_key_candidate"),
            ("specimen_loan.id (declared)",),
            {"hints_only": True},
            "FK: specimen_loan.id (declared)",
            id="keeps_the_fk_target",
        ),
        pytest.param(
            _stats("numeric", range={"min": 1, "max": 9}, inferred={"candidate_key": True}),
            (),
            {"hints_only": True},
            "candidate key",
            id="keeps_candidate_key_with_no_leading_comma",
        ),
        pytest.param(
            _stats(
                "text",
                values=[{"count": 1}],
                inferred={"looks_like": "email", "sensitivity": "contact"},
            ),
            (),
            {"hints_only": True},
            "looks like: email; detected: contact",
            id="keeps_looks_like_and_sensitivity_together",
        ),
        pytest.param(
            _stats("numeric", range={"min": 0, "max": 9}, percentiles={"p50": 4}, null_rate=0.1),
            (),
            {"hints_only": True},
            "",
            id="a_plain_column_with_no_hints_is_empty",
        ),
        pytest.param(
            _stats(
                "categorical",
                cardinality=3,
                values=[
                    {"value": "Active", "count": 90},
                    {"value": "Retired", "count": 50},
                    {"value": "ACTIVE", "count": 10, "spelling_of": "Active"},
                ],
                values_coverage=1.0,
            ),
            (),
            {},
            "values (complete): 'Active' (66.7%, 2 spellings), 'Retired' (33.3%)",
            id="an_exhaustive_list_folds_the_member_into_its_canonical",
        ),
        pytest.param(
            _stats(
                "categorical",
                cardinality=3,
                values=[
                    {"value": "Active", "count": 80},
                    {"value": "Retired", "count": 15},
                    {"value": "dormant", "count": 5, "spelling_of": "Dormant"},
                ],
                values_coverage=1.0,
            ),
            (),
            {},
            "values (complete): 'Active' (80%), 'Retired' (15%), 'dormant' (5%)",
            id="a_spelling_whose_canonical_is_not_listed_stands_as_its_own_value",
        ),
        pytest.param(
            _stats(
                "categorical",
                cardinality=2,
                redacted="mask",
                values=[{"count": 1950}, {"count": 50}],
                values_coverage=1.0,
                distribution="dominant_value",
            ),
            (),
            {},
            "redacted: mask; values (complete): withheld (97.5%), withheld (2.5%); "
            "distribution: dominant value withheld (97.5%)",
            id="a_redacted_column_names_no_literal",
        ),
    ],
)
def test_a_column_reads_as_its_cell_of_a_qualifier(
    column: dict[str, Any],
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    cell: str,
) -> None:
    assert synthesize(column, *args, **kwargs) == cell


@pytest.mark.parametrize(
    ("column", "args", "kwargs", "says", "withholds"),
    [
        pytest.param(
            {"classification": "numeric", "occurrences": 10, "null_count": 0, "null_rate": 0.0},
            (),
            {},
            [],
            ["nulls"],
            id="a_part_states_a_share_of_its_occurrences_and_never_none",
        ),
        pytest.param(
            _stats("numeric", range={"min": 0, "max": 100}, percentiles={"p50": 42}),
            (),
            {},
            [],
            ["imbalanced", "uniform"],
            id="numeric_absent_when_not_measured",
        ),
        pytest.param(
            _stats(
                "categorical",
                cardinality=2,
                values=[{"value": "a", "count": 1}, {"value": "b", "count": 1}],
                values_coverage=1.0,
            ),
            (),
            {},
            [],
            ["imbalanced"],
            id="categorical_absent_when_not_measured",
        ),
        pytest.param(
            _stats(
                "text",
                values=[{"value": "a", "count": 200}, {"value": "b", "count": 150}],
                values_coverage=0.86,
            ),
            (),
            {},
            [],
            ["long tail"],
            id="text_absent_when_not_measured",
        ),
        pytest.param(
            _stats("text", values=[{"value": "x", "count": 1}]),
            (),
            {},
            [],
            ["looks like"],
            id="absent_when_nothing_matched",
        ),
        pytest.param(
            _stats(
                "text",
                values=[{"value": None, "count": 1}],
                inferred={"looks_like": "email"},
                redacted="drop",
            ),
            (),
            {},
            ["looks like: email"],
            [],
            id="survives_redaction",
        ),
        pytest.param(
            _stats(
                "text",
                values=[{"value": "x", "count": 1}],
                inferred={"looks_like_candidate": "email", "looks_like_candidate_share": 0.53},
            ),
            (),
            {},
            [],
            ["looks like"],
            id="worded_near_never_looks_like",
        ),
        pytest.param(
            _stats(
                "categorical",
                cardinality=2,
                values=[{"value": "a", "count": 1}, {"value": "b", "count": 1}],
                values_coverage=1.0,
                values_coverage_method="measured",
            ),
            (),
            {},
            [],
            ["bounded"],
            id="measured_is_silent",
        ),
        pytest.param(
            _stats("categorical", cardinality=0, values=[], values_coverage=1.0),
            (),
            {},
            [],
            ["detected"],
            id="absent_when_nothing_detected",
        ),
        pytest.param(
            _stats("numeric", range={"min": 1, "max": 9}),
            (),
            {},
            [],
            ["epoch"],
            id="absent_when_not_detected",
        ),
        pytest.param(
            _stats("temporal", unmeasured=["distribution", "frequencies", "values"]),
            (),
            {},
            ["; unmeasured: distribution, frequencies, values"],
            [],
            id="names_the_fields_the_run_could_not_obtain",
        ),
        pytest.param(
            _stats("temporal", range={"min": "a", "max": "b"}),
            (),
            {},
            [],
            ["unmeasured"],
            id="absent_when_every_read_answered",
        ),
        pytest.param(
            _stats("temporal", range={"min": "2024-01-01", "max": "2024-06-08", "span_days": 159}),
            (),
            {},
            [],
            ["unrepresentable"],
            id="absent_when_every_bound_is_representable",
        ),
        pytest.param(
            _stats("numeric", range={"min": 0, "max": 1}, percentiles={"p50": 0}),
            (),
            {},
            [],
            ["cluster/partition key"],
            id="no_suffix_when_unmarked",
        ),
        pytest.param(
            _stats("categorical", cardinality=3, values=[{"count": 5}], null_rate=0.25),
            (),
            {"hints_only": True},
            [],
            ["null"],
            id="drops_null_rate",
        ),
        pytest.param(
            _stats("temporal", unrepresentable=["max"]),
            (),
            {"hints_only": True},
            [],
            ["unrepresentable"],
            id="drops_unrepresentable",
        ),
        pytest.param(
            {"classification": "numeric", "inferred": {"candidate_key": True}},
            (),
            {"scope": scope_of({"scope": {"rows_scanned": 90, "sample": 0.1}})},
            ["candidate key over the rows scanned"],
            [],
            id="a_candidate_key_carries_the_clause",
        ),
    ],
)
def test_a_cell_states_and_withholds_of_a_qualifier(
    column: dict[str, Any],
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    says: list[str],
    withholds: list[str],
) -> None:
    cell = synthesize(column, *args, **kwargs)

    assert all(fragment in cell for fragment in says)
    assert not [fragment for fragment in withholds if fragment in cell]


_READ_IN_PART = scope_of({"scope": {"rows_scanned": 900, "filter": "id <= 900"}})
_EMPTY_ARRAYS = {"classification": "composite", "parts_found": 0, "parts": {}, "empty_count": 900}


@pytest.mark.parametrize(
    ("column", "in_part", "whole"),
    [
        pytest.param(
            _stats("boolean", values=[{"value": False, "count": 900}], values_coverage=1.0),
            "true: 0 over the rows scanned; false: 900",
            "true: 0; false: 900",
            id="a_true_side_the_rows_read_lack",
        ),
        pytest.param(
            _stats("boolean", values=[{"value": True, "count": 900}], values_coverage=1.0),
            "true: 900; false: 0 over the rows scanned",
            "true: 900; false: 0",
            id="a_false_side_the_rows_read_lack",
        ),
        pytest.param(
            _stats(
                "boolean",
                values=[{"value": True, "count": 897}, {"value": False, "count": 3}],
                values_coverage=1.0,
            ),
            "true: 897; false: 3",
            "true: 897; false: 3",
            id="both_sides_read_are_counts",
        ),
        pytest.param(
            _stats(
                "boolean",
                nullable=True,
                null_count=900,
                null_rate=1.0,
                values=[],
                values_coverage=1.0,
            ),
            "true: 0 over the rows scanned; false: 0 over the rows scanned; "
            "nulls: 100% over the rows scanned",
            "true: 0; false: 0; nulls: 100%",
            id="a_scan_holding_no_value_lacks_both_sides",
        ),
        pytest.param(
            _stats("boolean", values=[{"value": False, "count": 900}], values_coverage=0.9),
            "false: 900",
            "false: 900",
            id="a_truncated_list_prints_only_the_side_it_carries",
        ),
        pytest.param(
            _stats("boolean", values=[{"value": False, "count": 900}]),
            "false: 900",
            "false: 900",
            id="a_list_with_no_coverage_prints_only_the_side_it_carries",
        ),
        pytest.param(
            _stats("boolean", values=[], values_coverage=0.5),
            "boolean",
            "boolean",
            id="a_truncated_list_carrying_no_side_reads_boolean",
        ),
        pytest.param(
            _stats("boolean", redacted="mask", values=[{"count": 900}], values_coverage=1.0),
            "redacted: mask; values: withheld (900) over the rows scanned",
            "redacted: mask; values: withheld (900)",
            id="a_redacted_complete_list_of_one_group",
        ),
        pytest.param(
            _stats(
                "boolean",
                redacted="mask",
                values=[{"count": 897}, {"count": 3}],
                values_coverage=1.0,
            ),
            "redacted: mask; values: withheld (897), withheld (3)",
            "redacted: mask; values: withheld (897), withheld (3)",
            id="a_redacted_list_of_two_groups_is_counts",
        ),
        pytest.param(
            _stats("numeric", nullable=True, null_count=900, null_rate=1.0),
            "numeric; nulls: 100% over the rows scanned",
            "numeric; nulls: 100%",
            id="a_nullable_column_all_null",
        ),
        pytest.param(
            _stats("numeric", nullable=True, null_count=810, null_rate=0.9),
            "numeric; nulls: 90%",
            "numeric; nulls: 90%",
            id="a_share_below_every_row_is_a_measurement",
        ),
        pytest.param(
            _stats("numeric", nullable=False, null_count=900, null_rate=1.0),
            "numeric; nulls: 100%",
            "numeric; nulls: 100%",
            id="a_not_null_column_measuring_every_row_null_is_shown_as_measured",
        ),
        pytest.param(
            {
                "classification": "categorical",
                "occurrences": 50,
                "null_count": 50,
                "null_rate": 1.0,
            },
            "nulls: 100%",
            "nulls: 100%",
            id="a_parts_own_null_share_is_never_qualified",
        ),
        pytest.param(
            _stats("temporal", null_count=0, quantized_count=900),
            "at midnight: 100% over the rows scanned",
            "at midnight: 100%",
            id="a_census_member_on_every_row_read",
        ),
        pytest.param(
            _stats("temporal", null_count=0, quantized_count=90),
            "at midnight: 10%",
            "at midnight: 10%",
            id="a_census_member_on_some_rows_is_a_measurement",
        ),
        pytest.param(
            _stats("numeric", sql_type="double precision", null_count=0, zero_count=900),
            "zeros: 100% over the rows scanned",
            "zeros: 100%",
            id="a_numeric_census_member_on_every_row_read",
        ),
        pytest.param(
            _EMPTY_ARRAYS,
            "composite; parts: 0 over the rows scanned; empty arrays: 100% over the rows scanned",
            "composite; parts: 0; empty arrays: 100%",
            id="a_composite_with_no_part_and_every_array_empty",
        ),
        pytest.param(
            _stats(
                "categorical",
                cardinality=1,
                values=[{"value": "a", "count": 900}],
                values_coverage=1.0,
                distribution="dominant_value",
            ),
            "values (complete over the rows scanned): 'a' (100%); "
            "distribution: dominant value 'a' (100%) over the rows scanned",
            "values (complete): 'a' (100%); distribution: dominant value 'a' (100%)",
            id="a_dominant_value_holding_every_row_read",
        ),
        pytest.param(
            _stats(
                "categorical",
                cardinality=2,
                values=[{"value": "a", "count": 864}, {"value": "b", "count": 36}],
                values_coverage=1.0,
                distribution="dominant_value",
            ),
            "values (complete over the rows scanned): 'a' (96%), 'b' (4%); "
            "distribution: dominant value 'a' (96%)",
            "values (complete): 'a' (96%), 'b' (4%); distribution: dominant value 'a' (96%)",
            id="a_dominant_value_short_of_every_row_is_a_measurement",
        ),
        pytest.param(
            _stats("categorical", cardinality=0, unmeasured=["values", "values_coverage"]),
            "distinct: 0 over the rows scanned; unmeasured: values, values_coverage",
            "distinct: 0; unmeasured: values, values_coverage",
            id="no_distinct_value_in_the_rows_read",
        ),
        pytest.param(
            _stats("json", parts_found=0, parts={}),
            "json; parts: 0 over the rows scanned",
            "json; parts: 0",
            id="a_document_holding_no_key",
        ),
        pytest.param(
            _stats("json", parts_found=5, parts={".a": {}, ".b": {}, ".c": {}}),
            "json; parts: 3 of 5 profiled",
            "json; parts: 3 of 5 profiled",
            id="a_part_count_short_of_those_found_is_a_measurement",
        ),
        pytest.param(
            _stats(
                "json",
                types={"OBJECT": 850, "ARRAY": 50},
                parts_found=2,
                parts={".a": {}, ".b": {}},
            ),
            "json; OBJECT: 850 over the rows scanned; ARRAY: 50 over the rows scanned; parts: 2",
            "json; OBJECT: 850; ARRAY: 50; parts: 2",
            id="every_json_type_listed_is_a_member_of_a_closed_list",
        ),
        pytest.param(
            _stats(
                "vector",
                sql_type="vector(768)",
                dimension={"min": 768, "max": 768},
                norm={"min": 0.999999, "max": 1.000001},
                zero_count=0,
            ),
            "vector; dimension: 768 over the rows scanned; unit-normalized over the rows scanned",
            "vector; dimension: 768; unit-normalized",
            id="a_property_of_every_vector_read",
        ),
        pytest.param(
            _stats(
                "vector",
                sql_type="vector",
                dimension={"min": 384, "max": 1536},
                norm={"min": 0.4, "max": 12.0},
                zero_count=3,
            ),
            "vector; mixed dimension: 384 -> 1536; zero vectors: 3",
            "vector; mixed dimension: 384 -> 1536; zero vectors: 3",
            id="a_span_and_a_count_are_measurements",
        ),
        pytest.param(
            _stats(
                "spatial",
                sql_type="geometry",
                geometry={
                    "kinds": [{"kind": "point", "count": 39}, {"kind": "polygon", "count": 6}],
                    "srids": [{"srid": 4326, "count": 45}],
                    "dimensions": [{"dimensions": "xy", "count": 45}],
                    "empty_count": 1,
                },
                extent={"min_x": 16.601, "min_y": 49.2, "max_x": 16.649, "max_y": 49.206},
            ),
            "spatial; point: 39 over the rows scanned; polygon: 6 over the rows scanned; "
            "srid: 4326 over the rows scanned; extent x: 16.601 -> 16.649; extent y: 49.2 -> 49.206",
            "spatial; point: 39; polygon: 6; srid: 4326; extent x: 16.601 -> 16.649; "
            "extent y: 49.2 -> 49.206",
            id="every_geometry_kind_and_srid_is_a_member_of_a_closed_list",
        ),
    ],
)
def test_a_column_read_in_part_qualifies_what_one_unread_row_could_falsify(
    column: dict[str, Any],
    in_part: str,
    whole: str,
) -> None:
    scoped = notes_synthesis.synthesize(column, scope=_READ_IN_PART, row_count=900)

    assert scoped.text == in_part
    assert synthesize(column, row_count=900) == whole
    qualified = any(fact.endswith(" over the rows scanned") for fact in in_part.split("; "))

    assert ("over_the_rows_scanned" in scoped.terms) == qualified
