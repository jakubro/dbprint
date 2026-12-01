"""Manifest entries cross-checked against the files on disk and against diff.yaml, per SPEC 2.5."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import yaml

from dbprint.adapters import MockAdapter
from dbprint.conformance import manifest, validate_print
from dbprint.conformance.issue import Issue
from dbprint.engine import Engine
from tests._curator import conn_config, curator_fixture


def _write(root: Path, rel: str, body: Any) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body if isinstance(body, str) else yaml.safe_dump(body))


def _entry(path: str = "s/t", **artifacts: str) -> dict[str, Any]:
    return {"path": path, "artifacts": artifacts}


class TestTheColumnCount:
    def _check(self, tmp_path: Path, count: Any, statistics: dict[str, Any]) -> list[Issue]:
        _write(tmp_path, "s/t/statistics.yaml", statistics)
        entry = {**_entry(statistics="statistics.yaml"), "columns": count}

        return manifest.check(tmp_path, {"tables": {"s.t": entry}})

    def test_a_count_the_file_disagrees_with(self, tmp_path: Path) -> None:
        issues = self._check(tmp_path, 3, {"columns": {"a": {}, "b": {}}})

        assert [(i.path, i.code, i.severity) for i in issues] == [
            ("s/t/statistics.yaml", "manifest.columns-count-mismatch", "error"),
        ]

    def test_an_empty_map_under_a_scope_is_exempt(self, tmp_path: Path) -> None:
        assert self._check(tmp_path, 3, {"columns": {}, "scope": {"rows_scanned": 0}}) == []

    def test_an_empty_map_under_a_scope_that_read_rows_is_counted(self, tmp_path: Path) -> None:
        statistics = {"columns": {}, "scope": {"rows_scanned": 3}}

        assert [i.code for i in self._check(tmp_path, 3, statistics)] == [
            "manifest.columns-count-mismatch",
        ]


class TestAnEntryLeadingOutOfThePrint:
    """`manifest.path-outside-print` per shape (SPEC 2.5, 6.3); a link inside the print is fine."""

    CODE = "manifest.path-outside-print"

    @staticmethod
    def _print(tmp_path: Path) -> Path:
        Engine(MockAdapter(curator_fixture()), conn_config(tmp_path), tmp_path).generate()

        return tmp_path / "primary"

    @staticmethod
    def _edit(root: Path, change: Any) -> None:
        path = root / "manifest.yaml"
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        change(data["tables"]["public.curator"])
        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

    def _found(self, root: Path) -> list[Issue]:
        return [issue for issue in validate_print(root) if issue.code == self.CODE]

    def test_a_climbing_path(self, tmp_path: Path) -> None:
        root = self._print(tmp_path)
        self._edit(root, lambda entry: entry.update(path="../../.."))

        assert [i.path for i in self._found(root)] == ["manifest.yaml::tables.public.curator.path"]

    def test_an_absolute_path_is_reported_not_raised(self, tmp_path: Path) -> None:
        root = self._print(tmp_path)
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        self._edit(root, lambda entry: entry.update(path=str(elsewhere)))

        assert [i.path for i in self._found(root)] == ["manifest.yaml::tables.public.curator.path"]

    def test_a_path_that_cannot_resolve_is_reported_not_raised(self, tmp_path: Path) -> None:
        root = self._print(tmp_path)
        self._edit(root, lambda entry: entry.update(path="public/cur\0ator"))

        assert [i.path for i in self._found(root)] == ["manifest.yaml::tables.public.curator.path"]

    def test_a_backslash_named_link_is_not_taken_for_a_root_file(self, tmp_path: Path) -> None:
        root = self._print(tmp_path)
        (tmp_path / "outside").mkdir()
        (root / ".\\diff.yaml").symlink_to(tmp_path / "outside")
        self._edit(root, lambda entry: entry.update(path=".\\diff.yaml"))

        assert [i.path for i in self._found(root)] == ["manifest.yaml::tables.public.curator.path"]

    def test_a_linked_table_directory(self, tmp_path: Path) -> None:
        root = self._print(tmp_path)
        directory = root / "public" / "curator"
        shutil.move(directory, tmp_path / "curator")
        directory.symlink_to(tmp_path / "curator")

        [issue] = self._found(root)

        assert "public/curator" in issue.detail

    def test_a_linked_declared_file(self, tmp_path: Path) -> None:
        root = self._print(tmp_path)
        (tmp_path / "notes.md").write_text("# outside\n", encoding="utf-8")
        (root / "public" / "curator" / "description.md").symlink_to(tmp_path / "notes.md")
        self._edit(root, lambda entry: entry["artifacts"].update(description="description.md"))

        issues = validate_print(root)

        [issue] = [i for i in issues if i.code == self.CODE]

        assert "public/curator/description.md" in issue.detail
        assert [i for i in issues if i.code == "layout.unexpected-directory-level"] == []

    def test_a_linked_connection_root_file(self, tmp_path: Path) -> None:
        root = self._print(tmp_path)
        (tmp_path / "guide.md").write_text("outside\n", encoding="utf-8")
        (root / "reading.md").unlink()
        (root / "reading.md").symlink_to(tmp_path / "guide.md")

        assert [i.path for i in self._found(root)] == ["reading.md"]

    def test_a_link_inside_the_print_is_followed(self, tmp_path: Path) -> None:
        root = self._print(tmp_path)
        (root / "shared").mkdir()
        (root / "shared" / "curator.md").write_text("# curator\n", encoding="utf-8")
        (root / "public" / "curator" / "description.md").symlink_to(root / "shared" / "curator.md")
        self._edit(root, lambda entry: entry["artifacts"].update(description="description.md"))

        assert self._found(root) == []
