"""Register the suite's Hypothesis profiles and load `check`.

`check` is derandomized, so two runs of the gate give the same result. `local` searches wider and
keeps what it finds; `--hypothesis-profile=local` picks it. `mutate` is for mutmut, which runs the
suite several times in one process. Hypothesis' own state lives under /tmp, named for the project.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from hypothesis import HealthCheck, settings
from hypothesis.configuration import set_hypothesis_home_dir
from hypothesis.database import DirectoryBasedExampleDatabase


_PYPROJECT = tomllib.loads(
    (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8"),
)
_HOME = f"/tmp/.hypothesis-{_PYPROJECT['project']['name']}"

set_hypothesis_home_dir(_HOME)
settings.register_profile("check", derandomize=True, database=None, deadline=None)
settings.register_profile(
    "mutate",
    parent=settings.get_profile("check"),
    suppress_health_check=[HealthCheck.differing_executors],
)
settings.register_profile(
    "local",
    max_examples=2000,
    deadline=None,
    database=DirectoryBasedExampleDatabase(f"{_HOME}/examples"),
)
settings.load_profile("check")
