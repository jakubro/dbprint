"""Manifest assembly and the round-trip that carries entries between runs (SPEC 2.5).

An optional key survives `build` -> `carried_entry` both ways, or a skipped table rewrites its entry.
"""

from __future__ import annotations

import json
from importlib import resources
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from dbprint.config import LooksLikeProfile, ProfileConfig, ReadConfig, ReadSettings
from dbprint.engine.carried import CarriedTable, CommittedTable, carried_entry
from dbprint.engine.diff import DiffSelectors
from dbprint.engine.manifest_builder import (
    ManifestTableEntry,
    build,
    profile_delta,
    profile_dict,
)
from dbprint.spec.profile import effective_profile


DEFAULT_PROFILE: dict[str, Any] = {
    "read": {"tables": {"mode": "full"}, "views": {"mode": "catalog"}},
    "statistics": {
        "enumeration_threshold": 50,
        "top_n_values": 20,
        "percentiles": [1, 25, 50, 75, 99],
    },
    "looks_like": {"enabled": True, "sample_size": 1000},
    "null_patterns": {"enabled": True, "top_n": 20},
    "parts": {"enabled": True, "max": 20, "max_depth": 3},
    "timeline": {"enabled": True},
    "sketches": {"enabled": True, "columns": "required"},
    "relationships": {"infer": True},
}
NO_SELECTORS = DiffSelectors(include=("*",), exclude=())
_MANIFEST_DEFS = json.loads(
    resources.files("dbprint.spec.v1").joinpath("manifest.schema.json").read_text("utf-8"),
)["$defs"]


def _carried(fqn: str, payload: dict[str, Any], directory: Path = Path()) -> ManifestTableEntry:
    table = CommittedTable(fqn=fqn, entry=payload, directory=directory)
    carried = CarriedTable(table=table, reason="out_of_scope")

    return carried_entry(carried, resolved_max_age_days=None)


def _entry(**overrides: Any) -> ManifestTableEntry:
    """Defaults to seedbank.accession's identity; both annotation flags start off."""

    fields: dict[str, Any] = {
        "fqn": "seedbank.accession",
        "type": "table",
        "path": "seedbank/accession",
        "has_statistics": True,
        "has_relationships": True,
        "has_description": True,
        "has_statistics_annotations": False,
        "has_relationships_annotations": False,
        "row_count": 2500,
        "columns": 16,
        "profiled_at": "2026-03-09T14:27:36Z",
    }
    fields.update(overrides)

    return ManifestTableEntry(**fields)


def _matview_entry(**overrides: Any) -> ManifestTableEntry:
    """germination_by_taxon_mv's identity: refreshed every 30 days, not daily (SPEC 2.5)."""

    fields: dict[str, Any] = {
        "fqn": "seedbank.germination_by_taxon_mv",
        "type": "matview",
        "path": "seedbank/germination_by_taxon_mv",
        "row_count": 770,
        "columns": 4,
    }
    fields.update(overrides)

    return _entry(**fields)


def _manifest(entries: list[ManifestTableEntry], **overrides: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "connection_name": "primary",
        "adapter_kind": "postgres",
        "entries": entries,
        "generated_at": "2026-08-01T00:00:00Z",
        "profile": DEFAULT_PROFILE,
        "selectors": NO_SELECTORS,
        "redaction_rules_configured": 0,
        "default_collation": "en_US.UTF-8",
        "dbprint_version": "0.9.0",
    }
    fields.update(overrides)

    return build(**fields)


def _payload(entry: ManifestTableEntry, **overrides: Any) -> dict[str, Any]:
    return _manifest([entry], **overrides)["tables"][entry.fqn]


class TestFreshnessThreshold:
    def test_a_resolved_threshold_is_recorded_and_survives_a_carry_forward(self) -> None:
        payload = _payload(_matview_entry(max_age_days=30))
        carried = _carried("seedbank.germination_by_taxon_mv", payload)

        assert payload["max_age_days"] == 30
        assert carried.max_age_days == 30
        assert _payload(carried)["max_age_days"] == 30

    def test_an_unrecorded_threshold_emits_no_key_and_stays_unrecorded_through_a_carry(
        self,
    ) -> None:
        """A null would claim the producer resolved nothing, which is different from absent."""

        payload = _payload(_matview_entry())
        carried = _carried("seedbank.germination_by_taxon_mv", payload)

        assert "max_age_days" not in payload
        assert carried.max_age_days is None
        assert "max_age_days" not in _payload(carried)


class TestAnnotationsPresence:
    @pytest.mark.parametrize("kind", ["statistics", "relationships"])
    def test_an_authored_file_is_declared_and_presence_follows_the_file_on_disk_across_a_carry(
        self,
        tmp_path: Path,
        kind: str,
    ) -> None:
        flag, key = f"has_{kind}_annotations", f"{kind}_annotations"
        payload = _payload(_entry(**{flag: True}))
        written, deleted = tmp_path / "written", tmp_path / "deleted"
        written.mkdir()
        deleted.mkdir()
        (written / f"{kind}.annotations.yaml").write_text("format_version: 1\n")

        kept = _carried("seedbank.accession", payload, written)
        dropped = _carried("seedbank.accession", payload, deleted)
        added = _carried("seedbank.accession", _payload(_entry()), written)

        assert payload["artifacts"][key] == f"{kind}.annotations.yaml"
        assert key not in _payload(_entry())["artifacts"]
        assert getattr(kept, flag) is True
        assert key in _payload(kept)["artifacts"]
        assert getattr(dropped, flag) is False
        assert key not in _payload(dropped)["artifacts"]
        assert getattr(added, flag) is True


class TestManifestAnnotationsPresence:
    """SPEC 2.7.3: `manifest_annotations` is a top-level flag, not a per-table one."""

    def test_declared_only_when_authored(self) -> None:
        manifest = _manifest([_entry()], has_manifest_annotations=True)

        assert manifest["manifest_annotations"] == "manifest.annotations.yaml"
        assert "manifest_annotations" not in _manifest([_entry()])


class TestProvenance:
    """SPEC 2.5: the manifest records what produced the print."""

    def test_the_default_profile_records_every_block(self) -> None:
        assert profile_dict(ProfileConfig()) == DEFAULT_PROFILE
        assert _manifest([_entry()])["profile"] == DEFAULT_PROFILE

    def test_a_switched_off_feature_records_no_parameters(self) -> None:
        profile = ProfileConfig(looks_like=LooksLikeProfile(enabled=False, sample_size=7))

        assert profile_dict(profile)["looks_like"] == {"enabled": False}

    def test_a_read_block_records_only_its_modes_parameters(self) -> None:
        read = ReadSettings(tables=ReadConfig(mode="filter", filter="id > 0", max_rows=9))

        assert profile_dict(ProfileConfig(read=read))["read"]["tables"] == {
            "mode": "filter",
            "filter": "id > 0",
        }

    @pytest.mark.parametrize(
        "read",
        [
            ReadSettings(),
            ReadSettings(tables=ReadConfig(mode="sample", fraction=0.25)),
            ReadSettings(tables=ReadConfig(mode="sample", max_rows=500, materialize=False)),
            ReadSettings(views=ReadConfig(mode="filter", filter="id > 0")),
        ],
    )
    def test_the_schema_requires_every_leaf_the_producer_records(self, read: ReadSettings) -> None:
        recorded = profile_dict(ProfileConfig(read=read))
        validator = Draft202012Validator({"$ref": "#/$defs/Profile", "$defs": _MANIFEST_DEFS})

        assert validator.is_valid(recorded)

        for path in _leaves(recorded):
            assert not validator.is_valid(_without(recorded, path)), path

    def test_a_delta_names_each_differing_block_whole(self) -> None:
        sampled = {**DEFAULT_PROFILE, "read": {**DEFAULT_PROFILE["read"]}}
        sampled["read"]["tables"] = {"mode": "sample", "max_rows": 9, "materialize": True}
        ceiling = {**sampled, "read": {**sampled["read"]}}
        ceiling["read"]["tables"] = {"mode": "sample", "fraction": 0.5, "materialize": True}
        delta = profile_delta(ceiling, sampled)

        assert delta == {"read": {"tables": ceiling["read"]["tables"]}}
        assert effective_profile(sampled, delta) == ceiling
        assert profile_delta(DEFAULT_PROFILE, DEFAULT_PROFILE) is None

    def test_the_manifest_records_the_selectors_rules_and_collation_as_applied(self) -> None:
        manifest = _manifest(
            [_entry()],
            selectors=DiffSelectors(include=("public.*",), exclude=("public.curation_event",)),
            redaction_rules_configured=3,
            default_collation="C",
        )

        assert manifest["selectors"] == {
            "include": ["public.*"],
            "exclude": ["public.curation_event"],
        }
        assert manifest["redaction_rules_configured"] == 3
        assert manifest["default_collation"] == "C"

    def test_a_table_with_no_override_carries_no_profile_and_stays_that_way_through_a_carry(
        self,
    ) -> None:
        payload = _payload(_entry())
        carried = _carried("seedbank.accession", payload)

        assert "profile" not in payload
        assert carried.profile is None
        assert "profile" not in _payload(carried)

    def test_a_tables_own_override_is_recorded_and_survives_a_carry_forward(self) -> None:
        override = {"null_patterns": {"enabled": False}}
        payload = _payload(_entry(profile=override))
        carried = _carried("seedbank.accession", payload)

        assert payload["profile"] == override
        assert carried.profile == override
        assert _payload(carried)["profile"] == override


def _leaves(tree: dict[str, Any], prefix: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    return [
        leaf
        for key, value in tree.items()
        for leaf in (
            _leaves(value, (*prefix, key)) if isinstance(value, dict) else [(*prefix, key)]
        )
    ]


def _without(tree: dict[str, Any], path: tuple[str, ...]) -> dict[str, Any]:
    head, *rest = path

    return {
        key: (_without(value, tuple(rest)) if key == head and rest else value)
        for key, value in tree.items()
        if key != head or rest
    }
