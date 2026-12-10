"""Tests for :mod:`gsim_tools.diagnostics`, against the contract's own recorded bytes.

Every record read here comes from ``tests/fixtures/l4-diagnostics/``, copied byte for byte from
``gsim-core``'s ``docs/contract/fixtures/`` -- the same files the editor's reader is tested
against. That is deliberate and is the point of the directory: when two consumers test against
two sets of examples they implement two contracts, which is how this project ended up with one
regex in the editor and seven more here (gsim-tools#27).

So the records below are *not* written in this file. A test that invents its own record can only
prove this reader agrees with itself.
"""

from __future__ import annotations

import json

import pytest
from conftest import L4_FIXTURES, l4_fixture_names, l4_record

from gsim_tools.diagnostics import (
    RECORD,
    Diagnostic,
    When,
    Where,
    diagnostic_on,
    diagnostics_in_event_stream,
    first_error,
    read_event_stream,
)

# ---------------------------------------------------------------------------
# Every recorded record, read
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", l4_fixture_names())
def test_every_recorded_diagnostic_reads(name):
    """Each fixture reads into a Diagnostic with the parts the contract always guarantees."""
    record = l4_record(name)
    d = Diagnostic.from_record(record)
    assert record["record"] == RECORD
    assert d.code == record["code"]
    assert d.stage == record["stage"]
    assert d.severity == record["severity"]
    # The message is carried for a person, verbatim, and is the one field this package will not
    # interpret: rule 1.
    assert d.message == record["message"]
    # Nothing is lost on the way through, including a field this version has never heard of.
    assert d.raw == record
    # And it renders -- every fixture, including the one whose code is unknown.
    assert d.code in d.describe()
    assert d.message in d.describe()


@pytest.mark.parametrize("name", l4_fixture_names())
def test_the_readme_accounts_for_every_fixture(name):
    """A fixture copied in without a line saying what it pins is one nobody will maintain."""
    assert name in (L4_FIXTURES / "README.md").read_text()


# ---------------------------------------------------------------------------
# Rule 2: document terms or netlist terms, depending on who is talking
# ---------------------------------------------------------------------------


def test_the_compilers_half_of_rule_2_is_in_document_terms():
    d = Diagnostic.from_record(l4_record("build-port-kind-mismatch.json"))
    assert d.where.blocks == ("sum1",)
    assert d.where.port == "in2"
    # The engine's half is absent, because the document builder does not speak netlist.
    assert d.where.element is None
    assert d.where.net is None
    assert d.where.netlist_line is None
    assert d.fields == {"expected": "signal", "found": "physical-electrical"}
    assert d.hint is not None


def test_the_engines_half_of_rule_2_is_in_netlist_terms():
    d = Diagnostic.from_record(l4_record("solve-wave-capture-too-short.json"))
    assert d.where.element == "Vcap"
    assert d.where.blocks == ()
    assert d.where.port is None
    # fields are a free map: a consumer displays what it finds rather than validating a shape.
    assert d.fields["source"] == "captures/scope-ch1.csv"
    assert d.fields["covered"] == pytest.approx(0.0015)


def test_a_compile_refusal_names_the_block_it_is_about():
    """Since gsim-core#218 the underivable define names the block whose define failed.

    The recording before it named two blocks the producer never emitted (gsim-core#161); the
    regenerated one is what a run produces, so ``blocks`` is a tuple of one here.
    """
    d = Diagnostic.from_record(l4_record("compile-underivable-define.json"))
    assert d.where.blocks == ("ctrl1",)
    assert d.fields["param"] == "L_f"


def test_a_field_may_be_a_list():
    """`declared` is a list of bus members, so a renderer must not assume fields are scalars."""
    d = Diagnostic.from_record(l4_record("compile-unknown-bus-member.json"))
    assert d.fields["declared"] == ["v_out", "i_l"]
    assert "v_out" in d.describe()


# ---------------------------------------------------------------------------
# Rule 3: absence means this producer does not know
# ---------------------------------------------------------------------------


def test_a_solve_record_has_no_where_and_no_when_and_substitutes_neither():
    """The record `_DEBUG_VARIANT_RE` used to fake, read as it actually arrives.

    ``LcpError`` is a fieldless enum, so this failure knows no time, no step, no element and no
    switch configuration. Every one of those reads as absent -- not ``0.0``, which a caller could
    not tell from a failure at t=0, and not an exception, which would make the commonest solver
    failure unreadable. general-simulator#187 is the change that gives it a ``when``; the same
    attribute reads it then.
    """
    d = Diagnostic.from_record(l4_record("solve-lcp-ray-termination.json"))
    assert d.code == "lcp"
    assert d.where.is_empty
    assert d.when.is_empty
    assert d.when.time is None
    assert d.when.step is None
    assert d.where.element is None
    assert d.fields == {"reason": "ray-termination"}
    assert d.hint is None
    # And nothing in the rendering claims a location or an instant.
    assert "where" not in d.describe()
    assert "when" not in d.describe()


def test_a_minimal_record_carries_only_what_it_knows():
    d = Diagnostic.from_record(l4_record("parse-minimal.json"))
    assert d.stage == "parse"
    assert d.where.netlist_line == 7
    assert d.where.is_empty is False
    assert d.where.blocks == ()
    assert d.fields == {}
    assert d.when.is_empty
    assert d.hint is None


def test_a_field_of_the_wrong_type_is_absent_rather_than_coerced():
    """Reading `"7"` as line 7 would invent a certainty the producer did not express."""
    d = Diagnostic.from_record(
        {"record": RECORD, "stage": "parse", "code": "parse", "severity": "error",
         "message": "m", "where": {"netlist_line": "7", "blocks": "sum1"},
         "when": {"time": None, "step": True}}
    )
    assert d.where.netlist_line is None
    assert d.where.blocks == ()
    assert d.when.is_empty
    # The original is still there for anyone who wants to look at it.
    assert d.raw["where"]["netlist_line"] == "7"


# ---------------------------------------------------------------------------
# Rule 4: an unknown code must render, not crash
# ---------------------------------------------------------------------------


def test_an_unknown_code_from_a_newer_producer_renders():
    d = Diagnostic.from_record(l4_record("unknown-code-from-a-newer-producer.json"))
    assert d.code == "a-code-this-consumer-has-never-heard-of"
    assert d.severity == "warning"
    assert d.is_warning and not d.is_error
    assert d.where.element == "X9"
    assert d.when.time == pytest.approx(0.001)
    assert d.when.step == 1000
    # A nested field survives and is displayed rather than dropped for being unrecognised.
    assert d.fields["nested"] == {"is": "fine"}
    rendered = d.describe()
    assert "a-code-this-consumer-has-never-heard-of" in rendered
    assert "at all" in rendered
    assert "t = 0.001 s" in rendered


def test_an_unknown_stage_or_severity_is_read_rather_than_refused():
    """The contract bumps schema_version for these; a reader that crashed meanwhile is useless."""
    d = Diagnostic.from_record(
        {"record": RECORD, "stage": "link", "code": "something-new",
         "severity": "catastrophe", "message": "from a producer we have never met"}
    )
    assert d.stage == "link"
    assert d.stage_is_known is False
    assert d.severity == "catastrophe"
    assert not d.is_error and not d.is_warning
    assert "something-new" in d.describe()


def test_a_record_with_no_code_has_nothing_to_branch_on_and_is_refused():
    with pytest.raises(ValueError, match="code"):
        Diagnostic.from_record({"record": RECORD, "stage": "solve", "message": "m"})
    with pytest.raises(ValueError, match="JSON object"):
        Diagnostic.from_record("lcp: no solution")  # type: ignore[arg-type]


def test_a_record_with_no_message_keeps_its_code():
    """Losing the code because the sentence went missing would be the worse failure."""
    d = Diagnostic.from_record({"record": RECORD, "stage": "solve", "code": "lcp",
                                "severity": "error"})
    assert d.code == "lcp"
    assert d.message == ""


# ---------------------------------------------------------------------------
# The event stream
# ---------------------------------------------------------------------------


def _stream_of(*objects) -> str:
    return "".join(json.dumps(o) + "\n" for o in objects)


def test_a_diagnostic_is_picked_out_of_a_mixed_stream():
    """The stream carries four record shapes; a reader takes the one it came for."""
    stream = _stream_of(
        {"record": "library", "declared": "./gain.so"},
        {"record": "event", "time": 0.5, "rule": "overvoltage", "severity": "warning"},
        l4_record("solve-lcp-ray-termination.json"),
        {"record": "summary", "worst": "error"},
    )
    found = diagnostics_in_event_stream(stream)
    assert [d.code for d in found] == ["lcp"]


def test_a_broken_line_cannot_take_the_reader_down():
    """Rule 5: a report that can kill its subject -- or its reader -- is not a report."""
    stream = (
        "this is not JSON at all\n"
        "\n"
        '{"record":"diagnostic","stage":"solve"}\n'  # a record with no code
        "[1, 2, 3]\n"
        + json.dumps(l4_record("parse-minimal.json"))
        + "\n"
    )
    found = diagnostics_in_event_stream(stream)
    assert [d.code for d in found] == ["parse"]


def test_an_absent_stream_is_an_empty_list(tmp_path):
    assert read_event_stream(tmp_path / "never-written.events.jsonl") == []
    assert diagnostics_in_event_stream("") == []


def test_read_event_stream_reads_the_file(tmp_path):
    path = tmp_path / "run.events.jsonl"
    path.write_text(_stream_of(l4_record("solve-wave-capture-too-short.json")))
    assert [d.code for d in read_event_stream(path)] == ["wave-capture-too-short"]


def test_first_error_skips_a_warning():
    warning = Diagnostic.from_record(l4_record("unknown-code-from-a-newer-producer.json"))
    error = Diagnostic.from_record(l4_record("solve-lcp-ray-termination.json"))
    assert first_error([warning, error]) is error
    assert first_error([warning]) is None
    assert first_error([]) is None


# ---------------------------------------------------------------------------
# The record on a raised exception (gsim-core#156)
# ---------------------------------------------------------------------------


def test_the_record_is_read_off_a_raised_exception():
    """What `gsim_py` does: raise a ValueError with the record attached as a dict."""
    exc = ValueError("port-kind-mismatch: sum1.in2 expects a signal wire")
    exc.diagnostic = l4_record("build-port-kind-mismatch.json")
    d = diagnostic_on(exc)
    assert d is not None
    assert d.code == "port-kind-mismatch"
    assert d.where.blocks == ("sum1",)


def test_an_exception_with_no_record_yields_none_rather_than_a_guess():
    assert diagnostic_on(ValueError("invalid model JSON: expected value at line 1")) is None


def test_an_unreadable_attribute_cannot_raise_out_of_the_reader():
    exc = ValueError("something")
    exc.diagnostic = "lcp: no solution from this switch configuration"
    assert diagnostic_on(exc) is None
    exc.diagnostic = {"record": "diagnostic", "message": "no code here"}
    assert diagnostic_on(exc) is None


# ---------------------------------------------------------------------------
# The value types
# ---------------------------------------------------------------------------


def test_an_empty_where_and_when_say_nothing():
    assert Where().is_empty
    assert When().is_empty
    assert not Where(net="n_sw").is_empty
    assert not When(step=0).is_empty  # step 0 is a real step, not an absence


def test_str_is_short_and_describe_is_full():
    d = Diagnostic.from_record(l4_record("compile-retired-param.json"))
    assert str(d) == f"[compile/retired-param] {d.message}"
    rendered = d.describe()
    assert "blocks pid1" in rendered
    assert "hint:" in rendered
