"""The binary hex read of each vendor carries no syntax a foreign vendor would reject."""

from __future__ import annotations

import pytest

from dbprint.adapters.dialect import Vendor
from dbprint.adapters.sql_layout import select_from
from tests.adapters._dialects import STATS_MODULES, foreign_fragments


@pytest.mark.parametrize(
    "vendor",
    ["postgres", "duckdb", "mysql", "snowflake", "bigquery", "redshift", "databricks"],
)
def test_the_binary_hex_read_speaks_its_own_dialect(vendor: Vendor) -> None:
    rendering = STATS_MODULES[vendor].render_binary
    statement = select_from([f"{rendering('src.tag')} AS v"], "src_table src")

    assert foreign_fragments(statement, vendor) == []
