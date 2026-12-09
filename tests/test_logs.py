"""Tests for :mod:`gsim_tools.logs`.

The stderr captures asserted here are real ``general-simulator`` output, captured by running the
release binary against deliberately broken inputs, not invented text. The measurement-log tests
run against the committed ``.log`` fixtures the real binary wrote.

What is **not** here any more is a test per failure *kind*. This module used to classify a
failure by matching seven regular expressions against that stderr text, and the tests that
pinned those patterns went with them (gsim-tools#27): the code on the L4 record says which
failure happened, and ``tests/test_diagnostics.py`` tests that against the contract's own
recorded bytes. What is left below is that the sentences are lifted out of the stream intact --
which is all :func:`error_sentences` claims to do.
"""

from __future__ import annotations

import pytest
from conftest import fixture_text

from gsim_tools.logs import (
    MeasurementFailure,
    error_sentences,
    parse_measurement_failures,
    parse_measurement_log,
    parse_measurement_report,
)

# ---------------------------------------------------------------------------
# The stderr sentence, and nothing more
# ---------------------------------------------------------------------------


def test_the_sentence_is_lifted_whole_and_not_interpreted():
    stderr = "error: reading /tmp/nonexistent.cir: No such file or directory (os error 2)\n"
    assert error_sentences(stderr) == [
        "reading /tmp/nonexistent.cir: No such file or directory (os error 2)"
    ]


def test_a_usage_dump_belongs_to_the_message_it_follows():
    stderr = (
        "error: unrecognized argument '--frobnicate'\n"
        "usage: general-simulator <netlist> [--devices <file>] [--mode dc|transient] "
        "[--tfinal T]\n"
        "     --dt fixes the step size every step\n"
    )
    # One failure, not three: the usage lines are part of the message, not errors of their own.
    sentences = error_sentences(stderr)
    assert len(sentences) == 1
    assert sentences[0].startswith("unrecognized argument '--frobnicate'")
    assert "usage: general-simulator" in sentences[0]


def test_several_runs_worth_of_stderr_gives_several_sentences():
    """A batch script or a CI log concatenates captures; nothing special is needed for that."""
    stderr = (
        "error: first failure\n"
        "some chatter that belongs to it\n"
        "error: second failure\n"
    )
    assert error_sentences(stderr) == [
        "first failure\nsome chatter that belongs to it",
        "second failure",
    ]


def test_a_rust_debug_dump_is_carried_as_text_and_not_mined_for_a_variant_name():
    """The deleted ``_DEBUG_VARIANT_RE`` read a variant out of this. Nothing does now.

    The engine stopped printing a ``Debug`` dump in general-simulator#188, but a sentence that
    happens to look like one is still only a sentence: the variant name is not recovered, not
    returned in a field, and not used to classify anything. ``code`` on the record is the API.
    """
    message = (
        'Sig2PhysUsedAsCircuitNode { block: "SIGV", element: "V1", node: "a" }: element '
        "'V1' wires node 'a', but 'SIGV' is a kind=sig2phys converter"
    )
    assert error_sentences(f"error: {message}\n") == [message]


def test_clean_stderr_has_no_sentences():
    assert error_sentences("") == []
    assert error_sentences("some unrelated chatter\n") == []


# ---------------------------------------------------------------------------
# kind=measure log files
# ---------------------------------------------------------------------------


def test_parse_measurement_log_on_a_real_fixture():
    values = parse_measurement_log(fixture_text("ramp.log"))
    assert values["MEAS_MAX"] == pytest.approx(20.0, abs=1e-6)
    assert values["MEAS_INTEG"] == pytest.approx(100.0, abs=0.01)
    assert set(values) == {
        "MEAS_MAX", "MEAS_MIN", "MEAS_MAXAT", "MEAS_MINAT", "MEAS_PP", "MEAS_AVG",
        "MEAS_RMS", "MEAS_INTEG", "MEAS_DERIVAT", "MEAS_FINDAT", "MEAS_WHEN",
        "MEAS_FINDWHEN", "MEAS_DERIVWHEN", "MEAS_TRIGTARG",
    }


def test_four_sub_results_are_ordinary_keys():
    # A `four` measurement expands into <name>_dc / _h<n>_mag / _h<n>_phase_deg /
    # _thd_percent lines; nothing special is done with them, they are keys like any other.
    values = parse_measurement_log(fixture_text("sine.log"))
    assert values["MEAS_FOUR_h1_mag"] == pytest.approx(2.0, abs=5e-3)
    assert values["MEAS_FOUR_h1_phase_deg"] == pytest.approx(-90.0, abs=0.5)
    assert values["MEAS_FOUR_thd_percent"] < 0.1


def test_failed_measurements_are_surfaced_not_silently_missing():
    """The behavior this module deliberately adds over measure/_lib.py's parse_measurements.

    A failed measurement exits zero and writes only this line, so a parser that skips it makes
    "my measurement failed" indistinguishable from "I typoed the name".
    """
    log = (
        "MEAS_OK = 1.5\n"
        "measurement 'MEAS_BAD' failed: measurement window contains fewer than two samples\n"
        "MEAS_ALSO_OK = 2.5\n"
    )
    report = parse_measurement_report(log)
    assert report.values == {"MEAS_OK": 1.5, "MEAS_ALSO_OK": 2.5}
    assert report.failures == [
        MeasurementFailure(
            "MEAS_BAD", "measurement window contains fewer than two samples"
        )
    ]
    assert parse_measurement_failures(log) == report.failures
    # The narrow helper keeps the old shape exactly.
    assert parse_measurement_log(log) == report.values

    # Looking up a failed measurement says *why*, rather than "no such key".
    assert report["MEAS_OK"] == 1.5
    with pytest.raises(KeyError, match="failed: measurement window"):
        report["MEAS_BAD"]
    with pytest.raises(KeyError, match="MEAS_OK"):
        report["MEAS_TYPO"]


def test_empty_log_is_an_empty_report():
    # A netlist with no kind=measure lines makes the CLI write no log file at all, so an
    # empty string is a normal input.
    report = parse_measurement_report("")
    assert report.values == {}
    assert report.failures == []


def test_non_numeric_value_lines_are_ignored():
    assert parse_measurement_log("MEAS_X = not-a-number\nMEAS_Y = 3.0\n") == {"MEAS_Y": 3.0}
