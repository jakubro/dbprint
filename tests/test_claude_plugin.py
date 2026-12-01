"""The Claude Code plugin pins the release the registry entry pins."""

from __future__ import annotations

import json

import dbprint
from tests._scripts import REPO_ROOT


PLUGIN = json.loads((REPO_ROOT / "plugin" / ".claude-plugin/plugin.json").read_text())
SERVER = json.loads((REPO_ROOT / "server.json").read_text())


def test_the_plugin_pins_the_release_server_json_pins() -> None:
    server_pin = next(
        argument["value"]
        for argument in SERVER["packages"][0]["runtimeArguments"]
        if argument["name"] == "--with"
    )
    arguments = PLUGIN["mcpServers"]["dbprint"]["args"]

    assert (
        arguments[arguments.index("--with") + 1]
        == server_pin
        == f"dbprint[mcp]=={dbprint.__version__}"
    )
    assert PLUGIN["version"] == SERVER["version"] == dbprint.__version__
