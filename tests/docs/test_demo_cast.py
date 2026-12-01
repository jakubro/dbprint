"""The landing page's recording must be what the CLI emits, and must stay replayable.

`site/public/demo.cast` is a golden over `scripts/gen_demo_cast.py`, as the reference example is.
"""

from __future__ import annotations

import json
from typing import Any

from tests._scripts import REPO_ROOT, load_script
from tests.conftest import PostgresCluster


CAST = REPO_ROOT / "site/public/demo.cast"


def _frames() -> list[list[Any]]:
    return [json.loads(line) for line in CAST.read_text().splitlines()[1:]]


class TestTheFileIsAValidRecording:
    def test_every_frame_is_an_output_event_in_time_order(self) -> None:
        frames = _frames()
        times = [frame[0] for frame in frames]

        assert frames, "the recording carries no frames"
        assert all(frame[1] == "o" for frame in frames)
        assert times == sorted(times)


class TestGeneratorAgreement:
    """The committed recording must be what a real run emits, byte for byte."""

    def test_regenerating_reproduces_the_committed_cast(
        self,
        postgres_cluster: PostgresCluster,
    ) -> None:
        generator = load_script("gen_demo_cast")
        credentials = {
            "host": "127.0.0.1",
            "port": str(postgres_cluster.port),
            "database": generator.DATABASE,
            "user": postgres_cluster.superuser,
            "password": "postgres",
        }
        generator.support.create_database(credentials)

        assert generator.build_cast(credentials) == CAST.read_text(), (
            "the committed recording is not what the CLI emits; run `just demo`"
        )
