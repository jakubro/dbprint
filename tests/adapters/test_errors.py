"""QueryFailed - one-line form, detail block, and truncation budgets."""

from __future__ import annotations

from dbprint.adapters.errors import QueryFailed


class TestDetailBlock:
    def test_statement_and_params_rendered(self) -> None:
        exc = QueryFailed(TypeError("x"), "SELECT a\nFROM t\nWHERE b = ?", ("v",))
        detail = exc.detail()

        assert "statement:" in detail
        assert "WHERE b = ?" in detail
        assert "params: ('v',)" in detail

    def test_params_omitted_when_absent(self) -> None:
        detail = QueryFailed(TypeError("x"), "SELECT 1").detail()

        assert "params:" not in detail

    def test_the_statement_keeps_its_relative_indentation(self) -> None:
        exc = QueryFailed(
            TypeError("x"),
            "\n        SELECT\n          src.a\n        FROM t src\n        ",
        )

        assert exc.detail().splitlines()[-3:] == ["    SELECT", "      src.a", "    FROM t src"]

    def test_long_statement_truncated(self) -> None:
        detail = QueryFailed(TypeError("x"), "\n".join(f"line {i}" for i in range(40))).detail()

        assert "truncated" in detail
        assert "line 39" not in detail

    def test_long_params_truncated(self) -> None:
        detail = QueryFailed(TypeError("x"), "SELECT 1", ("v" * 500,)).detail()

        assert "truncated" in detail
        assert len(detail) < 500
