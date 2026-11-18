"""Progress rendering for `dbprint generate` - streaming through the CLI end-to-end, live
against a forced terminal on its observable contract rather than pixels.
"""

from __future__ import annotations

import logging
import re
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner
from rich.console import Console

from dbprint.adapters import (
    MockAdapter,
    MockTable,
    trace_context,
)
from dbprint.cli.main import main
from dbprint.cli.rendering.progress import (
    ConnectionSummary,
    LiveProgressRenderer,
    StreamingProgressRenderer,
    build_progress_renderer,
)
from dbprint.engine import DiffSummary, GenerateResult, ProgressEvent, SummaryCounts, TableResult
from dbprint.engine.result import ProgressPhase, ProgressStatus
from tests._cli import AUTO_PROJECT_YAML, credential_env, patch_registry
from tests._prints import uuid_id_table


_BAR_RE = re.compile(r"(?P<label>.+?)  \[[#-]*\]  (?P<index>\d+)/(?P<total>\d+)  ")


_ZERO_DIFF = DiffSummary(
    tables_added=0,
    tables_removed=0,
    tables_modified=0,
    columns_added=0,
    columns_removed=0,
    columns_type_changed=0,
    columns_nullable_changed=0,
    columns_default_changed=0,
    statistics_drifted=0,
    relationships_changed=0,
    indexes_changed=0,
    comments_changed=0,
    unchanged_tables=0,
    unevaluated_tables=0,
)


def _result(
    connection: str,
    *,
    ok: int,
    failed: int,
    skipped: int,
    elapsed_ms: int,
    tables: tuple[TableResult, ...] = (),
) -> GenerateResult:
    return GenerateResult(
        connection_name=connection,
        tables=tables,
        summary=SummaryCounts(ok=ok, skipped=skipped, failed=failed),
        diff_summary=_ZERO_DIFF,
        elapsed_ms=elapsed_ms,
        exit_code=0,
    )


def _event(
    phase: ProgressPhase,
    status: ProgressStatus,
    *,
    fqn: str | None = None,
    column: str | None = None,
    column_index: int | None = None,
    column_total: int | None = None,
    elapsed_ms: int | None = None,
    row_count: int | None = None,
    error: str | None = None,
    reason: str | None = None,
) -> ProgressEvent:
    return ProgressEvent(
        connection="acme",
        phase=phase,
        status=status,
        index=1,
        total=1,
        fqn=fqn,
        column=column,
        column_index=column_index,
        column_total=column_total,
        elapsed_ms=elapsed_ms,
        row_count=row_count,
        error=error,
        reason=reason,
    )


def _terminal_event(
    phase: ProgressPhase,
    status: ProgressStatus,
    index: int,
    total: int,
    elapsed_ms: int | None,
) -> ProgressEvent:
    return ProgressEvent(
        connection="acme",
        phase=phase,
        status=status,
        index=index,
        total=total,
        fqn=f"s.t{index}",
        elapsed_ms=elapsed_ms,
    )


class TestStreamingRenderer:
    def test_start_then_terminal_lines_no_phase_noise(self) -> None:
        buf = StringIO()

        with StreamingProgressRenderer(buf) as r:
            r.on_event(_event("extract", "start", fqn="s.t"))
            r.on_event(
                _event(
                    "statistics",
                    "start",
                    fqn="s.t",
                    column="id",
                    column_index=1,
                    column_total=1,
                ),
            )
            r.on_event(_event("write", "done", fqn="s.t", elapsed_ms=1500, row_count=4106))
            r.on_event(_event("extract", "failed", fqn="s.u", error="boom"))

        lines = buf.getvalue().splitlines()

        assert "acme\ts.t\tstart" in lines
        assert any(line.startswith("acme\ts.t\tok\t") for line in lines)
        assert "acme\ts.u\tfailed\tboom" in lines
        assert not any("statistics" in line for line in lines)

    def test_a_skip_line_carries_its_reason_as_a_fourth_field(self) -> None:
        buf = StringIO()

        with StreamingProgressRenderer(buf) as r:
            r.on_event(_event("extract", "skipped", fqn="s.t", reason="fresh (2 of 7 days)"))
            r.on_event(_event("extract", "skipped", fqn="s.u"))

        assert buf.getvalue().splitlines() == [
            "acme\ts.t\tskipped\tfresh (2 of 7 days)",
            "acme\ts.u\tskipped",
        ]

    def test_finalizing_events_emit_nothing(self) -> None:
        buf = StringIO()

        with StreamingProgressRenderer(buf) as r:
            r.on_event(_event("finalizing", "start", fqn=None))
            r.on_event(_event("finalizing", "done", fqn=None))

        assert buf.getvalue() == ""

    def test_summary_line_carries_counts_and_a_unified_duration(self) -> None:
        """94500ms is over a minute - the connection summary shares `tree.duration_text` with
        every other elapsed time a user sees, not its own bare-millisecond format.
        """

        buf = StringIO()
        StreamingProgressRenderer(buf).connection_summary(
            _result("acme", ok=149, failed=1, skipped=0, elapsed_ms=94500),
        )

        assert buf.getvalue() == "acme\tsummary\t149 ok / 1 failed / 0 skipped\t1m 34s\n"

    def test_prepass_bracket_phases_reach_the_piped_stream(self) -> None:
        buf = StringIO()

        with StreamingProgressRenderer(buf) as r:
            r.on_event(_event("connecting", "start"))
            r.on_event(_event("connecting", "done"))
            r.on_event(_event("listing", "start"))
            r.on_event(_event("listing", "done"))
            r.on_event(ProgressEvent(connection="acme", phase="inventory", status="start", total=1))
            r.on_event(ProgressEvent(connection="acme", phase="inventory", status="done", total=1))

        lines = buf.getvalue().splitlines()

        assert "acme\tconnecting\tstart" in lines
        assert "acme\tconnecting\tdone" in lines
        assert "acme\tlisting\tstart" in lines
        assert "acme\tlisting\tdone" in lines
        assert "acme\tinventory\tstart" in lines
        assert "acme\tinventory\tdone" in lines

    def test_inventory_collapses_to_one_schema_line_not_one_per_object(self) -> None:
        buf = StringIO()

        with StreamingProgressRenderer(buf) as r:
            for event in _two_schema_inventory():
                r.on_event(event)

        lines = buf.getvalue().splitlines()
        schema_lines = [line for line in lines if "\tinventory\tschema\t" in line]

        assert len(schema_lines) == 2  # one per schema, not one of the three ticks
        seedbank_line = next(line for line in schema_lines if "\tseedbank\t" in line)
        fieldwork_line = next(line for line in schema_lines if "\tfieldwork\t" in line)
        assert "2 objects" in seedbank_line
        assert "1 objects" in fieldwork_line

    def test_sketch_pass_emits_one_line_per_table_not_per_column(self) -> None:
        buf = StringIO()

        with StreamingProgressRenderer(buf) as r:
            r.on_event(ProgressEvent(connection="acme", phase="sketch", status="start", total=1))
            r.on_event(
                ProgressEvent(
                    connection="acme",
                    phase="sketch",
                    status="start",
                    index=1,
                    total=1,
                    fqn="s.t",
                ),
            )
            r.on_event(
                ProgressEvent(
                    connection="acme",
                    phase="sketch",
                    status="start",
                    index=1,
                    total=1,
                    fqn="s.t",
                    column="id",
                    column_index=1,
                    column_total=1,
                ),
            )
            r.on_event(
                ProgressEvent(
                    connection="acme",
                    phase="sketch",
                    status="done",
                    index=1,
                    total=1,
                    fqn="s.t",
                    elapsed_ms=1500,
                ),
            )

        lines = buf.getvalue().splitlines()

        assert "acme\ts.t\tsketched\t1.5s" in lines
        assert not any("id" in line for line in lines)  # the column tick stays silent

    def test_sketch_table_failure_reaches_the_piped_stream(self) -> None:
        buf = StringIO()

        with StreamingProgressRenderer(buf) as r:
            r.on_event(
                ProgressEvent(
                    connection="acme",
                    phase="sketch",
                    status="failed",
                    index=1,
                    total=1,
                    fqn="s.t",
                    error="boom",
                ),
            )

        assert buf.getvalue() == "acme\ts.t\tsketch_failed\tboom\n"


class TestLiveRenderer:
    def test_skipped_and_failed_leaves_are_distinguishable_without_color(self) -> None:
        buf = StringIO()
        console = Console(file=buf, force_terminal=True, width=80, color_system=None)

        with LiveProgressRenderer(console) as r:
            r.on_event(_event("extract", "skipped", fqn="fixture.fresh"))
            r.on_event(_event("extract", "failed", fqn="fixture.broken", error="boom detail"))

        out = buf.getvalue()

        assert "(skipped)" in out
        assert "boom detail" in out

    def test_prepass_advances_the_catalogue_bar_then_hands_it_to_profiling(self) -> None:
        buf = StringIO()
        console = Console(file=buf, force_terminal=True, width=80, color_system=None)

        with LiveProgressRenderer(console) as r:
            r.on_event(_event("connecting", "start"))
            r.on_event(_event("connecting", "done"))
            r.on_event(_event("listing", "start"))
            r.on_event(ProgressEvent(connection="acme", phase="listing", status="done", total=40))
            r.on_event(
                ProgressEvent(connection="acme", phase="inventory", status="start", total=40),
            )
            assert _bar(r)[0] == "Cataloguing"
            assert _bar(r)[1] == 0
            assert _bar(r)[2] == 40

            r.on_event(
                ProgressEvent(
                    connection="acme",
                    phase="inventory",
                    status="start",
                    index=7,
                    total=40,
                    fqn="seedbank.accession",
                ),
            )
            assert _bar(r)[1] == 7
            assert _bar(r)[2] == 40
            assert "seedbank" in r._inflight_line().plain

            r.on_event(
                ProgressEvent(connection="acme", phase="inventory", status="done", total=40),
            )

            # The label change is what marks the new pass - an index restart alone reads
            # exactly like a crash and retry.
            r.on_event(_event("extract", "start", fqn="s.t"))
            assert _bar(r)[0] == "Profiling"
            assert _bar(r)[1] == 1
            assert list(r._inflight) == ["s.t"]

    def test_sketch_pass_takes_the_bar_and_banners_the_scrollback(self) -> None:
        buf = StringIO()
        console = Console(file=buf, force_terminal=True, width=80, color_system=None)

        with LiveProgressRenderer(console) as r:
            r.on_event(
                _event("write", "done", fqn="seedbank.accession", elapsed_ms=10, row_count=1),
            )
            assert _bar(r)[0] == "Profiling"

            r.on_event(
                ProgressEvent(connection="acme", phase="sketch", status="start", total=1),
            )
            assert _bar(r)[0] == "Sketching"
            assert _bar(r)[1] == 0
            assert _bar(r)[2] == 1

            r.on_event(
                ProgressEvent(
                    connection="acme",
                    phase="sketch",
                    status="start",
                    index=1,
                    total=1,
                    fqn="seedbank.accession",
                ),
            )
            r.on_event(
                ProgressEvent(
                    connection="acme",
                    phase="sketch",
                    status="start",
                    index=1,
                    total=1,
                    fqn="seedbank.accession",
                    column="id",
                    column_index=1,
                    column_total=2,
                ),
            )
            # No "sketch" prefix - it would restate the bar label, which already says Sketching.
            line = r._inflight["seedbank.accession"]
            assert "sketch" not in line
            assert "1/2" in line
            assert "id" in line

            r.on_event(
                ProgressEvent(
                    connection="acme",
                    phase="sketch",
                    status="done",
                    index=1,
                    total=1,
                    fqn="seedbank.accession",
                    elapsed_ms=500,
                ),
            )

        out = buf.getvalue()

        assert "Sketching" in out  # the section banner
        # `_printed_path` resets when the sketch pass starts, so the schema header the
        # Profiling row already printed comes back a second time for the Sketching row.
        assert out.count("seedbank") == 2
        assert out.count("accession") == 2
        # Sketch reads no table rows - a borrowed `- rows` would claim a measurement this
        # phase never took, so the assertion scopes to the Sketching section's own leaf.
        assert "- rows" not in out.rsplit("Sketching", 1)[-1]

    def test_bar_label_never_names_a_phase_that_has_not_begun(self) -> None:
        """The bar reads Connecting, then Listing objects, then Cataloguing - never a guess."""

        buf = StringIO()
        console = Console(file=buf, force_terminal=True, width=80, color_system=None)

        with LiveProgressRenderer(console) as r:
            r.on_event(ProgressEvent(connection="acme", phase="connecting", status="start"))
            assert _bar(r)[0] == "Connecting"

            r.on_event(ProgressEvent(connection="acme", phase="connecting", status="done"))
            r.on_event(ProgressEvent(connection="acme", phase="listing", status="start"))
            assert _bar(r)[0] == "Listing objects"

            r.on_event(ProgressEvent(connection="acme", phase="listing", status="done"))
            r.on_event(
                ProgressEvent(connection="acme", phase="inventory", status="start", total=1),
            )
            assert _bar(r)[0] == "Cataloguing"

            r.on_event(
                _event("write", "done", fqn="seedbank.accession", elapsed_ms=10, row_count=1),
            )
            assert _bar(r)[0] == "Profiling"
            r.finish()

    def test_summary_lists_failed_tables(self) -> None:
        buf = StringIO()
        console = Console(file=buf, force_terminal=True, width=80, color_system=None)
        failed = TableResult(fqn="s.audit", status="failed", error="boom", elapsed_ms=10)
        LiveProgressRenderer(console).connection_summary(
            _result("acme", ok=1, failed=1, skipped=0, elapsed_ms=100, tables=(failed,)),
        )

        out = buf.getvalue()

        assert "acme" in out
        assert "failed: s.audit" in out
        # The cause belongs to the grouped report, not repeated per failed table.
        assert "boom" not in out

    def test_finish_on_a_run_with_failures_reads_completed_with_failures(self) -> None:
        buf = StringIO()
        console = Console(file=buf, force_terminal=True, width=80, color_system=None)
        failed = TableResult(fqn="s.bad", status="failed", error="boom", elapsed_ms=10)

        with LiveProgressRenderer(console) as r:
            r.connection_summary(
                _result("acme", ok=0, failed=1, skipped=0, elapsed_ms=10, tables=(failed,)),
            )
            r.finish()

        assert "Completed with failures" in buf.getvalue()

    def test_finish_treats_a_connection_that_never_reached_a_table_as_failed(self) -> None:
        """`summary.failed` is 0 for a connection error - `error` is the only signal."""

        buf = StringIO()
        console = Console(file=buf, force_terminal=True, width=80, color_system=None)

        with LiveProgressRenderer(console) as r:
            r.connection_summary(
                ConnectionSummary(
                    connection_name="acme",
                    summary=SummaryCounts(ok=0, failed=0, skipped=0),
                    elapsed_ms=5,
                    error="connection refused",
                ),
            )
            r.finish()

        assert "Completed with failures" in buf.getvalue()

    def test_no_in_flight_line_survives_into_the_final_frame(self) -> None:
        console = Console(file=StringIO(), force_terminal=True, width=80, color_system=None)

        with (
            patch.object(console, "print", wraps=console.print) as mock_print,
            LiveProgressRenderer(console) as r,
        ):
            r.on_event(_event("extract", "start", fqn="s.t"))
            r.finish()

        final = str(mock_print.call_args_list[-1].args[0])

        assert "s.t" not in final
        assert "extract ddl" not in final
        assert "Completed" in final


class TestETA:
    """The bar's remaining-time estimate, accumulated per segment as a running mean."""

    def test_eta_is_remaining_times_the_observed_mean(self) -> None:
        console = Console(file=StringIO(), force_terminal=True, width=80, color_system=None)

        with LiveProgressRenderer(console) as r:
            for i in range(1, 21):
                r.on_event(_terminal_event("write", "done", i, 100, 5000))

            # 80 tables remain at an observed mean of 5s each; shown to within one 30s step.
            assert abs(_shown_seconds(r) - 400) <= 30

    def test_a_run_of_skips_does_not_collapse_the_estimate(self) -> None:
        """The ETA estimate is not dominated by the most recent (all-skip) run."""

        console = Console(file=StringIO(), force_terminal=True, width=80, color_system=None)

        with LiveProgressRenderer(console) as r:
            for i in range(1, 21):
                r.on_event(_terminal_event("write", "done", i, 100, 5000))

            for i in range(21, 71):
                r.on_event(_terminal_event("extract", "skipped", i, 100, 10))

            assert _shown_seconds(r) > 20

    def test_a_connections_own_start_resets_the_accumulator(self) -> None:
        """One renderer serves every connection in sequence - a prior connection's sketch-sized
        durations must not poison the next connection's first Profiling estimate.
        """

        console = Console(file=StringIO(), force_terminal=True, width=80, color_system=None)

        with LiveProgressRenderer(console) as r:
            # A sketch-sized duration, as the prior connection's Sketching pass would leave.
            r.on_event(_terminal_event("sketch", "done", 1, 1, 50_000))
            assert _eta(r) is not None

            r.on_event(ProgressEvent(connection="second", phase="connecting", status="start"))
            assert _eta(r) is None

            # 59 tables left at the new connection's own 1s each; the 50s sample would read ~25x.
            r.on_event(_terminal_event("write", "done", 1, 60, 1_000))

            assert abs(_shown_seconds(r) - 59) <= 5


class TestBarPosition:
    """The bar's `index/total` is where the run is - a bracket event must not overwrite it
    with a position the run never occupied.
    """

    def test_finalizing_does_not_overwrite_the_last_real_phases_counters(self) -> None:
        console = Console(file=StringIO(), force_terminal=True, width=80, color_system=None)

        with LiveProgressRenderer(console) as r:
            for i in range(1, 6):
                r.on_event(_terminal_event("sketch", "done", i, 5, 10))

            assert _bar(r)[1] == 5
            assert _bar(r)[2] == 5

            r.on_event(
                ProgressEvent(connection="acme", phase="finalizing", status="start", total=8),
            )
            assert _bar(r)[1] == 5
            assert _bar(r)[2] == 5

            r.on_event(ProgressEvent(connection="acme", phase="finalizing", status="done", total=8))
            assert _bar(r)[1] == 5
            assert _bar(r)[2] == 5


class TestEtaDisplay:
    """The rendered ETA is quantised and held behind a deadband - `_eta_seconds` is untouched."""

    def test_a_real_slowdown_moves_the_rendered_bar_within_one_tick(self) -> None:
        console = Console(file=StringIO(), force_terminal=True, width=80, color_system=None)

        with LiveProgressRenderer(console) as r:
            for i in range(1, 21):
                r.on_event(_terminal_event("write", "done", i, 100, 100))

            before = r._bar_line().plain

            r.on_event(_terminal_event("write", "done", 21, 100, 100_000))
            after = r._bar_line().plain

        assert before != after


class TestFinalFrameSpansTheRun:
    """`finish()`'s persistent frame after multiple connections - the whole run, not the last."""

    def test_two_connections_final_frame_sums_both(self) -> None:
        console = Console(file=StringIO(), force_terminal=True, width=80, color_system=None)

        with (
            patch.object(console, "print", wraps=console.print) as mock_print,
            LiveProgressRenderer(console) as r,
        ):
            for i in (1, 2):
                r.on_event(_terminal_event("write", "done", i, 2, 10))

            r.connection_summary(_result("primary", ok=2, failed=0, skipped=0, elapsed_ms=20))

            for i in (1, 2, 3):
                r.on_event(
                    ProgressEvent(
                        connection="secondary",
                        phase="write",
                        status="done",
                        index=i,
                        total=3,
                        fqn=f"s.t{i}",
                        elapsed_ms=10,
                    ),
                )

            r.connection_summary(_result("secondary", ok=3, failed=0, skipped=0, elapsed_ms=30))
            r.finish()

        final = str(mock_print.call_args_list[-1].args[0])

        # 2 tables from `primary` + 3 from `secondary` - not `secondary`'s own 3/3.
        assert "5/5" in final


class TestLogRouting:
    """A warning prints under the table it describes, not ahead of it."""

    def test_table_scoped_warning_attaches_after_its_leaf(self) -> None:
        buf = StringIO()
        console = Console(file=buf, force_terminal=True, width=80, color_system=None)

        with LiveProgressRenderer(console) as r:
            r.on_event(_event("extract", "start", fqn="fixture.unsized"))
            r.log_record(
                "no row-count estimate for 'fixture.unsized'; "
                "rules carrying `min_rows` do not apply to it",
            )
            r.on_event(_event("extract", "skipped", fqn="fixture.unsized"))

        lines = [line for line in buf.getvalue().splitlines() if line.strip()]
        leaf_index = next(
            i for i, line in enumerate(lines) if "unsized" in line and "skipped" in line
        )

        assert leaf_index + 1 < len(lines)
        note = lines[leaf_index + 1]
        assert "no row-count estimate" in note
        # The leaf line above it already carries the fqn - redundant here.
        assert "fixture.unsized" not in note
        assert "rules carrying" in note

    def test_pre_pass_warning_holds_until_the_connection_summary(self) -> None:
        buf = StringIO()
        console = Console(file=buf, force_terminal=True, width=80, color_system=None)

        with LiveProgressRenderer(console) as r:
            r.on_event(_event("inventory", "start"))  # no table in flight
            r.log_record("catalog pre-pass introspect_columns failed for 'public.ghost': boom")
            r.connection_summary(_result("acme", ok=0, failed=0, skipped=0, elapsed_ms=5))

        out = buf.getvalue()

        assert "introspect_columns failed" in out
        # Held warnings are not table-scoped, so the fqn is not stripped.
        assert "public.ghost" in out
        assert out.index("acme") < out.index("introspect_columns failed")

    def test_streaming_renderer_writes_the_line_with_no_tree(
        self,
        capsys: pytest.CaptureFixture,
    ) -> None:
        with StreamingProgressRenderer(StringIO()) as r:
            r.log_record("no row-count estimate for 'public.t'; rules do not apply")

        captured = capsys.readouterr()

        assert captured.out == ""
        assert "no row-count estimate" in captured.err


class TestRendererSelection:
    def test_no_tui_selects_streaming(self) -> None:
        renderer = build_progress_renderer(live=False, console=Console(), out=StringIO())

        assert isinstance(renderer, StreamingProgressRenderer)

    def test_live_on_non_terminal_degrades_to_streaming(self) -> None:
        console = Console(file=StringIO())
        renderer = build_progress_renderer(live=True, console=console, out=StringIO())

        assert isinstance(renderer, StreamingProgressRenderer)

    def test_live_on_terminal_selects_live(self) -> None:
        console = Console(file=StringIO(), force_terminal=True, width=80)
        renderer = build_progress_renderer(live=True, console=console, out=StringIO())

        assert isinstance(renderer, LiveProgressRenderer)


class _MockPostgresAdapter(MockAdapter):
    REQUIRED_KEYS = ("host", "port", "database", "user", "password")

    def __init__(self, _credentials: dict[str, str], **_options: object) -> None:
        super().__init__(_two_table_fixture())


class _StatisticsFailAdapter(MockAdapter):
    REQUIRED_KEYS = ("host", "port", "database", "user", "password")

    def __init__(self, _credentials: dict[str, str], **_options: object) -> None:
        super().__init__({"public.a": uuid_id_table("public.a")})

    def compute_column_statistics(self, fqn: str, *args: object, **kwargs: object):
        raise RuntimeError("boom")


def _two_table_fixture() -> dict[str, MockTable]:
    return {"public.a": uuid_id_table("public.a"), "public.b": uuid_id_table("public.b")}


class TestProgressIsOnStderr:
    """`generate`'s progress is on stderr, matching `check` and `diff` - stdout carries no
    payload of its own.
    """

    def test_progress_lines_are_on_stderr_not_stdout(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        (tmp_path / ".dbprint.yaml").write_text(AUTO_PROJECT_YAML)
        monkeypatch.chdir(tmp_path)

        for k, v in credential_env().items():
            monkeypatch.setenv(k, v)

        with patch_registry({"postgres": _MockPostgresAdapter}):
            result = CliRunner().invoke(main, ["generate", "--no-tui"])

        assert result.stdout == ""
        assert "public.a\tstart" in result.stderr
        assert "public.a\tok" in result.stderr

    def test_a_refused_tui_names_stderr(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        (tmp_path / ".dbprint.yaml").write_text(AUTO_PROJECT_YAML)
        monkeypatch.chdir(tmp_path)

        for k, v in credential_env().items():
            monkeypatch.setenv(k, v)

        with patch_registry({"postgres": _MockPostgresAdapter}):
            result = CliRunner().invoke(main, ["generate", "--tui"])

        assert "warning: --tui requested but stderr does not support the live view" in (
            result.stderr
        )


class TestRefusedTuiIsStated:
    """A dumb or too-short terminal refuses `--tui` too, not just an outright non-terminal -
    both routes downgrade through the same `supports_live` check.
    """

    def test_a_dumb_terminal_states_the_downgrade(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        (tmp_path / ".dbprint.yaml").write_text(AUTO_PROJECT_YAML)
        monkeypatch.chdir(tmp_path)

        for k, v in credential_env().items():
            monkeypatch.setenv(k, v)

        # `TTY_COMPATIBLE=1` makes Rich report a real terminal without a pty; `TERM=dumb` then
        # makes it a dumb one, which `is_terminal` alone does not distinguish.
        monkeypatch.setenv("TTY_COMPATIBLE", "1")
        monkeypatch.setenv("TERM", "dumb")

        with patch_registry({"postgres": _MockPostgresAdapter}):
            result = CliRunner().invoke(main, ["generate", "--tui"])

        assert "warning: --tui requested but stderr does not support the live view" in (
            result.stderr
        )


class TestPipedStreamingThroughCli:
    def test_start_lines_stream_before_summary(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        (tmp_path / ".dbprint.yaml").write_text(AUTO_PROJECT_YAML)
        monkeypatch.chdir(tmp_path)

        for k, v in credential_env().items():
            monkeypatch.setenv(k, v)

        runner = CliRunner()

        with patch_registry({"postgres": _MockPostgresAdapter}):
            result = runner.invoke(main, ["generate", "--no-tui"])

        out = result.output

        assert "public.a\tstart" in out
        assert "public.a\tok" in out
        assert out.index("start") < out.index("summary")

    def test_failure_block_still_reaches_piped_output(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Deferring stderr writes for the live renderer must not touch the streaming path."""

        (tmp_path / ".dbprint.yaml").write_text(AUTO_PROJECT_YAML)
        monkeypatch.chdir(tmp_path)

        for k, v in credential_env().items():
            monkeypatch.setenv(k, v)

        runner = CliRunner()

        with patch_registry({"postgres": _StatisticsFailAdapter}):
            result = runner.invoke(main, ["generate", "--no-tui"])

        assert "1 table failed: RuntimeError: boom" in result.output


class TestQuiet:
    """`-q`/`--quiet` silences generate's stderr progress; stdout carries no payload of its own."""

    @staticmethod
    def _invoke(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, *args: str):
        # A fresh project per call - two invocations sharing one tree would have the second
        # see the first's committed prints and skip re-profiling on freshness, not on quiet.
        project_root = tmp_path / name
        project_root.mkdir()
        (project_root / ".dbprint.yaml").write_text(AUTO_PROJECT_YAML)
        monkeypatch.chdir(project_root)

        for k, v in credential_env().items():
            monkeypatch.setenv(k, v)

        with patch_registry({"postgres": _MockPostgresAdapter}):
            return CliRunner().invoke(main, ["generate", *args])

    @pytest.mark.parametrize("flag", ["--quiet", "-q"])
    def test_quiet_leaves_both_streams_empty(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        flag: str,
    ) -> None:
        result = self._invoke(tmp_path, monkeypatch, "a", "--no-tui", flag)

        assert result.stdout == ""
        assert result.stderr == ""

    def test_exit_code_is_unaffected(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        loud = self._invoke(tmp_path, monkeypatch, "loud", "--no-tui")
        quiet = self._invoke(tmp_path, monkeypatch, "quiet", "--no-tui", "--quiet")

        assert quiet.exit_code == loud.exit_code

    def test_quiet_with_tui_prints_no_refusal_warning(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        result = self._invoke(tmp_path, monkeypatch, "a", "--quiet", "--tui")

        assert "does not support the live view" not in result.stderr

    def test_a_failure_still_reaches_stderr_under_quiet(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        (tmp_path / ".dbprint.yaml").write_text(AUTO_PROJECT_YAML)
        monkeypatch.chdir(tmp_path)

        for k, v in credential_env().items():
            monkeypatch.setenv(k, v)

        with patch_registry({"postgres": _StatisticsFailAdapter}):
            result = CliRunner().invoke(main, ["generate", "--no-tui", "--quiet"])

        assert result.stdout == ""
        assert "1 table failed: RuntimeError: boom" in result.stderr


class _WarnsOnConnect(_MockPostgresAdapter):
    """Logs one warning before any table is in flight, so the renderer has to hold it."""

    def connect(self) -> None:
        logging.getLogger("dbprint.adapters.mock").warning("held before any table")
        super().connect()


class TestFlushWarningsCalledPerConnection:
    def test_a_held_warning_prints_before_the_next_connections_summary(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        second = "  secondary:\n    adapter: postgres\n    auto: true\n    output: prints\n"
        (tmp_path / ".dbprint.yaml").write_text(AUTO_PROJECT_YAML + second)
        monkeypatch.chdir(tmp_path)

        for k, v in credential_env().items():
            monkeypatch.setenv(k, v)
            monkeypatch.setenv(k.replace("PRIMARY", "SECONDARY"), v)

        buf = StringIO()
        console = Console(file=buf, force_terminal=True, width=120, color_system=None)
        monkeypatch.setattr(
            "dbprint.cli.commands.generate.build_progress_renderer",
            lambda **kwargs: LiveProgressRenderer(console),
        )

        with patch_registry({"postgres": _WarnsOnConnect}):
            CliRunner().invoke(main, ["generate"])

        out = buf.getvalue()
        first = out.index("held before any table")

        assert out.count("held before any table") == 2
        assert out.index("primary  -  ") < first < out.index("secondary  -  ")


class TestSeveralTablesInFlight:
    """A parallel connection: one footer line per table, a bar that never runs backwards."""

    def _started(self, r: LiveProgressRenderer, *fqns: str) -> None:
        for fqn in fqns:
            r.on_event(_event("extract", "start", fqn=fqn))

    def test_each_table_in_flight_has_its_own_footer_line(self) -> None:
        console = Console(file=StringIO(), force_terminal=True, width=80, height=20)

        with LiveProgressRenderer(console) as r:
            self._started(r, "s.a", "s.b", "s.c")
            r.on_event(
                _event(
                    "statistics",
                    "start",
                    fqn="s.b",
                    column="x",
                    column_index=1,
                    column_total=4,
                ),
            )
            footer = [str(line) for line in r._footer().renderables[1:]]

        assert footer == [
            "  s.a   extract ddl",
            "  s.b   statistics  column 1/4 (x)",
            "  s.c   extract ddl",
        ]

    def test_the_bar_counts_finished_and_running_tables_whatever_order_they_end_in(self) -> None:
        console = Console(file=StringIO(), force_terminal=True, width=80, height=20)
        positions = []

        with LiveProgressRenderer(console) as r:
            self._started(r, "s.a", "s.b", "s.c")
            positions.append(_bar(r)[1])

            for fqn in ("s.c", "s.a"):
                r.on_event(_event("write", "done", fqn=fqn, elapsed_ms=1))
                positions.append(_bar(r)[1])

            self._started(r, "s.d")
            positions.append(_bar(r)[1])

        assert positions == [3, 3, 3, 4]

    def test_a_warning_attaches_to_the_table_whose_thread_raised_it(self) -> None:
        buf = StringIO()
        console = Console(file=buf, force_terminal=True, width=80, color_system=None)

        with LiveProgressRenderer(console) as r:
            self._started(r, "s.a", "s.b")
            token = trace_context.fqn.set("s.b")

            try:
                r.log_record("compute_null_patterns failed for 's.b': boom")
            finally:
                trace_context.fqn.reset(token)

            r.on_event(_event("write", "done", fqn="s.a", elapsed_ms=1))
            r.on_event(_event("write", "done", fqn="s.b", elapsed_ms=1))

        lines = [line for line in buf.getvalue().splitlines() if line.strip()]
        note = next(i for i, line in enumerate(lines) if "boom" in line)

        assert lines[note - 1].split()[1] == "b"
        assert lines[note - 2].split()[1] == "a"
        assert "for 's.b'" not in lines[note]


def _bar(renderer: LiveProgressRenderer) -> tuple[str, int, int]:
    """The bar line's label and `index/total`, read off the text a terminal shows."""

    match = _BAR_RE.match(renderer._bar_line().plain)
    assert match is not None, renderer._bar_line().plain

    return match["label"], int(match["index"]), int(match["total"])


def _shown_seconds(renderer: LiveProgressRenderer) -> float:
    shown = _eta(renderer)
    assert shown is not None

    return shown


def _eta(renderer: LiveProgressRenderer) -> float | None:
    """The bar's shown ETA in seconds, or None where it reads `--:--`."""

    shown = renderer._bar_line().plain.rsplit("ETA ", 1)[1]

    if shown == "--:--":
        return None

    hours, minutes, seconds = (int(part) for part in shown.split(":"))

    return hours * 3600 + minutes * 60 + seconds


def _two_schema_inventory() -> list[ProgressEvent]:
    """Inventory ticks for `seedbank.a`, `seedbank.b` then `fieldwork.c`.

    `seedbank` closes on `fieldwork`'s first tick, one object late; `fieldwork` closes on "done".
    """

    ticks = [
        ProgressEvent(
            connection="acme",
            phase="inventory",
            status="start",
            index=i,
            total=3,
            fqn=fqn,
        )
        for i, fqn in enumerate(("seedbank.a", "seedbank.b", "fieldwork.c"), start=1)
    ]

    return [
        ProgressEvent(connection="acme", phase="inventory", status="start", total=3),
        *ticks,
        ProgressEvent(connection="acme", phase="inventory", status="done", total=3),
    ]
