"""MCP resource channel (`resources.read`): the file as committed, less what a person rejected.

The channel serves raw file text (MCP.md 6.1), so a read is asserted once against the file's bytes;
what it adds is withholding a rejected edge or inferred field, refusing a missing or outside entry.
"""

from __future__ import annotations

import pytest
import yaml

from dbprint.mcp import ServedConnections
from dbprint.mcp import errors as mcp_errors
from dbprint.mcp import resources as mcp_resources
from tests.fixtures.adversarial import (
    DECLARED_MISSING_KIND,
    DECLARED_MISSING_TABLE,
    NEVER_DECLARED_KIND,
    OUTSIDE_PRINT_SENTINEL,
    OUTSIDE_PRINT_TABLE,
    REJECTED_FIELD_COLUMN,
    REJECTED_FIELD_TABLE,
    SCOPED_TABLE,
    SEVERAL_EDGES_TABLE,
    VOID_VERDICT_NOTE,
    AdversarialPrint,
)


def _state(adversarial_print: AdversarialPrint) -> ServedConnections:
    return ServedConnections(
        served={adversarial_print.conn.name: adversarial_print.conn},
        default=adversarial_print.conn.name,
    )


def _read(adversarial_print: AdversarialPrint, table: str, kind: str) -> str:
    conn = adversarial_print.conn.name

    return mcp_resources.read(
        _state(adversarial_print),
        f"dbprint://{conn}/{table.replace('.', '/')}/{kind}",
    ).content


@pytest.mark.parametrize(
    ("kind", "filename"),
    [
        ("statistics", "statistics.yaml"),
        ("relationships", "relationships.yaml"),
        ("ddl", "ddl.sql"),
    ],
)
def test_a_resource_read_serves_the_file_as_committed(
    adversarial_print: AdversarialPrint,
    kind: str,
    filename: str,
) -> None:
    on_disk = adversarial_print.print_root / SCOPED_TABLE.replace(".", "/") / filename

    assert _read(adversarial_print, SCOPED_TABLE, kind) == on_disk.read_text(encoding="utf-8")


def test_declared_missing_artifact_reads_a_different_error_than_never_declared(
    adversarial_print: AdversarialPrint,
) -> None:
    with pytest.raises(mcp_errors.McpError) as declared_missing:
        _read(adversarial_print, DECLARED_MISSING_TABLE, DECLARED_MISSING_KIND)

    with pytest.raises(mcp_errors.McpError) as never_declared:
        _read(adversarial_print, DECLARED_MISSING_TABLE, NEVER_DECLARED_KIND)

    assert declared_missing.value.code != never_declared.value.code


@pytest.mark.parametrize("kind", ["ddl", "description"])
def test_an_entry_outside_the_print_reads_as_absent(
    adversarial_print: AdversarialPrint,
    kind: str,
) -> None:
    conn = adversarial_print.conn.name

    with pytest.raises(mcp_errors.McpError) as caught:
        mcp_resources.read(
            _state(adversarial_print),
            f"dbprint://{conn}/{OUTSIDE_PRINT_TABLE}/{kind}",
        )

    assert OUTSIDE_PRINT_SENTINEL not in caught.value.detail


def test_a_columns_edges_are_served_less_the_rejected_one(
    adversarial_print: AdversarialPrint,
) -> None:
    served = yaml.safe_load(_read(adversarial_print, SEVERAL_EDGES_TABLE, "relationships"))
    targets = [e["target_table"] for e in served["refers_to"]]

    assert sorted(targets) == ["public.cultivar", "public.wide_lookup"]
    assert VOID_VERDICT_NOTE not in yaml.safe_dump(served)


def test_a_rejected_inferred_field_is_left_out_and_the_rejection_is_served(
    adversarial_print: AdversarialPrint,
) -> None:
    statistics = yaml.safe_load(_read(adversarial_print, REJECTED_FIELD_TABLE, "statistics"))
    annotations = yaml.safe_load(
        _read(adversarial_print, REJECTED_FIELD_TABLE, "statistics_annotations"),
    )

    assert "candidate_key" not in (
        statistics["columns"][REJECTED_FIELD_COLUMN].get("inferred") or {}
    )
    assert annotations["columns"][REJECTED_FIELD_COLUMN]["rejected"] == ["candidate_key"]
