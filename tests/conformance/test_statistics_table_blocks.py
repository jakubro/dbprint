"""A statistics.yaml whose scan read no row is judged against no column map."""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

import yaml

from dbprint.conformance import validate_print


class TestAFileThatScannedNothing:
    _COLUMN_NAME_CODES: ClassVar[set[str]] = {
        "stats.grain-unknown-column",
        "stats.physical-layout-unknown-column",
        "stats.physical-layout-key-missing-marker",
        "stats.merging-unknown-column",
    }

    def _codes(self, tmp_path: Path, rows_scanned: int, **blocks: Any) -> set[str]:
        key = [{"expression": "k", "column": "k"}]
        statistics = {
            "format_version": 1,
            "table": "s.t",
            "type": "table",
            "profiled_at": "2026-01-01T00:00:00Z",
            "row_count": 3,
            "row_count_method": "exact",
            "scope": {"rows_scanned": rows_scanned, "filter": "1 = 0"},
            "grain": {"keys": [{"columns": ["k"], "detection": "declared"}]},
            "physical_layout": {"mechanism": "partition", "keys": key},
            "merging": {"engine": "ReplacingMergeTree", "key": key},
            "columns": {},
            **blocks,
        }
        (tmp_path / "s" / "t").mkdir(parents=True)
        (tmp_path / "s" / "t" / "statistics.yaml").write_text(yaml.safe_dump(statistics))
        manifest = {
            "format_version": 1,
            "tables": {"s.t": {"path": "s/t", "artifacts": {"statistics": "statistics.yaml"}}},
        }
        (tmp_path / "manifest.yaml").write_text(yaml.safe_dump(manifest))

        return {issue.code for issue in validate_print(tmp_path)}

    def test_no_column_name_is_judged_against_the_empty_map(self, tmp_path: Path) -> None:
        assert self._codes(tmp_path, 0) & self._COLUMN_NAME_CODES == set()

    def test_a_read_that_took_rows_is_judged(self, tmp_path: Path) -> None:
        assert self._codes(tmp_path, 3) & self._COLUMN_NAME_CODES == self._COLUMN_NAME_CODES

    def test_a_measured_block_naming_a_column_is_still_a_fault(self, tmp_path: Path) -> None:
        dependencies = [{"determinant": "k", "dependent": "w", "strength": 1.0}]

        assert "stats.dependencies-unknown-column" in self._codes(
            tmp_path,
            0,
            dependencies=dependencies,
        )
