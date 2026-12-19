"""Tests for :mod:`gsim_tools.results` -- both real result formats, and running the simulator.

The CSV tests use the fixture traces the real ``general-simulator`` binary produced (see
``conftest.py``). The kernel-sidecar manifest tests build a result directory in exactly the
shape the schematic editor's own result writer produces, and skip when
``numpy``/``h5py`` are absent -- those are the optional ``sidecar`` extra, and the point of the
whole package layout is that everything else still works without them.
"""

from __future__ import annotations

import json
import math
import os
import pathlib
import shlex
import subprocess
import sys
from itertools import pairwise

import pytest
from conftest import FIXTURES, RUNS, fixture_text

from gsim_tools import logs, results

# ---------------------------------------------------------------------------
# general-simulator CSV
# ---------------------------------------------------------------------------


def test_read_csv_columns_and_time_base():
    trace = results.read_csv(fixture_text("sine.csv"))
    # Header from sine.cir's own run: t,V(a),I(VSIG),I(R1),SIG,SIGV -- the first column is time
    # and never becomes a signal. `I(R1)` appeared when the fixtures were regenerated on the
    # 0.20.1 engine: general-simulator#293 (in 0.19.0) made a run report the current through R, C,
    # diodes, switches and controlled sources, where before only sources had one. The netlist did
    # not change.
    assert trace.names == ["V(a)", "I(VSIG)", "I(R1)", "SIG", "SIGV"]
    assert "t" not in trace
    assert len(trace) == 2000
    assert len(trace["V(a)"]) == len(trace)
    assert trace.metadata["time_column"] == "t"
    assert trace.time[0] == pytest.approx(1e-4)
    assert trace.time[-1] == pytest.approx(0.2)


def test_samples_bridge_into_measure():
    trace = results.read_csv(fixture_text("sine.csv"))
    samples = trace.samples("V(a)")
    assert len(samples) == len(trace)
    assert samples[0].t == trace.time[0]
    assert samples[0].v == trace["V(a)"].values[0]
    # Strictly increasing time, which every measurement requires.
    assert all(b.t > a.t for a, b in pairwise(samples))


def test_unknown_signal_name_lists_what_is_available():
    trace = results.read_csv(fixture_text("sine.csv"))
    with pytest.raises(KeyError, match="V\\(a\\)"):
        trace["V(nope)"]


def test_empty_csv_is_an_empty_trace_not_an_error():
    # print_csv writes nothing at all -- not even a header -- for a run that resolved no
    # points, so an empty string is a legitimate input.
    trace = results.read_csv("")
    assert len(trace) == 0
    assert trace.names == []


def test_ragged_csv_is_rejected_with_a_clear_message():
    with pytest.raises(results.ResultError, match="header"):
        results.read_csv("t,a,b\n1,2,3\n4,5\n")


def test_non_numeric_csv_is_rejected():
    with pytest.raises(results.ResultError, match="non-numeric"):
        results.read_csv("t,a\n0,oops\n")


def test_read_csv_file_matches_read_csv():
    from_file = results.read_csv_file(FIXTURES / "ramp.csv")
    from_text = results.read_csv(fixture_text("ramp.csv"))
    assert from_file.names == from_text.names
    assert from_file.time == from_text.time


def test_iter_csv_rows_streams_without_buffering_the_trace():
    text = fixture_text("ramp.csv")
    rows = list(results.iter_csv_rows(text.splitlines()))
    trace = results.read_csv(text)
    assert len(rows) == len(trace)
    headers, first = rows[0]
    assert headers[0] == "t"
    assert first[0] == trace.time[0]
    # The streaming reader yields the same headers object every row, so a consumer can index
    # by column name without re-parsing.
    assert all(h is headers for h, _ in rows)


def test_uniform_vs_adaptive_step_detection():
    assert results.read_csv(fixture_text("ramp.csv")).is_uniformly_stepped()
    assert not results.read_csv(fixture_text("sine_adaptive.csv")).is_uniformly_stepped()


# ---------------------------------------------------------------------------
# kernel-sidecar SIMULATE_RESULT manifests
# ---------------------------------------------------------------------------


def write_manifest(result_dir: pathlib.Path, entries, extra=None):
    """The manifest.json result_writer.write() produces, with the same fields and ordering."""
    manifest = {
        "n_points": 4,
        "schema_version": 2,
        "signals": entries,
        "sim_id": "sim-1",
        "status": "ok",
        "t_end": 0.3,
        "t_start": 0.0,
    }
    manifest.update(extra or {})
    (result_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True))


SIGNAL_ENTRIES = [
    {
        "analysis": "transient",
        "block_id": "R1",
        "domain": "time",
        "dtype": "float32",
        "name": "v(out)",
        "port_id": "n",
        "quantity": "voltage",
        "shape": [4],
        "unit": "V",
        "url": "results/sim-1/signals/R1__n.npy",
    }
]


def test_read_manifest_npy_layout(tmp_path):
    np = pytest.importorskip("numpy", reason="the .npy layout needs the [sidecar] extra")
    result_dir = tmp_path / "results" / "sim-1"
    (result_dir / "signals").mkdir(parents=True)
    np.save(result_dir / "time.npy", np.array([0.0, 0.1, 0.2, 0.3]))
    np.save(result_dir / "signals" / "R1__n.npy", np.array([0.0, 1.0, 2.0, 3.0], dtype="float32"))
    write_manifest(result_dir, SIGNAL_ENTRIES)

    trace = results.read_manifest(result_dir)
    assert trace.names == ["v(out)"]
    assert trace.time == [0.0, 0.1, 0.2, 0.3]
    assert trace["v(out)"].values == [0.0, 1.0, 2.0, 3.0]
    # Manifest metadata the CSV format has no place for survives the read.
    assert trace["v(out)"].unit == "V"
    assert trace["v(out)"].metadata["quantity"] == "voltage"
    assert trace["v(out)"].metadata["block_id"] == "R1"
    assert trace.metadata["sim_id"] == "sim-1"
    assert trace.metadata["schema_version"] == 2
    assert "signals" not in trace.metadata

    # And it feeds measurement like any other trace: a 0->3 ramp over 0.3s integrates to 0.45.
    from gsim_tools import measure

    assert measure.integ(trace.samples("v(out)")) == pytest.approx(0.45)


def test_read_manifest_hdf5_layout(tmp_path):
    h5py = pytest.importorskip("h5py", reason="the data.h5 layout needs the [sidecar] extra")
    np = pytest.importorskip("numpy")
    result_dir = tmp_path / "results" / "sim-1"
    result_dir.mkdir(parents=True)
    with h5py.File(result_dir / "data.h5", "w") as fh:
        # Same layout hdf5_store.write_hdf5 produces: a `time` dataset plus one
        # `signals/<block_id>__<port_id>` dataset per signal.
        fh.attrs["sim_id"] = "sim-1"
        fh.create_dataset("time", data=np.array([0.0, 0.1, 0.2, 0.3]))
        fh.create_dataset(
            "signals/R1__n", data=np.array([0.0, 1.0, 2.0, 3.0], dtype="float32")
        )
    write_manifest(result_dir, SIGNAL_ENTRIES)

    trace = results.read_manifest(result_dir)
    assert trace.time == [0.0, 0.1, 0.2, 0.3]
    assert trace["v(out)"].values == [0.0, 1.0, 2.0, 3.0]
    # Passing the manifest itself rather than its directory works too.
    assert results.read_manifest(result_dir / "manifest.json").names == trace.names


def test_read_manifest_carries_op_and_ac_extras(tmp_path):
    np = pytest.importorskip("numpy")
    result_dir = tmp_path / "results" / "sim-1"
    (result_dir / "signals").mkdir(parents=True)
    np.save(result_dir / "time.npy", np.array([0.0, 0.1]))
    write_manifest(
        result_dir,
        [],
        extra={
            "dc_op_table": [
                {"node_or_branch": "out", "quantity": "voltage", "unit": "V", "value": 2.5}
            ],
            "bode_margins": {"phase_margin_deg": 47.0},
        },
    )
    trace = results.read_manifest(result_dir)
    assert trace.metadata["dc_op_table"][0]["value"] == 2.5
    assert trace.metadata["bode_margins"]["phase_margin_deg"] == 47.0


def test_missing_manifest_is_a_clear_error(tmp_path):
    with pytest.raises(results.ResultError, match=r"no manifest\.json"):
        results.read_manifest(tmp_path)


# ---------------------------------------------------------------------------
# Running the real binary
# ---------------------------------------------------------------------------


def simulator_or_skip() -> pathlib.Path:
    """The binary, or a skip -- unless ``GSIM_REQUIRE_SIMULATOR`` is set, when absence fails.

    The skip is for a contributor without a build. The CI job that exists to run these tests
    (``.github/workflows/simulator.yml``, #40) sets the variable, so a binary that went missing
    there is a red run and not twelve quiet skips.
    """
    try:
        return results.find_simulator()
    except results.ResultError as exc:
        if os.environ.get("GSIM_REQUIRE_SIMULATOR"):
            pytest.fail(f"GSIM_REQUIRE_SIMULATOR is set, but {exc}")
        pytest.skip(str(exc))


def test_find_simulator_error_names_the_build_command(monkeypatch):
    monkeypatch.delenv("GSIM_SIMULATOR", raising=False)
    monkeypatch.setattr(results.shutil, "which", lambda _: None)
    with pytest.raises(results.ResultError, match="cargo build --release"):
        results.find_simulator()


#: How close a live run's number must be to the committed fixture's. The engine's output drifts
#: between commits by round-off -- regenerating the fixtures at general-simulator 0a0a37e moved
#: fixed-step values by at most 2.3e-16 relative (one or two ulps: ``0.039999999999999994``
#: became ``0.04``) -- and a reordered sum accumulated over a few thousand steps can grow that by
#: a few orders of magnitude. 1e-9 leaves six orders of headroom over that, and is still far below
#: anything a modelling change produces: a different step, parameter or device model moves values
#: in the third significant digit, not the tenth.
FIXTURE_REL_TOL = 1e-9


def assert_same_numbers(actual: str, expected: str, *, what: str) -> None:
    """Two CSV traces are the same run: one header, one row count, every value within tolerance.

    Compared as numbers, never as text, so a float formatter that prints ``0.04`` where it used to
    print ``0.039999999999999994`` does not fail it. The tolerance is relative to the value, with
    an absolute floor of the same fraction of the column's largest magnitude -- a value crossing
    zero (``1e-18`` against ``-1e-18``) is round-off too, and a purely relative test would call it
    infinitely wrong.
    """
    a_lines, e_lines = actual.splitlines(), expected.splitlines()
    assert a_lines[:1] == e_lines[:1], f"{what}: header differs"
    assert len(a_lines) == len(e_lines), (
        f"{what}: {len(a_lines) - 1} rows, the fixture has {len(e_lines) - 1}"
    )
    header = e_lines[0].split(",")
    a_rows = [[float(v) for v in line.split(",")] for line in a_lines[1:]]
    e_rows = [[float(v) for v in line.split(",")] for line in e_lines[1:]]
    for i, (a_row, e_row) in enumerate(zip(a_rows, e_rows, strict=True), start=2):
        assert len(a_row) == len(e_row) == len(header), f"{what}: line {i} has the wrong width"
    scale = [max(abs(row[c]) for row in e_rows) for c in range(len(header))]
    for i, (a_row, e_row) in enumerate(zip(a_rows, e_rows, strict=True), start=2):
        for c, (got, want) in enumerate(zip(a_row, e_row, strict=True)):
            assert math.isclose(got, want, rel_tol=FIXTURE_REL_TOL,
                                abs_tol=FIXTURE_REL_TOL * scale[c]), (
                f"{what}: line {i}, column {header[c]}: run gives {got!r}, fixture has {want!r}"
            )


def assert_same_measurements(actual: dict[str, float], expected: dict[str, float]) -> None:
    """Two ``kind=measure`` logs agree: the same names, every value within tolerance."""
    assert sorted(actual) == sorted(expected)
    for name, want in expected.items():
        assert math.isclose(actual[name], want, rel_tol=FIXTURE_REL_TOL), (
            f"{name}: run gives {actual[name]!r}, fixture has {want!r}"
        )


# --- running a declared analysis (#29) ---


def test_a_tran_analysis_maps_to_the_transient_flags():
    tran = {"id": "tran", "type": "TRAN", "t_end": 5e-3, "t_step": 1e-7}
    assert results.analysis_cli_options(tran) == {"mode": "transient", "tfinal": 5e-3, "dt": 1e-7}
    # A t_start of zero is the same window as none.
    assert results.analysis_cli_options({**tran, "t_start": 0.0})["tfinal"] == 5e-3


def test_an_op_analysis_maps_to_the_engines_dc_mode():
    assert results.analysis_cli_options({"id": "op", "type": "OP"}) == {
        "mode": "dc",
        "tfinal": None,
        "dt": None,
    }


@pytest.mark.parametrize(
    "analysis,match",
    [
        ({"id": "a", "type": "AC", "sweep": "DEC", "n_points": 10, "f_start": 1, "f_end": 10},
         "'AC', which the CLI cannot run"),
        ({"id": "d", "type": "DC", "source": "V1", "start": 0, "stop": 1, "step": 0.1},
         "'DC', which the CLI cannot run"),
        ({"id": "t", "type": "TF"}, "cannot run"),
        ({"id": "t", "type": "TRAN", "t_end": 1.0, "t_step": 0.1, "t_start": 0.5}, "t_start"),
        ({"id": "t", "type": "TRAN", "t_end": 1.0, "t_step": 0.1, "uic": True}, "uic"),
        ({"id": "t", "type": "TRAN", "t_end": 1.0, "t_step": 0.1, "sweeps": []}, "sweeps"),
        ({"id": "t", "type": "TRAN", "t_end": "{20*T}", "t_step": 0.1}, "not a number"),
        ({"id": "t", "type": "TRAN", "t_step": 0.1}, "has no t_end"),
        ("TRAN", "must be a dict"),
    ],
)
def test_an_analysis_the_cli_cannot_express_raises_instead_of_running(analysis, match):
    with pytest.raises(results.UnsupportedAnalysis, match=match):
        results.analysis_cli_options(analysis)


def test_the_runner_refuses_an_analysis_before_looking_for_the_binary(monkeypatch, tmp_path):
    """No binary is needed to be told no: the refusal comes before anything is run."""

    def no_binary(_=None):
        raise AssertionError("find_simulator was called")

    monkeypatch.setattr(results, "find_simulator", no_binary)
    with pytest.raises(results.UnsupportedAnalysis):
        results.run_simulator(tmp_path / "x.cir", analysis={"id": "a", "type": "AC"})
    with pytest.raises(ValueError, match="not both"):
        results.run_simulator(
            tmp_path / "x.cir",
            analysis={"id": "t", "type": "TRAN", "t_end": 1.0, "t_step": 0.1},
            dt=0.01,
        )


def test_the_runner_passes_the_analysis_as_the_clis_flags(monkeypatch, tmp_path):
    """What reaches the binary is exactly the mapped flags, checked without a real engine."""
    seen = {}

    def fake_run(args, **kwargs):
        seen["args"] = args
        return subprocess.CompletedProcess(args, 0, stdout="t,V(out)\n0,0\n", stderr="")

    monkeypatch.setattr(results, "find_simulator", lambda _=None: pathlib.Path("/bin/true"))
    monkeypatch.setattr(results.subprocess, "run", fake_run)
    netlist = tmp_path / "x.cir"
    netlist.write_text("* empty\n")

    results.run_simulator(netlist, analysis={"id": "t", "type": "TRAN", "t_end": 2e-3,
                                             "t_step": 1e-6})
    args = seen["args"]
    assert args[args.index("--mode") + 1] == "transient"
    assert float(args[args.index("--tfinal") + 1]) == 2e-3
    assert float(args[args.index("--dt") + 1]) == 1e-6

    results.run_simulator(netlist, analysis={"id": "op", "type": "OP"})
    args = seen["args"]
    assert args[args.index("--mode") + 1] == "dc"
    assert "--tfinal" not in args and "--dt" not in args


@pytest.mark.simulator
def test_a_declared_analysis_runs_the_same_as_its_flags(tmp_path):
    """The live half: ``analysis=`` and the equivalent flags give the same trace."""
    simulator_or_skip()
    netlist = tmp_path / "sine.cir"
    netlist.write_text(fixture_text("sine.cir"))
    flags = results.run_simulator(netlist, mode="transient", tfinal=0.2, dt=0.0001)
    declared = results.run_simulator(
        netlist, analysis={"id": "tran", "type": "TRAN", "t_end": 0.2, "t_step": 0.0001}
    )
    assert declared.stdout == flags.stdout


@pytest.mark.simulator
@pytest.mark.parametrize("name", sorted(RUNS))
def test_run_simulator_reproduces_a_committed_fixture(tmp_path, name):
    """A live run must produce the numbers the committed fixture holds.

    This is what keeps the fixtures honest: if the simulator's output ever changes -- a value, a
    column, a row -- this fails rather than the fixtures quietly describing a version of the tool
    that no longer exists. It compares numbers, not text (:func:`assert_same_numbers`), so the
    engine reformatting a float is not a failure; regenerate with
    ``tests/regenerate_fixtures.py`` when a real change is intended.
    """
    simulator_or_skip()
    netlist = tmp_path / f"{name}.cir"
    netlist.write_text(fixture_text(f"{name}.cir"))
    flag, mode, *rest = RUNS[name]
    assert flag == "--mode"

    run = results.run_simulator(netlist, mode=mode, extra_args=rest)
    assert run.ok
    assert run.diagnostics == []
    assert run.messages == []
    assert_same_numbers(run.stdout, fixture_text(f"{name}.csv"), what=f"{name}.csv")
    assert run.trace.names == results.read_csv(fixture_text(f"{name}.csv")).names
    assert_same_measurements(run.measurements,
                             logs.parse_measurement_log(fixture_text(f"{name}.log")))
    # The .log the run wrote sits next to the netlist, exactly where measure/_lib.py expects.
    assert (tmp_path / f"{name}.log").exists()


def test_fixture_comparison_ignores_formatting():
    """Every value printed differently -- 17 significant digits, exponent form -- still passes."""
    text = fixture_text("ramp.csv")
    lines = text.splitlines()
    reformatted = "\n".join(
        [lines[0]] + [",".join(f"{float(v):.16e}" for v in line.split(",")) for line in lines[1:]]
    ) + "\n"
    assert reformatted != text
    assert_same_numbers(reformatted, text, what="ramp.csv")


def test_fixture_comparison_catches_a_changed_value():
    text = fixture_text("ramp.csv")
    perturbed = text.replace("\n0.04,0.08,100.4,", "\n0.04,0.0801,100.4,", 1)
    assert perturbed != text
    with pytest.raises(AssertionError, match=r"line 5, column V\(a\)"):
        assert_same_numbers(perturbed, text, what="ramp.csv")


def test_fixture_comparison_catches_a_missing_column():
    text = fixture_text("ramp.csv")
    dropped = "\n".join(line.rsplit(",", 1)[0] for line in text.splitlines()) + "\n"
    with pytest.raises(AssertionError, match="header differs"):
        assert_same_numbers(dropped, text, what="ramp.csv")


def test_fixture_comparison_catches_a_missing_row():
    text = fixture_text("ramp.csv")
    with pytest.raises(AssertionError, match="999 rows, the fixture has 1000"):
        assert_same_numbers(text.rsplit("\n", 2)[0] + "\n", text, what="ramp.csv")


def test_measurement_comparison_catches_a_changed_value():
    expected = logs.parse_measurement_log(fixture_text("ramp.log"))
    changed = dict(expected, MEAS_AVG=expected["MEAS_AVG"] * (1 + 1e-6))
    with pytest.raises(AssertionError, match="MEAS_AVG"):
        assert_same_measurements(changed, expected)


#: A deck whose C-script library cannot possibly load, which is the cheapest way to make the
#: engine fail *inside* the solver -- the half of its failures that carries an L4 record. No build
#: step: the point is that `./no_such_library.so` is not there, so `dlopen` refuses it.
UNLOADABLE_CSCRIPT = """SRC kind=const value=3
G1 kind=cscript lib=./no_such_library.so in=SRC
"""


@pytest.mark.simulator
def test_a_solver_failure_arrives_as_a_record_with_a_code(tmp_path):
    """The failure is read off the engine's own record, not recovered from its sentence (#27).

    This is the end of the road that began with ``_DEBUG_VARIANT_RE``: the engine used to print
    ``CScript(Load { .. })`` and this library scraped the variant name out of it. Now it writes
    ``{"record":"diagnostic","code":"c-script",...}`` to the event stream and this reads it.
    """
    simulator_or_skip()
    netlist = tmp_path / "unloadable.cir"
    netlist.write_text(UNLOADABLE_CSCRIPT)

    run = results.run_simulator(netlist, mode="transient", tfinal=1e-3, dt=1e-5, check=False)
    assert not run.ok
    failure = run.failure
    assert failure is not None, run.stderr
    assert failure.code == "c-script"
    assert failure.stage == "solve"
    assert failure.fields["library"] == "./no_such_library.so"
    # Rule 3, from the real producer: this failure knows no instant and no element, and says so
    # by leaving both out rather than by reporting a zero.
    assert failure.when.is_empty
    assert failure.where.is_empty
    # The sentence is still there for a person, beside the record rather than instead of it.
    assert run.messages and "dlopen failed" in run.messages[0]
    # And the stream the record came from was asked for, so it exists to be looked at.
    assert (tmp_path / "unloadable.events.jsonl").exists()


@pytest.mark.simulator
def test_the_record_travels_on_the_raised_exception(tmp_path):
    simulator_or_skip()
    netlist = tmp_path / "unloadable.cir"
    netlist.write_text(UNLOADABLE_CSCRIPT)

    with pytest.raises(results.SimulatorFailure) as excinfo:
        results.run_simulator(netlist, mode="transient", tfinal=1e-3, dt=1e-5)
    failure = excinfo.value
    assert failure.returncode == 1
    assert failure.diagnostic is not None
    assert failure.diagnostic.code == "c-script"
    # Still a ResultError, so an existing caller's `except` is unaffected.
    assert isinstance(failure, results.ResultError)


@pytest.mark.simulator
def test_a_stale_event_stream_cannot_be_read_as_this_runs_failure(tmp_path):
    """The same discipline as the measurement log, for the same reason."""
    simulator_or_skip()
    netlist = tmp_path / "ramp.cir"
    netlist.write_text(fixture_text("ramp.cir"))
    stale = tmp_path / "ramp.events.jsonl"
    stale.write_text(
        '{"record":"diagnostic","stage":"solve","code":"lcp","severity":"error",'
        '"message":"a failure from a previous run"}\n'
    )

    run = results.run_simulator(netlist, mode="transient", tfinal=10, dt=0.01)
    assert run.ok
    assert run.diagnostics == []


@pytest.mark.simulator
def test_an_unreadable_netlist_fails_with_the_engines_own_code(tmp_path):
    """The CLI's own refusals carry a record since general-simulator#195 (#59).

    A netlist that does not exist is refused before the solver is reached, as ``unreadable-file``
    at stage ``io``, with the path in ``fields``. This used to be the test of a failure with *no*
    code; the engine no longer has one to offer, so that path is covered by the stubbed test
    below instead.
    """
    simulator_or_skip()
    netlist = tmp_path / "missing.cir"
    with pytest.raises(results.SimulatorFailure) as excinfo:
        results.run_simulator(netlist, mode="transient", tfinal=1)
    failure = excinfo.value
    assert failure.diagnostic is not None
    assert failure.diagnostic.code == "unreadable-file"
    assert failure.diagnostic.stage == "io"
    assert failure.diagnostic.severity == "error"
    assert failure.diagnostic.fields["path"].endswith("missing.cir")
    assert "missing.cir" in failure.message
    assert "exited 1" in str(failure)

    # With check=False the same failure is data rather than an exception.
    run = results.run_simulator(netlist, mode="transient", tfinal=1, check=False)
    assert not run.ok
    assert [d.code for d in run.diagnostics] == ["unreadable-file"]
    assert run.messages[0].startswith("reading ")


def test_a_failure_that_wrote_no_record_says_so(monkeypatch, tmp_path):
    """Rule 3: no record means ``diagnostic`` is ``None`` and the sentence is all there is.

    No current engine failure leaves no record (general-simulator#195), but an older engine or a
    process that dies before writing one still can, so the path is exercised with a stubbed
    process. The one thing this must not do is invent a classification to fill the gap, which is
    what the deleted regexes did.
    """

    def fake_run(args, **kwargs):
        return subprocess.CompletedProcess(
            args, 1, stdout="", stderr="error: something went wrong\n"
        )

    monkeypatch.setattr(results, "find_simulator", lambda _=None: pathlib.Path("/bin/false"))
    monkeypatch.setattr(results.subprocess, "run", fake_run)
    netlist = tmp_path / "deck.cir"
    netlist.write_text("* deck\n")

    with pytest.raises(results.SimulatorFailure) as excinfo:
        results.run_simulator(netlist, mode="transient", tfinal=1)
    failure = excinfo.value
    assert failure.diagnostic is None
    assert failure.message == "something went wrong"
    assert "exited 1 on deck.cir: something went wrong" in str(failure)

    run = results.run_simulator(netlist, mode="transient", tfinal=1, check=False)
    assert not run.ok
    assert run.diagnostics == []
    assert run.messages == ["something went wrong"]


@pytest.mark.simulator
def test_run_netlist_text_runs_an_in_memory_netlist():
    simulator_or_skip()
    run = results.run_netlist_text(
        fixture_text("sine.cir"), stem="sine", mode="transient", tfinal=0.2, dt=0.0001
    )
    assert run.ok
    # The measurement log was read before the scratch directory was removed.
    assert run.measurements["MEAS_FOUR_h1_mag"] == pytest.approx(2.0, abs=5e-3)
    assert len(run.trace) == 2000


@pytest.mark.simulator
def test_stale_measurement_log_cannot_leak_into_a_later_run(tmp_path):
    """run_simulator deletes <stem>.log first, the same discipline measure/_lib.py follows."""
    simulator_or_skip()
    netlist = tmp_path / "square.cir"
    netlist.write_text(fixture_text("square.cir"))
    (tmp_path / "square.log").write_text("STALE = 123.0\n")

    run = results.run_simulator(netlist, mode="transient", tfinal=4.0, dt=0.001)
    assert "STALE" not in run.measurements
    assert run.measurements["MEAS_FREQ"] == pytest.approx(1.0, abs=0.01)


# ---------------------------------------------------------------------------
# run_simulator with cwd= (#35)
# ---------------------------------------------------------------------------

#: A stand-in for ``general-simulator`` that does only the part of its job these tests are about:
#: it opens the netlist and resolves ``--events`` against *its own* working directory, writes the
#: measurement log next to the netlist and a record to the event stream, and exits 1 when the deck
#: says ``FAIL``. A real executable run by a real ``subprocess.run(..., cwd=...)``, so the
#: directory it resolves against is the one the operating system gives it, not one a mock assumed.
FAKE_SIMULATOR = """\
import pathlib, sys
args = sys.argv[1:]
netlist = pathlib.Path(args[0])
text = netlist.read_text()
netlist.with_suffix(".log").write_text("MEAS_FROM_THIS_RUN = 42.0\\n")
events = pathlib.Path(args[args.index("--events") + 1])
fail = "FAIL" in text
events.write_text(
    '{"record":"diagnostic","stage":"solve","code":"lcp","severity":"%s",'
    '"message":"written by this run"}\\n' % ("error" if fail else "warning")
)
print("t,V(a)")
print("0,1")
sys.exit(1 if fail else 0)
"""


@pytest.fixture
def fake_simulator(tmp_path):
    # A shell wrapper rather than a `#!python` line: a shebang cannot hold an interpreter path
    # with a space in it, and a checkout's venv path may well have one.
    bindir = tmp_path / "fake-bin"
    bindir.mkdir()
    (bindir / "fake_simulator.py").write_text(FAKE_SIMULATOR)
    script = bindir / "general-simulator"
    script.write_text(
        f'#!/bin/sh\nexec {shlex.quote(sys.executable)} '
        f'{shlex.quote(str(bindir / "fake_simulator.py"))} "$@"\n'
    )
    script.chmod(0o755)
    return script


@pytest.fixture
def two_directories(tmp_path, monkeypatch):
    """A work directory holding the deck, and a *different* process cwd holding decoys.

    The decoys are exactly the files a run resolved against the wrong base would read or delete:
    ``deck.log`` and ``deck.events.jsonl`` in the caller's directory.
    """
    work = tmp_path / "work"
    caller = tmp_path / "caller"
    work.mkdir()
    caller.mkdir()
    monkeypatch.chdir(caller)
    decoys = {
        caller / "deck.log": "MEAS_DECOY = 1.0\n",
        caller / "deck.events.jsonl": (
            '{"record":"diagnostic","stage":"solve","code":"lcp","severity":"error",'
            '"message":"a decoy in the caller directory"}\n'
        ),
        caller / "mine.events.jsonl": "the caller's own file\n",
    }
    for path, text in decoys.items():
        path.write_text(text)
    return work, caller, decoys


def test_a_relative_netlist_with_cwd_reads_this_runs_files_from_cwd(
    fake_simulator, two_directories
):
    work, _, _ = two_directories
    assert pathlib.Path.cwd() != work
    (work / "deck.cir").write_text("R1 a 0 1\n")
    (work / "deck.log").write_text("MEAS_STALE = 9.0\n")

    run = results.run_simulator("deck.cir", cwd=work, simulator=fake_simulator)
    assert run.ok, run.stderr
    # The log the binary wrote in `work`, not the decoy in the caller's directory, and not the
    # stale one it replaced.
    assert run.measurements == {"MEAS_FROM_THIS_RUN": 42.0}
    assert [d.message for d in run.diagnostics] == ["written by this run"]
    assert (work / "deck.events.jsonl").exists()


def test_a_relative_netlist_with_cwd_never_deletes_outside_cwd(fake_simulator, two_directories):
    work, caller, decoys = two_directories
    (work / "deck.cir").write_text("R1 a 0 1\n")

    results.run_simulator("deck.cir", cwd=work, simulator=fake_simulator)
    results.run_simulator(
        "deck.cir", cwd=work, simulator=fake_simulator, events="mine.events.jsonl"
    )
    # Every file in the caller's directory is still there, byte for byte.
    for path, text in decoys.items():
        assert path.read_text() == text, f"{path} was touched"
    assert sorted(p.name for p in caller.iterdir()) == sorted(p.name for p in decoys)
    # The relative events= went where the binary put it: under cwd.
    assert (work / "mine.events.jsonl").exists()


def test_a_failed_run_with_cwd_carries_the_record_it_wrote(fake_simulator, two_directories):
    work, _, _ = two_directories
    (work / "deck.cir").write_text("FAIL\n")

    with pytest.raises(results.SimulatorFailure) as excinfo:
        results.run_simulator("deck.cir", cwd=work, simulator=fake_simulator)
    assert excinfo.value.diagnostic is not None
    assert excinfo.value.diagnostic.message == "written by this run"


def test_a_relative_cwd_is_itself_resolved_against_the_process_cwd(
    fake_simulator, two_directories
):
    """``cwd="nested"`` means the same directory to this function as to ``subprocess.run``."""
    _, caller, decoys = two_directories
    nested = caller / "nested"
    nested.mkdir()
    (nested / "deck.cir").write_text("R1 a 0 1\n")

    run = results.run_simulator("deck.cir", cwd="nested", simulator=fake_simulator)
    assert run.measurements == {"MEAS_FROM_THIS_RUN": 42.0}
    for path, text in decoys.items():
        assert path.read_text() == text
