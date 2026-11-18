"""Every surface that lists tables or rejects a table name says which ones the last run could not
profile (SPEC 2.5), over one print holding a never-profiled and a carried failed table.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from click.testing import CliRunner, Result

from dbprint.adapters import MockAdapter, MockTable
from dbprint.cli.main import main
from dbprint.docs import web
from dbprint.engine import Engine, GenerateRequest
from dbprint.mcp import ServedConnections, dispatch
from dbprint.mcp import resources as mcp_resources
from dbprint.mcp.errors import McpError
from tests._curator import conn_config, curator_fixture
from tests._failing import Failing


NEVER = "public.extra"
CARRIED = "public.herbarium"

_PROJECT_YAML = """\
connections:
  primary:
    adapter: postgres
    output: prints
    profile:
      freshness:
        max_age_days: 7
"""


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("failed_tables")
    fixture = curator_fixture()
    conn = conn_config(root / "prints")
    Engine(MockAdapter(fixture), conn, root).generate()

    extra = replace(fixture[CARRIED], namespace_path=("public", "extra"))
    with_extra = {**fixture, NEVER: extra}
    failing = _Both(with_extra)
    Engine(failing, conn, root).generate(GenerateRequest(force=True))
    (root / ".dbprint.yaml").write_text(_PROJECT_YAML)

    return root


class _Both(Failing):
    def __init__(self, fixture: dict[str, MockTable]) -> None:
        super().__init__(fixture, CARRIED, "extraction")

    def extract_ddl(self, fqn: str) -> str:
        if fqn == NEVER:
            raise RuntimeError("simulated extraction failure")

        return super().extract_ddl(fqn)


def _cli(project: Path, *args: str) -> tuple[int, str]:
    result = _run(project, *args)

    return result.exit_code, result.output


def _run(project: Path, *args: str) -> Result:
    old = Path.cwd()
    os.chdir(project)

    try:
        return CliRunner().invoke(main, list(args))
    finally:
        os.chdir(old)


def _state(project: Path) -> ServedConnections:
    conn = replace(conn_config(project / "prints"), name="primary")

    return ServedConnections(served={"primary": conn}, default="primary")


def _mcp_error(call: Callable[[], object]) -> str:
    with pytest.raises(McpError) as raised:
        call()

    return str(raised.value)


def test_offline_check_fails_the_run_naming_both(project: Path) -> None:
    result = _run(project, "check", "--format", "json")
    causes = {entry["subject"]: entry["cause"] for entry in json.loads(result.stdout)[0]["not_run"]}

    assert result.exit_code == 5
    assert NEVER in result.output and CARRIED in result.output
    assert set(causes) == {NEVER, CARRIED}


def test_list_names_both(project: Path) -> None:
    code, output = _cli(project, "list", "--format", "json")

    assert code == 0
    assert json.loads(output)[0]["failed_tables"] == [NEVER, CARRIED]


def test_context_refuses_the_never_profiled_one_by_its_cause(project: Path) -> None:
    code, output = _cli(project, "context", NEVER)

    assert code != 0
    assert NEVER in output
    assert "Did you mean" not in output


@pytest.mark.parametrize("selection", [("public.*",), ("--all",)], ids=["glob", "all"])
def test_context_over_many_tables_names_the_never_profiled_one(
    project: Path,
    selection: tuple[str, ...],
) -> None:
    code, output = _cli(project, "context", *selection)
    note = next(line for line in output.splitlines() if "not profiled by the last run" in line)

    assert code == 0
    assert NEVER in note
    assert CARRIED not in note


def test_mcp_get_manifest_filters_the_list_by_its_pattern(project: Path) -> None:
    herbarium = dispatch(_state(project), "get_manifest", {"pattern": "public.herb*"})
    curator = dispatch(_state(project), "get_manifest", {"pattern": "public.curator"})

    assert isinstance(herbarium, dict) and isinstance(curator, dict)
    assert herbarium["failed_tables"] == [CARRIED]
    assert "failed_tables" not in curator


def test_mcp_list_tables_names_both(project: Path) -> None:
    reply = dispatch(_state(project), "list_tables", {})

    assert isinstance(reply, dict)
    assert reply["failed_tables"] == [NEVER, CARRIED]


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("get_table_context", {"table": NEVER}),
        ("resolve_value", {"table": NEVER, "column": "id", "text": "x"}),
    ],
)
def test_an_mcp_tool_refuses_the_never_profiled_one_naming_it(
    project: Path,
    tool: str,
    arguments: dict[str, str],
) -> None:
    assert NEVER in _mcp_error(lambda: dispatch(_state(project), tool, arguments))


def test_an_mcp_resource_refuses_the_never_profiled_one_by_its_cause(project: Path) -> None:
    uri = "dbprint://primary/public/extra/statistics"

    assert NEVER in _mcp_error(lambda: mcp_resources.read(_state(project), uri))


def test_the_docs_site_names_both(project: Path) -> None:
    client = web.create_app(
        [replace(conn_config(project / "prints"), name="primary")],
    ).test_client()
    index = client.get("/").data.decode()
    listing = re.search(r"Not profiled by the last run.*?</p>", index, re.DOTALL)

    assert listing is not None
    assert NEVER in listing.group(0) and CARRIED in listing.group(0)
    assert client.get(f"/t/primary/{CARRIED}").status_code == 200
