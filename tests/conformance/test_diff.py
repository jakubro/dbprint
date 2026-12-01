"""diff.yaml privacy invariants beyond its JSON Schema, per SPEC 2.6."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from dbprint.conformance import diff
from dbprint.conformance.issue import Issue
from tests._secrets import FORMATS


_PATH = "prints/c/diff.yaml"
_SUMMARY_KEYS = (
    "tables_added",
    "tables_removed",
    "tables_modified",
    "columns_added",
    "columns_removed",
    "columns_type_changed",
    "columns_nullable_changed",
    "columns_default_changed",
    "statistics_drifted",
    "relationships_changed",
    "indexes_changed",
    "comments_changed",
    "unchanged_tables",
    "unevaluated_tables",
)


def _print_with(tmp_path: Path, columns: dict[str, Any], **entry: Any) -> dict[str, Any]:
    table_dir = tmp_path / "s" / "t"
    table_dir.mkdir(parents=True)
    (table_dir / "statistics.yaml").write_text(yaml.safe_dump({"columns": columns}))

    return {
        "tables": {"s.t": {"path": "s/t", "artifacts": {"statistics": "statistics.yaml"}, **entry}},
    }


class TestASecretLiteralIsNeverCompared:
    _KEY = FORMATS["ghp"]()

    def _event(self, stat: str, before: Any, after: Any) -> list[Issue]:
        change = {
            "kind": "statistic_changed",
            "table": "s.t",
            "column": "c",
            "stat": stat,
            "before": before,
            "after": after,
        }

        return diff.check(
            {
                "changes": [change],
                "summary": {key: int(key == "statistics_drifted") for key in _SUMMARY_KEYS},
            },
            _PATH,
        )

    @pytest.mark.parametrize(
        ("stat", "before", "after"),
        [
            ("values", [{"value": _KEY, "count": 2}], [{"value": "a", "count": 2}]),
            ("values", [{"value": "a", "count": 2}], [{"value": _KEY, "count": 2}]),
            ("range.max", "a", _KEY),
            ("percentiles.p99", _KEY, "a"),
        ],
    )
    def test_a_key_on_either_side(self, stat: str, before: Any, after: Any) -> None:
        issues = self._event(stat, before, after)

        assert [(i.path, i.code, i.severity) for i in issues] == [
            (f"{_PATH}::changes[0]", "privacy.secret-value-compared", "error"),
        ]
        assert self._KEY not in issues[0].detail

    @pytest.mark.parametrize(
        ("stat", "before", "after"),
        [
            ("values", [{"value": "a", "count": 2}], [{"value": "b", "count": 2}]),
            ("range.max", "a", "b"),
            ("null_count", 1, 2),
        ],
    )
    def test_ordinary_literals_and_other_statistics(
        self,
        stat: str,
        before: Any,
        after: Any,
    ) -> None:
        assert self._event(stat, before, after) == []


class TestARedactedColumnIsNeverComparedOnItsValues:
    def _changes(self, *stats: str, column: str = "email") -> dict[str, Any]:
        return {
            "changes": [
                {"kind": "statistic_changed", "table": "s.t", "column": column, "stat": stat}
                for stat in stats
            ],
        }

    def test_a_value_bearing_stat_compared_on_a_redacted_column(self, tmp_path: Path) -> None:
        manifest = _print_with(tmp_path, {"email": {"redacted": "mask"}, "id": {}})

        issues = diff.check_redacted_values(
            tmp_path,
            manifest,
            self._changes("cardinality", "range.max"),
            _PATH,
        )

        assert [(i.path, i.code, i.severity) for i in issues] == [
            (f"{_PATH}::changes[1]", "privacy.redacted-value-compared", "error"),
        ]

    def test_an_unredacted_column_may_compare_its_values(self, tmp_path: Path) -> None:
        manifest = _print_with(tmp_path, {"email": {"redacted": "mask"}, "id": {}})

        assert (
            diff.check_redacted_values(
                tmp_path,
                manifest,
                self._changes("range.max", column="id"),
                _PATH,
            )
            == []
        )


class TestEveryTableAndEventIsRead:
    def test_an_event_on_an_unredacted_column_does_not_hide_a_later_one(
        self,
        tmp_path: Path,
    ) -> None:
        manifest = _print_with(tmp_path, {"email": {"redacted": "hash"}, "id": {}})
        body = {
            "changes": [
                {"kind": "statistic_changed", "table": "s.t", "column": "id", "stat": "values"},
                {"kind": "statistic_changed", "table": "s.t", "column": "email", "stat": "values"},
            ],
        }

        assert [i.path for i in diff.check_redacted_values(tmp_path, manifest, body, _PATH)] == [
            f"{_PATH}::changes[1]",
        ]

    def test_tables_no_reader_can_use_do_not_hide_a_later_redacted_one(
        self,
        tmp_path: Path,
    ) -> None:
        for name, text in (
            ("c", "columns: [unclosed"),
            ("d", "- a list"),
            ("e", "columns: {email: {redacted: mask}}"),
        ):
            (tmp_path / "s" / name).mkdir(parents=True)
            (tmp_path / "s" / name / "statistics.yaml").write_text(text)

        stats = {"statistics": "statistics.yaml"}
        manifest = {
            "tables": {
                "s.a": {"path": "s/a", "artifacts": {"ddl": "ddl.sql"}},
                "s.b": {"path": "s/b", "artifacts": stats},
                "s.c": {"path": "s/c", "artifacts": stats},
                "s.d": {"path": "s/d", "artifacts": stats},
                "s.e": {"path": "s/e", "artifacts": stats},
            },
        }
        body = {
            "changes": [
                {"kind": "statistic_changed", "table": "s.e", "column": "email", "stat": "values"},
            ],
        }

        assert len(diff.check_redacted_values(tmp_path, manifest, body, _PATH)) == 1
