"""A redacted print differs only in cell values, so most tests assert against a plain baseline."""

from __future__ import annotations

import random
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar

import pytest
import yaml

from dbprint.adapters import (
    ColumnStats,
    Frequencies,
    Length,
    MockAdapter,
    MockTable,
    Range,
    ValueCount,
)
from dbprint.config import (
    ConfigError,
    LooksLikeProfile,
    ProfileConfig,
    SketchesProfile,
    StatisticsProfile,
    load_project,
)
from dbprint.config.project import (
    ConnectionConfig,
    RedactRule,
    bind_redaction_salt,
)
from dbprint.engine import Engine
from dbprint.spec.redaction import MASK_PLACEHOLDER, Primitive, redact_value
from tests._curator import conn_config, curator_fixture
from tests._engine_run import artifact, conformance_errors
from tests._prints import columns, mock_table
from tests._secrets import ALNUM, FORMATS, pick
from tests.conftest import normalize_instants
from tests.engine._prose import prose_fixture


def _run(tmp_path: Path, *rules: RedactRule, salt: str | None = None) -> dict[str, Any]:
    return yaml.safe_load(_generate(tmp_path, *rules, salt=salt))


def _generate(tmp_path: Path, *rules: RedactRule, salt: str | None = None) -> str:
    """Profile the curator fixture under `rules` and return the artifact as written."""

    conn = replace(
        conn_config(tmp_path),
        redaction_salt=salt,
        profile=replace(conn_config(tmp_path).profile, redact=rules),
    )
    Engine(MockAdapter(curator_fixture()), conn, tmp_path).generate()

    return (tmp_path / "primary" / "public" / "curator" / "statistics.yaml").read_text()


def _herbarium_id(payload: dict[str, Any]) -> dict[str, Any]:
    return payload["columns"]["herbarium_id"]


def _contacts_fixture() -> dict[str, MockTable]:
    """Twelve addresses under a name `sensitivity` does not recognise, so `contact` can only
    come from the shape; twelve values is few enough for SPEC 2.2.4 to publish every one.
    """

    addresses = sorted(f"user{i}@example.com" for i in range(12))

    return {
        "seedbank.collector": mock_table(
            "seedbank.collector",
            columns(("institution", "text")),
            {
                "institution": ColumnStats(
                    sql_type="text",
                    nullable=False,
                    null_count=0,
                    null_rate=0.0,
                    cardinality=12,
                    cardinality_ratio=0.125,
                    cardinality_method="exact",
                    values=tuple(ValueCount(value=a, count=8) for a in addresses),
                    values_coverage=1.0,
                    distribution="uniform",
                ),
            },
            ddl="CREATE TABLE seedbank.collector (institution text);\n",
            samples={"institution": addresses},
            row_count=96,
        ),
    }


def _mostly_contacts_fixture() -> dict[str, MockTable]:
    """Nine addresses and a placeholder: a `looks_like` near miss, so `contact` comes from the
    share of the sample its shapes hold (SPEC 4.4.4).
    """

    values = sorted([*(f"user{i}@example.com" for i in range(9)), "n/a"])

    return {
        "seedbank.collector": mock_table(
            "seedbank.collector",
            columns(("institution", "text")),
            {
                "institution": ColumnStats(
                    sql_type="text",
                    nullable=False,
                    null_count=0,
                    null_rate=0.0,
                    cardinality=10,
                    cardinality_ratio=0.125,
                    cardinality_method="exact",
                    values=tuple(ValueCount(value=v, count=8) for v in values),
                    values_coverage=1.0,
                    distribution="uniform",
                ),
            },
            ddl="CREATE TABLE seedbank.collector (institution text);\n",
            samples={"institution": values},
            row_count=80,
        ),
    }


def _run_contacts(tmp_path: Path, *rules: RedactRule) -> dict[str, Any]:
    conn = replace(
        conn_config(tmp_path),
        profile=replace(conn_config(tmp_path).profile, redact=rules),
    )
    Engine(MockAdapter(_contacts_fixture()), conn, tmp_path).generate()

    return artifact(tmp_path / "primary", "seedbank.collector")


class TestAMostlyAddressColumn:
    def test_a_contact_rule_masks_it(self, tmp_path: Path) -> None:
        conn = replace(
            conn_config(tmp_path),
            profile=replace(
                conn_config(tmp_path).profile,
                redact=(RedactRule(sensitivity=("contact",), with_="mask"),),
            ),
        )
        Engine(MockAdapter(_mostly_contacts_fixture()), conn, tmp_path).generate()
        written = tmp_path / "primary" / "seedbank" / "collector" / "statistics.yaml"
        col = yaml.safe_load(written.read_text(encoding="utf-8"))["columns"]["institution"]

        assert col["inferred"]["sensitivity"] == "contact"
        assert "looks_like" not in col["inferred"]
        assert col["redacted"] == "mask"
        assert "@" not in written.read_text(encoding="utf-8")
        assert conformance_errors(tmp_path / "primary") == []


class TestNoRulesChangeNothing:
    def test_no_redact_block_leaves_no_redacted_marker_and_a_rule_changes_the_print(
        self,
        tmp_path: Path,
    ) -> None:
        plain = _generate(tmp_path / "a")
        masked = _generate(tmp_path / "b", RedactRule(columns=("*.herbarium_id",), with_="mask"))

        assert "redacted" not in _herbarium_id(yaml.safe_load(plain))
        assert normalize_instants(plain) != normalize_instants(masked)


class TestMask:
    def test_literals_are_replaced_and_every_measurement_survives(self, tmp_path: Path) -> None:
        """Counts, ratios, coverage and distribution describe data without disclosing it."""

        plain = _herbarium_id(_run(tmp_path / "a"))
        masked = _herbarium_id(
            _run(tmp_path / "b", RedactRule(columns=("*.herbarium_id",), with_="mask")),
        )

        assert masked["redacted"] == "mask"
        assert {e["value"] for e in masked["values"]} == {MASK_PLACEHOLDER}

        for field in (
            "null_count",
            "null_rate",
            "cardinality",
            "cardinality_ratio",
            "values_coverage",
            "distribution",
            "classification",
        ):
            assert masked[field] == plain[field], field

        assert [e["count"] for e in masked["values"]] == [e["count"] for e in plain["values"]]


class TestDrop:
    def test_entries_keep_counts_and_carry_no_literal(self, tmp_path: Path) -> None:
        col = _herbarium_id(_run(tmp_path, RedactRule(columns=("*.herbarium_id",), with_="drop")))

        assert all("value" not in e for e in col["values"])
        assert [e["count"] for e in col["values"]] == [9, 8]


class TestHash:
    def test_digests_stay_distinct_and_follow_the_salt(self, tmp_path: Path) -> None:
        rule = RedactRule(columns=("*.herbarium_id",), with_="hash")
        first = _herbarium_id(_run(tmp_path / "a", rule, salt="pepper"))["values"]
        again = _herbarium_id(_run(tmp_path / "b", rule, salt="pepper"))["values"]
        other = _herbarium_id(_run(tmp_path / "c", rule, salt="s2"))["values"]
        digests = [e["value"] for e in first]

        assert len(set(digests)) == len(digests)
        assert MASK_PLACEHOLDER not in digests
        assert again == first
        assert other != first


class TestSaltIsAPrecondition:
    @pytest.mark.parametrize("salt", [None, "", "   "])
    def test_hash_without_a_salt_carrying_material_is_refused(
        self,
        tmp_path: Path,
        salt: str | None,
    ) -> None:
        """An unsalted digest of an email is reversible, so it is refused not defaulted; a variable
        exported empty resolves to a string, and hashes exactly as no salt does.
        """

        conn = replace(
            conn_config(tmp_path),
            profile=replace(
                conn_config(tmp_path).profile,
                redact=(RedactRule(columns=("*.herbarium_id",), with_="hash"),),
            ),
        )

        with pytest.raises(ConfigError, match="redaction_salt"):
            bind_redaction_salt(conn, salt)

    def test_mask_needs_no_salt_and_a_salt_is_stored_as_configured(self, tmp_path: Path) -> None:
        """Trimming a salt would change every digest of a secret whose whitespace is its own; a
        blank one reaches the config as no salt, one representation of "nothing".
        """

        base = conn_config(tmp_path)
        masking = replace(
            base,
            profile=replace(
                base.profile,
                redact=(RedactRule(columns=("*.herbarium_id",), with_="mask"),),
            ),
        )
        hashing = replace(
            base,
            profile=replace(
                base.profile,
                redact=(RedactRule(columns=("*.herbarium_id",), with_="hash"),),
            ),
        )

        assert bind_redaction_salt(masking, None).redaction_salt is None
        assert bind_redaction_salt(masking, "   ").redaction_salt is None
        assert bind_redaction_salt(hashing, " pepper ").redaction_salt == " pepper "


class TestTheDigestRefusesASaltWithNoMaterial:
    """The config gate makes this unreachable from the CLI, and the artifact cannot show it."""

    @pytest.mark.parametrize("salt", [None, "", "   "])
    def test_hashing_without_material_raises_and_masking_is_unaffected(
        self,
        salt: str | None,
    ) -> None:
        with pytest.raises(ValueError, match="redaction_salt"):
            redact_value("alpha", "hash", salt)

        assert redact_value("alpha", "mask", salt) == MASK_PLACEHOLDER


class TestTargeting:
    def test_a_rule_that_matches_no_column_leaves_it_untouched(self, tmp_path: Path) -> None:
        other_category = _run(
            tmp_path / "a",
            RedactRule(sensitivity=("personal_name",), with_="mask"),
        )
        other_name = _run(tmp_path / "b", RedactRule(columns=("*.no_such_column",), with_="mask"))

        assert "redacted" not in _herbarium_id(other_category)
        assert "redacted" not in _herbarium_id(other_name)

    def test_a_rule_targets_by_looks_like(self, tmp_path: Path) -> None:
        payload = _run_contacts(tmp_path, RedactRule(looks_like=("email",), with_="mask"))
        col = payload["columns"]["institution"]

        assert col["redacted"] == "mask"
        assert {e["value"] for e in col["values"]} == {MASK_PLACEHOLDER}

    def test_the_last_matching_rule_decides(self, tmp_path: Path) -> None:
        payload = _run(
            tmp_path,
            RedactRule(columns=("*.herbarium_id",), with_="mask"),
            RedactRule(columns=("*.herbarium_id",), with_="drop"),
        )

        assert _herbarium_id(payload)["redacted"] == "drop"


class TestASmallColumnIsCoveredByASensitivityRule:
    """A `sensitivity` rule covers only what detection found; for a column named outside the
    contact tokens, detection runs on the value shapes alone.
    """

    def test_the_shape_and_the_category_are_both_reported_and_detection_alone_withholds_nothing(
        self,
        tmp_path: Path,
    ) -> None:
        col = _run_contacts(tmp_path)["columns"]["institution"]

        assert col["inferred"]["looks_like"] == "email"
        assert col["inferred"]["sensitivity"] == "contact"
        assert "redacted" not in col
        assert all("@" in e["value"] for e in col["values"])

    def test_a_sensitivity_rule_masks_it_and_no_address_reaches_disk(self, tmp_path: Path) -> None:
        payload = _run_contacts(tmp_path, RedactRule(sensitivity=("contact",), with_="mask"))
        col = payload["columns"]["institution"]
        written = (tmp_path / "primary" / "seedbank" / "collector" / "statistics.yaml").read_text()

        assert col["redacted"] == "mask"
        assert {e["value"] for e in col["values"]} == {MASK_PLACEHOLDER}
        assert "@" not in written


def _credential_probe() -> tuple[dict[str, MockTable], list[str]]:
    """A framework-default secret column holding no recognised format, beside a neutral name
    holding bcrypt hashes; every value is distinct and published, so a leak reaches the file.
    """

    tokens = sorted(pick(ALNUM, 24) for _ in range(12))
    hashes = sorted(FORMATS["bcrypt"]() for _ in range(12))

    def stats(values: list[str]) -> ColumnStats:
        return ColumnStats(
            sql_type="text",
            nullable=False,
            null_count=0,
            null_rate=0.0,
            cardinality=12,
            cardinality_ratio=1.0,
            cardinality_method="exact",
            values=tuple(ValueCount(value=v, count=1) for v in values),
            values_coverage=1.0,
            distribution="uniform",
        )

    fixture = {
        "fixture.credential_probe": mock_table(
            "fixture.credential_probe",
            columns(("remember_token", "text"), ("payload", "text")),
            {"remember_token": stats(tokens), "payload": stats(hashes)},
            ddl="CREATE TABLE fixture.credential_probe (remember_token text, payload text);\n",
            samples={"remember_token": tokens, "payload": hashes},
            row_count=12,
        ),
    }

    return fixture, tokens + hashes


class TestACredentialRuleReachesEveryCredentialRoute:
    def test_a_named_and_a_formatted_column_are_masked(self, tmp_path: Path) -> None:
        fixture, planted = _credential_probe()
        conn = replace(
            conn_config(tmp_path),
            profile=replace(
                conn_config(tmp_path).profile,
                redact=(RedactRule(sensitivity=("credential",), with_="mask"),),
            ),
        )

        Engine(MockAdapter(fixture), conn, tmp_path).generate()

        written = tmp_path / "primary" / "fixture" / "credential_probe" / "statistics.yaml"
        payload = yaml.safe_load(written.read_text(encoding="utf-8"))["columns"]
        assert payload["remember_token"]["redacted"] == "mask"
        assert payload["payload"]["redacted"] == "mask"
        assert [v for v in planted if v in written.read_text(encoding="utf-8")] == []
        assert conformance_errors(tmp_path / "primary") == []


def _published_key_fixture(key: str) -> dict[str, MockTable]:
    ordinary = [f"acct-{i:03d}" for i in range(40)]

    def stats(values: tuple[ValueCount, ...], coverage: float) -> ColumnStats:
        return ColumnStats(
            sql_type="text",
            nullable=False,
            null_count=0,
            null_rate=0.0,
            cardinality=300,
            cardinality_ratio=0.333333,
            cardinality_method="exact",
            values=values,
            values_coverage=coverage,
            distribution="long_tail",
            empty_count=0,
            length=Length(min=8, max=60, avg=9.0, p95=12.0),
        )

    listed = (ValueCount(value=key, count=300), *(ValueCount(value=v, count=1) for v in ordinary))
    names = ("ref", "full_name", "plain")
    kinds = {
        "ref": stats(listed, 0.377778),
        "full_name": stats(listed, 0.377778),
        "plain": stats(tuple(ValueCount(value=v, count=1) for v in ordinary), 0.044444),
    }

    return {
        "fixture.credential_probe": mock_table(
            "fixture.credential_probe",
            columns(*((name, "text") for name in names)),
            kinds,
            ddl="CREATE TABLE fixture.credential_probe (ref text, full_name text, plain text);\n",
            samples={
                "ref": ordinary,
                "full_name": ordinary,
                "plain": ordinary,
            },
            row_count=900,
        ),
    }


class TestAPublishedKeyIsACredentialWhateverTheSampleDrew:
    @staticmethod
    def _generate(
        tmp_path: Path,
        key: str,
        *,
        looks_like: bool = True,
    ) -> tuple[dict[str, Any], str]:
        conn = conn_config(tmp_path)
        conn = replace(
            conn,
            profile=replace(
                conn.profile,
                redact=(RedactRule(sensitivity=("credential",), with_="drop"),),
                looks_like=LooksLikeProfile(enabled=looks_like),
            ),
        )
        Engine(MockAdapter(_published_key_fixture(key)), conn, tmp_path).generate()
        written = tmp_path / "primary" / "fixture" / "credential_probe" / "statistics.yaml"

        return yaml.safe_load(written.read_text())["columns"], written.read_text()

    def test_a_key_in_the_value_list_flags_and_withholds_the_column(self, tmp_path: Path) -> None:
        key = FORMATS["sk_live"]()
        payload, _ = self._generate(tmp_path, key)

        assert payload["ref"]["inferred"]["sensitivity"] == "credential"
        assert payload["ref"]["redacted"] == "drop"
        assert key not in yaml.safe_dump(payload["ref"])
        assert conformance_errors(tmp_path / "primary") == []

    def test_switching_looks_like_off_leaves_the_route_on(self, tmp_path: Path) -> None:
        key = FORMATS["ghp"]()
        payload, _ = self._generate(tmp_path, key, looks_like=False)

        assert payload["ref"]["inferred"]["sensitivity"] == "credential"
        assert payload["ref"]["redacted"] == "drop"
        assert key not in yaml.safe_dump(payload["ref"])

    def test_an_earlier_category_keeps_its_column(self, tmp_path: Path) -> None:
        payload, _ = self._generate(tmp_path, FORMATS["akia"]())

        assert payload["full_name"]["inferred"]["sensitivity"] == "personal_name"

    def test_ordinary_values_stay_unflagged(self, tmp_path: Path) -> None:
        payload, _ = self._generate(tmp_path, FORMATS["glpat"]())

        assert "inferred" not in payload["plain"]
        assert "redacted" not in payload["plain"]

    def test_a_suppressed_prose_list_is_never_read(self, tmp_path: Path) -> None:
        fixture = prose_fixture()
        table = fixture["public.curator_note"]
        key = FORMATS["whsec"]()
        notes = table.stats["field_notes"]
        values = (ValueCount(value=key, count=9), *(notes.values or ()))
        stats = {**table.stats, "field_notes": replace(notes, values=values)}
        fixture["public.curator_note"] = replace(table, stats=stats)
        Engine(MockAdapter(fixture), conn_config(tmp_path), tmp_path).generate()
        written = tmp_path / "primary" / "public" / "curator_note" / "statistics.yaml"
        field_notes = yaml.safe_load(written.read_text())["columns"]["field_notes"]

        assert field_notes["inferred"]["looks_like"] == "prose"
        assert "sensitivity" not in field_notes["inferred"]
        assert key not in written.read_text()

    def test_with_no_rule_the_column_is_flagged_and_publishes_as_before(
        self,
        tmp_path: Path,
    ) -> None:
        key = FORMATS["sk_test"]()
        Engine(
            MockAdapter(_published_key_fixture(key)),
            conn_config(tmp_path),
            tmp_path,
        ).generate()
        written = tmp_path / "primary" / "fixture" / "credential_probe" / "statistics.yaml"
        ref = yaml.safe_load(written.read_text())["columns"]["ref"]

        assert ref["inferred"]["sensitivity"] == "credential"
        assert "redacted" not in ref
        assert ref["values"][0]["value"] == key
        assert conformance_errors(tmp_path / "primary") == []


class TestADefaultsRuleReachesTheArtifact:
    """The cascade is only real if the print a project-wide rule governs comes out redacted."""

    def _generate(self, tmp_path: Path, config: str) -> dict[str, Any]:
        (tmp_path / ".dbprint.yaml").write_text(config)
        conn = load_project(tmp_path).connections["primary"]
        Engine(MockAdapter(_contacts_fixture()), conn, tmp_path).generate()

        return artifact(tmp_path / "prints" / "primary", "seedbank.collector")

    def test_a_defaults_rule_redacts_the_print_and_no_address_reaches_disk(
        self,
        tmp_path: Path,
    ) -> None:
        payload = self._generate(
            tmp_path,
            """\
    defaults:
      profile:
        redact:
        - sensitivity:
          - contact
          with: drop
    connections:
      primary:
        adapter: postgres
    """,
        )
        col = payload["columns"]["institution"]
        written = (
            tmp_path / "prints" / "primary" / "seedbank" / "collector" / "statistics.yaml"
        ).read_text()

        assert col["redacted"] == "drop"
        assert all("value" not in e for e in col["values"])
        assert "@" not in written

    def test_a_connection_rule_changes_the_primitive_a_defaults_rule_set(
        self,
        tmp_path: Path,
    ) -> None:
        payload = self._generate(
            tmp_path,
            """\
defaults:
  profile:
    redact:
    - sensitivity:
      - contact
      with: mask
connections:
  primary:
    adapter: postgres
    profile:
      redact:
      - sensitivity:
        - contact
        with: drop
""",
        )

        assert payload["columns"]["institution"]["redacted"] == "drop"


class TestConformance:
    def test_a_rule_reaching_a_valueless_column_emits_no_marker(self, tmp_path: Path) -> None:
        """A `json` or `unsupported` column has no cell values, so there is nothing to redact."""

        conn = replace(
            conn_config(tmp_path),
            profile=replace(
                conn_config(tmp_path).profile,
                redact=(RedactRule(columns=("*",), with_="mask"),),
            ),
        )
        Engine(MockAdapter(_valueless_fixture()), conn, tmp_path).generate()
        columns = _shapes_payload(tmp_path)["columns"]

        assert columns["payload"]["classification"] == "json"
        assert columns["field_photo"]["classification"] == "unsupported"
        assert "redacted" not in columns["payload"]
        assert "redacted" not in columns["field_photo"]
        # The control: a column the matrix permits it on, under the same rule.
        assert columns["phone"]["redacted"] == "mask"

    def test_a_rule_reaching_a_prose_text_column_marks_it_and_lists_nothing(
        self,
        tmp_path: Path,
    ) -> None:
        """`field_notes` publishes no literal at all, and the marker still reports its cover; the
        prose exemption stops at `categorical`, which always carries a value list.
        """

        conn = replace(
            conn_config(tmp_path),
            profile=replace(
                conn_config(tmp_path).profile,
                redact=(RedactRule(columns=("*",), with_="mask"),),
            ),
        )
        Engine(MockAdapter(prose_fixture()), conn, tmp_path).generate()
        columns = artifact(tmp_path / "primary", "public.curator_note")["columns"]

        assert columns["field_notes"]["classification"] == "text"
        assert columns["field_notes"]["inferred"]["looks_like"] == "prose"
        assert columns["field_notes"]["redacted"] == "mask"
        assert "values" not in columns["field_notes"]
        assert "range" not in columns["field_notes"]
        assert "percentiles" not in columns["field_notes"]
        # The control: a non-prose column under the same rule keeps its value list.
        assert columns["institution"]["redacted"] == "mask"
        assert columns["institution"]["values"]
        assert columns["status"]["classification"] == "categorical"
        assert columns["status"]["inferred"]["looks_like"] == "prose"
        assert columns["status"]["redacted"] == "mask"
        assert columns["status"]["values"]

    def test_a_looks_like_targeted_rule_reaches_the_same_verdict(self, tmp_path: Path) -> None:
        """`looks_like: [prose]` matches `field_notes` and `status`; only the text one strips."""

        conn = replace(
            conn_config(tmp_path),
            profile=replace(
                conn_config(tmp_path).profile,
                redact=(RedactRule(looks_like=("prose",), with_="mask"),),
            ),
        )
        Engine(MockAdapter(prose_fixture()), conn, tmp_path).generate()
        columns = artifact(tmp_path / "primary", "public.curator_note")["columns"]

        assert columns["field_notes"]["redacted"] == "mask"
        assert "values" not in columns["field_notes"]
        assert columns["status"]["redacted"] == "mask"
        assert columns["status"]["values"]

    def test_a_sensitivity_targeted_rule_reaches_the_same_verdict_too(
        self,
        tmp_path: Path,
    ) -> None:
        """The exemption follows the column: `phone` loses its list, `institution` keeps one."""

        conn = replace(
            conn_config(tmp_path),
            profile=replace(
                conn_config(tmp_path).profile,
                redact=(RedactRule(sensitivity=("contact",), with_="mask"),),
            ),
        )
        Engine(MockAdapter(prose_fixture()), conn, tmp_path).generate()
        columns = artifact(tmp_path / "primary", "public.curator_note")["columns"]

        assert columns["phone"]["classification"] == "text"
        assert columns["phone"]["inferred"]["looks_like"] == "prose"
        assert columns["phone"]["inferred"]["sensitivity"] == "contact"
        assert columns["phone"]["redacted"] == "mask"
        assert "values" not in columns["phone"]
        assert columns["institution"]["inferred"]["sensitivity"] == "contact"
        assert columns["institution"]["redacted"] == "mask"
        assert columns["institution"]["values"]

    def test_a_print_carrying_name_only_sensitivity_validates(self, tmp_path: Path) -> None:
        """`phone` classifies numeric, never sampled, so `contact` comes from its name alone."""

        conn = conn_config(tmp_path)
        Engine(MockAdapter(_valueless_fixture()), conn, tmp_path).generate()
        columns = _shapes_payload(tmp_path)["columns"]

        assert columns["phone"]["inferred"] == {"sensitivity": "contact"}

        errors = conformance_errors(tmp_path / "primary")
        assert errors == [], "\n".join(f"  {e.code} at {e.path}: {e.detail}" for e in errors)


class TestACoveredColumnIsNeverSketched:
    """SPEC 2.2.14: a sketch is a set of digests of the very cell values a rule withheld."""

    @staticmethod
    def _columns(
        tmp_path: Path,
        redaction_salt: str | None = None,
        **profile_fields: Any,
    ) -> dict[str, Any]:
        conn = conn_config(tmp_path, enumeration_threshold=0, redaction_salt=redaction_salt)
        conn = replace(conn, profile=replace(conn.profile, **profile_fields))
        Engine(MockAdapter(_sketchable_prose_fixture()), conn, tmp_path).generate()

        return artifact(tmp_path / "primary", "seedbank.collector")["columns"]

    @pytest.mark.parametrize("primitive", ["mask", "drop", "hash"])
    def test_every_primitive_withholds_the_sketch_of_a_covered_prose_column(
        self,
        tmp_path: Path,
        primitive: Primitive,
    ) -> None:
        """`field_notes` publishes no literal, so only the marker can exclude it."""

        columns = self._columns(
            tmp_path,
            redact=(RedactRule(columns=("*.field_notes",), with_=primitive),),
            redaction_salt="pepper",
        )

        assert columns["field_notes"]["redacted"] == primitive
        assert "sketch" not in columns["field_notes"]
        assert columns["institution"]["sketch"]["method"] == "kmv_md5_lo64"
        assert "redacted" not in columns["institution"]

    def test_the_flag_that_widens_the_population_does_not_widen_the_exclusion(
        self,
        tmp_path: Path,
    ) -> None:
        columns = self._columns(
            tmp_path,
            redact=(RedactRule(columns=("*.field_notes",), with_="mask"),),
            sketches=SketchesProfile(columns="all"),
        )

        assert "sketch" not in columns["field_notes"]
        assert columns["institution"]["sketch"]["method"] == "kmv_md5_lo64"

    def test_a_covered_column_whose_value_read_failed_still_declares_its_cover(
        self,
        tmp_path: Path,
    ) -> None:
        """No literal survived to be redacted and none was measured either."""

        conn = replace(
            conn_config(tmp_path),
            profile=replace(
                conn_config(tmp_path).profile,
                redact=(RedactRule(columns=("*.field_notes",), with_="mask"),),
            ),
        )
        Engine(MockAdapter(_unmeasured_values_fixture()), conn, tmp_path).generate()
        field_notes = artifact(tmp_path / "primary", "seedbank.accession")["columns"]["field_notes"]

        assert field_notes["unmeasured"] == ["distribution", "values", "values_coverage"]
        assert field_notes["redacted"] == "mask"
        assert "sketch" not in field_notes


class TestBoundsUnderARedactedColumn:
    """A rule reaching a bound-bearing column, from `generate` through to `check`: `drop`
    omits `range` and `percentiles` outright, `mask` and `hash` substitute in place.
    """

    @pytest.mark.parametrize("primitive", ["mask", "hash", "drop"])
    @pytest.mark.parametrize(
        ("kind", "pattern"),
        [("numeric", "*.phone"), ("temporal", "*.observed_at")],
    )
    def test_a_bound_bearing_column_validates(
        self,
        tmp_path: Path,
        kind: str,
        pattern: str,
        primitive: str,
    ) -> None:
        fixture = {"numeric": _valueless_fixture, "temporal": _dated_fixture}[kind]()

        assert _redacted_print_errors(tmp_path, fixture, pattern, primitive) == []

    def test_drop_removes_the_bounds_and_the_others_keep_them(self, tmp_path: Path) -> None:
        """Where the three primitives part company, and the measurements that do not."""

        dropped = self._phone(tmp_path / "d", "drop")
        masked = self._phone(tmp_path / "m", "mask")

        assert "range" not in dropped
        assert "percentiles" not in dropped
        assert masked["range"]["min"] == MASK_PLACEHOLDER
        assert masked["percentiles"]
        assert dropped["cardinality"] == masked["cardinality"]
        assert dropped["distribution"] == masked["distribution"]

    def test_every_primitive_withholds_unrepresentable(self, tmp_path: Path) -> None:
        """Which withheld bound lies outside years 0001-9999 is a fact about the literal."""

        dropped = self._observed_at(tmp_path / "d", "drop")
        masked = self._observed_at(tmp_path / "m", "mask")

        assert "range" not in dropped
        assert "unrepresentable" not in dropped
        assert masked["range"]["min"] == MASK_PLACEHOLDER
        assert "unrepresentable" not in masked

    def test_a_sensitivity_targeted_rule_reaches_the_same_outcome(self, tmp_path: Path) -> None:
        """`phone` reports `contact` from its column name with no sample drawn, so a
        sensitivity rule's coverage cannot be known at load time.
        """

        conn = replace(
            conn_config(tmp_path),
            profile=replace(
                conn_config(tmp_path).profile,
                redact=(RedactRule(sensitivity=("contact",), with_="drop"),),
            ),
        )
        Engine(MockAdapter(_valueless_fixture()), conn, tmp_path).generate()
        phone = _shapes_payload(tmp_path)["columns"]["phone"]

        assert phone["redacted"] == "drop"
        assert "range" not in phone
        assert "percentiles" not in phone
        assert conformance_errors(tmp_path / "primary") == []

    def _phone(self, tmp_path: Path, primitive: str) -> dict[str, Any]:
        conn = replace(
            conn_config(tmp_path),
            profile=replace(
                conn_config(tmp_path).profile,
                redact=(RedactRule(columns=("*.phone",), with_=primitive),),
            ),
        )
        Engine(MockAdapter(_valueless_fixture()), conn, tmp_path).generate()

        return _shapes_payload(tmp_path)["columns"]["phone"]

    def _observed_at(self, tmp_path: Path, primitive: str) -> dict[str, Any]:
        conn = replace(
            conn_config(tmp_path),
            redaction_salt="pepper",
            profile=replace(
                conn_config(tmp_path).profile,
                redact=(RedactRule(columns=("*.observed_at",), with_=primitive),),
            ),
        )
        Engine(MockAdapter(_dated_fixture()), conn, tmp_path).generate()
        payload = artifact(tmp_path / "primary", "seedbank.germination_trial")

        return payload["columns"]["observed_at"]


class TestAggregatesUnderARedactedColumn:
    """SPEC 2.2.9 end-to-end through `generate`: a redacted column publishes its count profile
    and withholds every statistic computed from what its values are, at any size.
    """

    WITHHELD_NUMERIC = ("mean", "sum", "zero_count", "negative_count", "quantized_count")

    def _amount(
        self,
        tmp_path: Path,
        *,
        values: tuple[int, ...],
        redact: bool = True,
    ) -> dict[str, Any]:
        """`values` is the scanned rows themselves, so repeats decide `cardinality`."""

        counts = Counter(values)
        non_null = len(values)
        distinct = len(counts)
        total = float(sum(values))
        mean = total / non_null
        table = mock_table(
            "fixture.staging",
            columns(("amount", "bigint", True)),
            {
                "amount": ColumnStats(
                    sql_type="bigint",
                    nullable=True,
                    null_count=0,
                    null_rate=0.0,
                    cardinality=distinct,
                    cardinality_ratio=round(distinct / non_null, 6),
                    cardinality_method="exact",
                    range=Range(min=min(values), max=max(values)),
                    percentiles={"p50": sorted(values)[non_null // 2]},
                    mean=mean,
                    sum=total,
                    zero_count=0,
                    negative_count=0,
                    quantized_count=non_null,
                    values=tuple(ValueCount(value=v, count=c) for v, c in counts.items()),
                    distribution="dominant_value" if distinct == 1 else "uniform",
                    frequencies=Frequencies(
                        top=max(counts.values()),
                        bottom=min(counts.values()),
                        listed=distinct,
                        total=non_null,
                    ),
                ),
            },
            ddl="CREATE TABLE fixture.staging (amount bigint);\n",
            row_count=non_null,
        )
        # enumeration_threshold=0 keeps `amount` out of the categorical bucket regardless of
        # cardinality, so both scenarios below classify `numeric` - the footnote's own axis.
        conn = replace(
            conn_config(tmp_path, enumeration_threshold=0),
            profile=replace(
                conn_config(tmp_path, enumeration_threshold=0).profile,
                redact=(RedactRule(columns=("*.amount",), with_="mask"),) if redact else (),
            ),
        )
        Engine(MockAdapter({"fixture.staging": table}), conn, tmp_path).generate()
        payload = artifact(tmp_path / "primary", "fixture.staging")

        return payload["columns"]["amount"]

    @pytest.mark.parametrize(
        "values",
        [(42,), (10, 20, 30), (85,) * 480, (85,) * 479 + (86,)],
        ids=["one-row", "many-distinct", "many-rows-one-distinct", "a-second-distinct-value"],
    )
    def test_every_aggregate_is_withheld_at_any_size_beside_the_value_counts(
        self,
        tmp_path: Path,
        values: tuple[int, ...],
    ) -> None:
        """No threshold on rows or distinctness makes an aggregate safe."""

        amount = self._amount(tmp_path, values=values)

        assert amount["classification"] == "numeric"
        assert amount["redacted"] == "mask"
        assert amount["cardinality"] == len(set(values))
        assert not set(self.WITHHELD_NUMERIC) & amount.keys()
        assert amount["range"]["min"] == MASK_PLACEHOLDER
        assert sorted(entry["count"] for entry in amount["values"]) == sorted(
            Counter(values).values(),
        )

    def test_published_on_the_same_column_unredacted(self, tmp_path: Path) -> None:
        amount = self._amount(tmp_path, values=(10, 20, 30), redact=False)

        assert set(self.WITHHELD_NUMERIC) <= amount.keys()
        assert amount["sum"] == 60.0  # noqa: RUF069 - the expected value is an exact literal

    def _institution(self, tmp_path: Path, *, distinct: int) -> dict[str, Any]:
        rows = 480
        values = tuple(f"institute {i:012d}" for i in range(distinct))
        per_value = rows // distinct
        collector = mock_table(
            "seedbank.collector",
            columns(("institution", "text")),
            {
                "institution": ColumnStats(
                    sql_type="text",
                    nullable=False,
                    null_count=0,
                    null_rate=0.0,
                    cardinality=distinct,
                    cardinality_ratio=round(distinct / rows, 6),
                    cardinality_method="exact",
                    values=tuple(ValueCount(value=v, count=per_value) for v in values),
                    values_coverage=1.0,
                    distribution="dominant_value" if distinct == 1 else "uniform",
                    length=Length(min=23, max=23, avg=23.0, p95=23.0),
                    empty_count=0,
                ),
            },
            ddl="CREATE TABLE seedbank.collector (institution text);\n",
            row_count=rows,
        )
        conn = replace(
            conn_config(tmp_path),
            profile=replace(
                conn_config(tmp_path).profile,
                redact=(RedactRule(columns=("*.institution",), with_="mask"),),
            ),
        )
        Engine(MockAdapter({"seedbank.collector": collector}), conn, tmp_path).generate()
        payload = artifact(tmp_path / "primary", "seedbank.collector")

        return payload["columns"]["institution"]

    @pytest.mark.parametrize("distinct", [1, 2])
    def test_length_is_withheld_whatever_the_distinct_count(
        self,
        tmp_path: Path,
        distinct: int,
    ) -> None:
        """With one value `min == max == avg` is the withheld literal's own character count."""

        institution = self._institution(tmp_path, distinct=distinct)

        assert institution["classification"] == "categorical"
        assert institution["redacted"] == "mask"
        assert "length" not in institution
        assert [entry["count"] for entry in institution["values"]] == [480 // distinct] * distinct


class TestRedactedDayCounts:
    """A redacted temporal column's derived day counts are floored to 90, under every primitive.

    `_dated_fixture`'s values sit below the granularity, so these seed their own: 89 days
    (stale) floors to 0, which reads as `live` if `classification` is re-derived from the
    coarsened integer rather than the true age.
    """

    @pytest.mark.parametrize("primitive", ["mask", "hash", "drop"])
    def test_max_age_days_is_floored_to_90(self, tmp_path: Path, primitive: str) -> None:
        observed_at = self._observed_at(tmp_path, primitive)

        assert observed_at["freshness"]["max_age_days"] == 0

    @pytest.mark.parametrize("primitive", ["mask", "hash"])
    def test_span_days_is_floored_to_90(self, tmp_path: Path, primitive: str) -> None:
        """`drop` carries no `range` block at all - nothing to coarsen there."""

        observed_at = self._observed_at(tmp_path, primitive)

        assert observed_at["range"]["span_days"] == 360

    def test_classification_still_reads_the_true_age_not_the_coarsened_one(
        self,
        tmp_path: Path,
    ) -> None:
        """89 days is `stale`; floored to 0 it would misread as `live`."""

        observed_at = self._observed_at(tmp_path, "mask")

        assert observed_at["freshness"]["max_age_days"] == 0
        assert observed_at["freshness"]["classification"] == "stale"

    def test_an_unredacted_column_is_uncoarsened(self, tmp_path: Path) -> None:
        conn = replace(
            conn_config(tmp_path),
            profile=replace(conn_config(tmp_path).profile, redact=()),
        )
        Engine(MockAdapter(_stale_dated_fixture()), conn, tmp_path).generate()
        observed_at = self._payload(tmp_path)

        assert observed_at["freshness"]["max_age_days"] == 89
        assert observed_at["range"]["span_days"] == 400

    def _observed_at(self, tmp_path: Path, primitive: str) -> dict[str, Any]:
        conn = replace(
            conn_config(tmp_path),
            redaction_salt="pepper",
            profile=replace(
                conn_config(tmp_path).profile,
                redact=(RedactRule(columns=("*.observed_at",), with_=primitive),),
            ),
        )
        Engine(MockAdapter(_stale_dated_fixture()), conn, tmp_path).generate()

        return self._payload(tmp_path)

    def _payload(self, tmp_path: Path) -> dict[str, Any]:
        payload = artifact(tmp_path / "primary", "seedbank.germination_trial")

        return payload["columns"]["observed_at"]


def _stale_dated_fixture() -> dict[str, MockTable]:
    """`_dated_fixture` with a `stale` age (89 days) and a 400-day span, both below their own
    coarsening boundary so coarsening changes them.

    `max_age_days` is engine-derived from `range.max` against the run's instant, so `max` is
    dated 89 days back; `span_days` is a bare override, asserted independently of `range.min`.
    """

    fixture = _dated_fixture()
    table = fixture["seedbank.germination_trial"]
    stats = table.stats["observed_at"]
    assert stats.range is not None
    stale_max = (datetime.now(UTC) - timedelta(days=89)).strftime("%Y-%m-%dT%H:%M:%SZ")
    coarsened = replace(
        stats,
        range=replace(stats.range, max=stale_max, span_days=400),
    )

    return {
        "seedbank.germination_trial": replace(
            table,
            stats={"observed_at": coarsened},
        ),
    }


def _redacted_print_errors(
    tmp_path: Path,
    fixture: dict[str, MockTable],
    columns_glob: str,
    primitive: str,
) -> list[Any]:
    """Generate under one rule and return the print's error-severity conformance issues."""

    conn = replace(
        conn_config(tmp_path),
        redaction_salt="pepper",
        profile=replace(
            conn_config(tmp_path).profile,
            redact=(RedactRule(columns=(columns_glob,), with_=primitive),),
        ),
    )
    Engine(MockAdapter(fixture), conn, tmp_path).generate()

    return conformance_errors(tmp_path / "primary")


def _shapes_payload(tmp_path: Path) -> dict[str, Any]:
    return artifact(tmp_path / "primary", "fixture.contact_probe")


def _valueless_fixture() -> dict[str, MockTable]:
    """One table carrying the two classifications that hold no cell values, plus a control.

    `phone` is a bigint above the enumeration threshold, so it classifies numeric whatever
    its uniqueness (SPEC 4.2); its `contact` sensitivity comes from the name, no sample drawn.
    """

    return {
        "fixture.contact_probe": mock_table(
            "fixture.contact_probe",
            columns(
                ("phone", "bigint"),
                ("payload", "jsonb", True),
                ("field_photo", "bytea", True),
            ),
            {
                "phone": ColumnStats(
                    sql_type="bigint",
                    nullable=False,
                    null_count=0,
                    null_rate=0.0,
                    cardinality=80,
                    cardinality_ratio=0.8,
                    cardinality_method="exact",
                    range=Range(min=1, max=99),
                    percentiles={"p50": 50},
                    mean=49.5,
                    sum=4950.0,
                    zero_count=0,
                    negative_count=0,
                    quantized_count=80,
                    values=(ValueCount(value=50, count=2), ValueCount(value=51, count=1)),
                    distribution="uniform",
                    frequencies=Frequencies(top=2, bottom=1, listed=80, total=100),
                ),
                "payload": ColumnStats(
                    sql_type="jsonb",
                    nullable=True,
                    null_count=0,
                    null_rate=0.0,
                    cardinality=60,
                    cardinality_ratio=0.6,
                    cardinality_method="exact",
                ),
                "field_photo": ColumnStats(
                    sql_type="bytea",
                    nullable=True,
                    null_count=0,
                    null_rate=0.0,
                    cardinality=None,
                    cardinality_ratio=None,
                    cardinality_method=None,
                ),
            },
            ddl="CREATE TABLE fixture.contact_probe (phone bigint, payload jsonb, field_photo bytea);\n",
            row_count=100,
        ),
    }


def _dated_fixture() -> dict[str, MockTable]:
    """One temporal column, the other classification whose row carries bounds.

    Unlike numeric, `drop` keeps the `range.max`-derived `freshness`, and `range` carries
    `span_days`. `unrepresentable` names `max`, so `drop` is exercised against a field naming
    another; `max` sits a day before the run's instant, so `max_age_days` always reads 1.
    """

    now = datetime.now(UTC)
    observed_min = (now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    observed_max = (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

    return {
        "seedbank.germination_trial": mock_table(
            "seedbank.germination_trial",
            columns(("observed_at", "timestamp")),
            {
                "observed_at": ColumnStats(
                    sql_type="timestamp",
                    nullable=False,
                    null_count=0,
                    null_rate=0.0,
                    cardinality=60,
                    cardinality_ratio=0.6,
                    cardinality_method="exact",
                    range=Range(min=observed_min, max=observed_max, span_days=1),
                    percentiles={"p50": observed_max},
                    values=(
                        ValueCount(value=observed_max, count=2),
                        ValueCount(value=observed_min, count=1),
                    ),
                    distribution="uniform",
                    frequencies=Frequencies(top=2, bottom=1, listed=60, total=80),
                    unrepresentable=("max",),
                    quantized_count=0,
                ),
            },
            ddl="CREATE TABLE seedbank.germination_trial (observed_at timestamp);\n",
            row_count=100,
        ),
    }


def _unmeasured_values_fixture() -> dict[str, MockTable]:
    """A text column whose value read failed: no literal published, and `unmeasured` says so."""

    return {
        "seedbank.accession": mock_table(
            "seedbank.accession",
            columns(("field_notes", "text")),
            {
                "field_notes": ColumnStats(
                    sql_type="text",
                    nullable=False,
                    null_count=0,
                    null_rate=0.0,
                    cardinality=100,
                    cardinality_ratio=0.5,
                    cardinality_method="exact",
                    values=None,
                    empty_count=0,
                    unmeasured=("values", "values_coverage", "distribution"),
                ),
            },
            ddl="CREATE TABLE seedbank.accession (field_notes text);\n",
            row_count=200,
        ),
    }


def _sketchable_prose_fixture() -> dict[str, MockTable]:
    """Two text columns with exhaustive value lists, so both are sketched; one reads as prose."""

    notes = tuple(
        f"the specimen in tray {i} was rehoused and has recovered since" for i in range(20)
    )
    institutions = tuple(f"institute-{i:02d}" for i in range(20))

    def stats(values: tuple[str, ...], width: int) -> ColumnStats:
        return ColumnStats(
            sql_type="text",
            nullable=False,
            null_count=0,
            null_rate=0.0,
            cardinality=20,
            cardinality_ratio=0.5,
            cardinality_method="exact",
            values=tuple(ValueCount(value=v, count=2) for v in values),
            values_coverage=1.0,
            distribution="uniform",
            empty_count=0,
            length=Length(min=width, max=width, avg=float(width), p95=float(width)),
        )

    return {
        "seedbank.collector": mock_table(
            "seedbank.collector",
            columns(("field_notes", "text"), ("institution", "text")),
            {
                "field_notes": stats(notes, 58),
                "institution": stats(institutions, 13),
            },
            ddl="CREATE TABLE seedbank.collector (field_notes text, institution text);\n",
            samples={"field_notes": list(notes), "institution": list(institutions)},
            row_count=40,
        ),
    }


class TestARedactedColumnPublishesItsCountProfile:
    """SPEC 2.2.9 on real duckdb data: twins renamed one-to-one publish the same count profile.

    Unredacted twins must differ, or the test proves nothing.
    """

    SEEDS = (565, 566, 567)
    POOLS: ClassVar[dict[str, tuple[str, tuple[Any, ...]]]] = {
        "integer": ("INTEGER", tuple(range(-6, 40))),
        "string": (
            "VARCHAR",
            ("", "a", "bb", "Ab", "ab", "ab ", "ccc", "delta", "x9", "q", "zz top"),
        ),
        "timestamp": (
            "TIMESTAMP",
            tuple(f"2024-03-01 {d % 24:02d}:{7 * (d % 3):02d}:00" for d in range(20))
            + ("infinity",),
        ),
    }

    @pytest.mark.parametrize("primitive", ["mask", "drop", "hash"])
    @pytest.mark.parametrize("kind", ["integer", "string", "timestamp", "unique_key"])
    def test_relabelled_twins_publish_the_same_statistics(
        self,
        tmp_path: Path,
        primitive: str,
        kind: str,
    ) -> None:
        pairs = self._build(tmp_path, kind)
        columns = self._generate(tmp_path, primitive)

        for left, right in pairs["redacted"]:
            assert self._comparable(columns[left]) == self._comparable(columns[right]), (
                left,
                right,
            )

        assert any(
            self._comparable(columns[left]) != self._comparable(columns[right])
            for left, right in pairs["control"]
        )

    def _build(self, tmp_path: Path, kind: str) -> dict[str, list[tuple[str, str]]]:
        import duckdb

        con = duckdb.connect(str(tmp_path / "twins.duckdb"))
        pairs: dict[str, list[tuple[str, str]]] = {"redacted": [], "control": []}

        for seed in self.SEEDS:
            rng = random.Random(f"{kind}-{seed}")
            sql_type, pool = self.POOLS["string" if kind == "unique_key" else kind]
            size = rng.randint(3, 5)
            picked = rng.sample(pool, 2 * size)
            counts = (
                [1] * size if kind == "unique_key" else [rng.randint(1, 9) for _ in range(size)]
            )
            nulls = 0 if kind == "unique_key" else rng.randint(0, 3)

            for group in ("redacted", "control"):
                names = []

                for side, literals in (("l", picked[:size]), ("r", picked[size:])):
                    name = f"{group}_{seed}_{side}"
                    rows = [lit for lit, c in zip(literals, counts, strict=True) for _ in range(c)]
                    rows += [None] * nulls
                    rng.shuffle(rows)
                    con.execute(f"CREATE TABLE {name} (id INTEGER PRIMARY KEY, v {sql_type})")
                    con.executemany(
                        f"INSERT INTO {name} VALUES (?, CAST(? AS {sql_type}))",
                        [(i, None if r is None else str(r)) for i, r in enumerate(rows)],
                    )
                    names.append(name)

                pairs[group].append((names[0], names[1]))

        con.close()

        return pairs

    def _generate(self, tmp_path: Path, primitive: str) -> dict[str, dict[str, Any]]:
        from dbprint.adapters.duckdb import DuckdbAdapter

        conn = ConnectionConfig(
            name="twins",
            adapter="duckdb",
            output=tmp_path / "prints",
            redaction_salt="relabelling-salt",
            profile=ProfileConfig(
                statistics=StatisticsProfile(enumeration_threshold=1),
                redact=(RedactRule(columns=("*.redacted_*.v",), with_=primitive),),
            ),
        )
        adapter = DuckdbAdapter({"database": str(tmp_path / "twins.duckdb")})
        Engine(adapter, conn, tmp_path).generate()

        return {
            path.parent.name: yaml.safe_load(path.read_text())["columns"]["v"]
            for path in (tmp_path / "prints" / "twins").rglob("statistics.yaml")
        }

    @staticmethod
    def _comparable(column: dict[str, Any]) -> dict[str, Any]:
        out = {field: value for field, value in column.items() if field not in _SPELLS_THE_VALUES}

        if "values" in column:
            out["values"] = [entry["count"] for entry in column["values"]]

        return out


# Fields a relabelled twin legitimately publishes differently: the literals themselves, and what is
# read off them (freshness from the range, looks_like and epoch_unit from the values).
_SPELLS_THE_VALUES = frozenset({"percentiles", "range", "values", "freshness", "inferred"})


class TestNoAggregateSolvesAMaskedColumn:
    """Three masked columns whose values the published aggregates would otherwise solve for exactly."""

    _WITHHELD = (
        "sum",
        "mean",
        "zero_count",
        "negative_count",
        "quantized_count",
        "length",
        "empty_count",
    )

    @pytest.mark.parametrize("threshold", [50, 1], ids=["default", "threshold-1"])
    def test_no_redacted_column_publishes_an_aggregate_that_solves_it(
        self,
        tmp_path: Path,
        threshold: int,
    ) -> None:
        import duckdb

        from dbprint.adapters.duckdb import DuckdbAdapter

        con = duckdb.connect(str(tmp_path / "garden.duckdb"))
        con.execute("CREATE TABLE curator (id INTEGER, stipend INTEGER)")
        con.executemany(
            "INSERT INTO curator VALUES (?, ?)",
            [(i, 7250 if i % 6 == 0 else 0) for i in range(60)],
        )
        con.execute("CREATE TABLE plot (id INTEGER, visits INTEGER)")
        rows = [v for v in range(1, 21) for _ in range(60 - 2 * v)] + list(range(21, 56))
        con.executemany("INSERT INTO plot VALUES (?, ?)", list(enumerate(rows)))
        con.execute("CREATE TABLE vault (id INTEGER, code VARCHAR)")
        con.executemany(
            "INSERT INTO vault VALUES (?, ?)",
            [(i, "" if i < 40 else "AB12CD34EF56") for i in range(50)],
        )
        con.close()
        conn = ConnectionConfig(
            name="garden",
            adapter="duckdb",
            output=tmp_path / "prints",
            profile=ProfileConfig(
                statistics=StatisticsProfile(enumeration_threshold=threshold),
                redact=(
                    RedactRule(
                        columns=("*.curator.stipend", "*.plot.visits", "*.vault.code"),
                        with_="mask",
                    ),
                ),
            ),
        )
        Engine(
            DuckdbAdapter({"database": str(tmp_path / "garden.duckdb")}),
            conn,
            tmp_path,
        ).generate()

        published = {
            path.parent.name: yaml.safe_load(path.read_text())["columns"]
            for path in (tmp_path / "prints" / "garden").rglob("statistics.yaml")
        }
        columns = {
            "curator": published["curator"]["stipend"],
            "plot": published["plot"]["visits"],
            "vault": published["vault"]["code"],
        }

        assert {
            table: sorted(set(col) & set(self._WITHHELD)) for table, col in columns.items()
        } == {
            "curator": [],
            "plot": [],
            "vault": [],
        }
