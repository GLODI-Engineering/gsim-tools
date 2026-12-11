"""Tests for :mod:`gsim_tools.schematic`.

Split in two on purpose:

* The tests at the top need **no** ``gsim_py`` -- they cover the parts this module owns
  outright: the optional-dependency guard, paradigm/wire-kind inference, endpoint coercion, and
  the mapping from an L4 diagnostic ``code`` to a typed exception. These run everywhere, which is
  the point: importing this module on a machine with no Rust toolchain must work.
* The rest are marked ``gsim_py`` and skipped unless the extension is built, since they drive
  real ``gsim_py`` calls.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap

import pytest
from conftest import l4_codes, l4_record

from gsim_tools import schematic as S


def has_gsim_py() -> bool:
    try:
        import gsim_py  # noqa: F401
    except ImportError:
        return False
    return True


requires_gsim_py = pytest.mark.skipif(
    not has_gsim_py(),
    reason="gsim_py not built -- see gsim_tools.schematic's docstring for maturin instructions",
)


def binding_carries_the_l4_record() -> bool:
    """Whether the importable ``gsim_py`` attaches the L4 record to a refusal (gsim-core#156).

    Probed by provoking a real refusal, not read off a version number: the record is a
    behaviour, and this package reads it from whatever extension actually gets imported.
    """
    if not has_gsim_py():
        return False
    try:
        sch = S.Schematic("l4probe")
        sch.add("passive.resistor", id="R1", R=1.0)
        sch.add("passive.resistor", id="R1", R=2.0)
    except S.SchematicError as exc:
        return exc.diagnostic is not None
    except Exception:  # pragma: no cover - a binding too old to refuse this at all
        return False
    return False  # pragma: no cover - the duplicate id above is always refused


def binding_refuses_an_undeclared_ground_port() -> bool:
    """Whether the importable ``gsim_py`` refuses ``gnd.p`` at compile (gsim-core#204).

    Probed by behaviour, like :func:`binding_carries_the_l4_record`: before #204 a wire on any
    port of a ``routing.ground`` compiled to node ``0``, so an older extension compiles this.
    """
    if not binding_carries_the_l4_record():
        return False
    sch = S.Schematic("groundprobe")
    v = sch.add("source.voltage.dc", id="V1", V=1.0)
    gnd = sch.add("routing.ground", id="gnd")
    sch.connect(v.p, gnd.gnd)
    sch.connect(v.n, ("gnd", "p"))
    try:
        sch.compile()
    except S.SchematicError as exc:
        return exc.code == "unknown-port"
    return False


def binding_refuses_any_undeclared_port() -> bool:
    """Whether the importable ``gsim_py`` refuses a wire on *any* block's undeclared port.

    gsim-core#211 extended #204's ground-only ``unknown-port`` to every block the library can
    describe, checked before ``floating-port``. It shipped in gsim-core 0.19.0, the release
    :data:`conftest.BINDING_COMMIT` pins, so ``test_a_required_binding_is_installed_and_current``
    insists on it (#54).
    """
    if not binding_carries_the_l4_record():
        return False
    sch = S.Schematic("portprobe")
    v = sch.add("source.voltage.dc", id="V1", V=1.0)
    r = sch.add("passive.resistor", id="R1", R=1.0)
    gnd = sch.add("routing.ground", id="gnd")
    sch.connect(v.p, r.p)
    sch.connect(r["typo_port"], gnd.gnd)
    sch.connect(v.n, gnd.gnd)
    try:
        sch.compile()
    except S.SchematicError as exc:
        return exc.code == "unknown-port"
    return False


def binding_names_what_was_duplicated() -> bool:
    """Whether the importable ``gsim_py`` gives a duplicate that is not a block its own code.

    gsim-core#217 split ``duplicate`` into five codes; before it, a second sheet parameter of one
    name was ``duplicate`` like a second block id. Like :func:`binding_refuses_any_undeclared_port`
    it is in the pinned 0.19.0 release, so the required-binding test insists on it (#54).
    """
    if not binding_carries_the_l4_record():
        return False
    sch = S.Schematic("dupprobe")
    sch.add_param("Vin", 1.0)
    try:
        sch.add_param("Vin", 2.0)
    except S.SchematicError as exc:
        return exc.code == "duplicate-param"
    return False


def _add_param_twice(sch):
    sch.add_param("Vin", 1.0)
    sch.add_param("Vin", 2.0)


def _add_subckt_def_twice(sch):
    for _ in range(2):
        sch.add_subckt_def(
            {"id": "X", "name": "X", "ports": [{"id": "a", "kind": "physical-electrical"}]}
        )


def _connect_one_wire_id_twice(sch):
    r1 = sch.add("passive.resistor", id="R1", R=1.0)
    r2 = sch.add("passive.resistor", id="R2", R=1.0)
    sch.connect(r1.n, r2.p, id="w1")
    sch.connect(r1.p, r2.n, id="w1")


#: The three duplicates other than a block id that this module can provoke through its own
#: builder calls: how to provoke it, the code gsim-core#217 gives it, and the name its record
#: carries. It has no wrapper for ``declare_bus_type``, so the fourth, ``duplicate-bus-type``, is
#: provoked from a loaded document instead (gsim-core#228), by
#: ``test_a_bus_type_declared_twice_in_a_loaded_sheet_is_refused_at_compile``.
_DUPLICATES = [
    pytest.param(_add_param_twice, "duplicate-param", "Vin", id="param"),
    pytest.param(_add_subckt_def_twice, "duplicate-subckt-def", "X", id="subckt-def"),
    pytest.param(_connect_one_wire_id_twice, "duplicate-wire", "w1", id="wire"),
]


#: For the tests that assert a *typed* exception from a live call. The type comes from the
#: record's code now, so an extension built before gsim-core#156 cannot produce one -- and six
#: tests failing with "SchematicError: duplicate: ..." says that far less clearly than one does.
#: ``test_the_installed_binding_attaches_the_l4_record`` is deliberately **not** marked with
#: this: it is the one that fails, loudly, with the rebuild instruction.
requires_l4_record = pytest.mark.skipif(
    has_gsim_py() and not binding_carries_the_l4_record(),
    reason="the installed gsim_py predates gsim-core#156 and attaches no L4 record -- rebuild it",
)


def test_a_required_binding_is_installed_and_current():
    """``GSIM_REQUIRE_GSIM_PY`` turns every ``gsim_py`` skip in this file into a failure (#44).

    Each live test skips when the extension is absent or too old, which is right on a machine
    with no Rust toolchain and wrong in the CI job that built one: there, a skip would let the
    job pass by running nothing, as CI did before #44. The skips are decided by the six
    probes this test asserts, so if all six hold, none of them fires.
    """
    if not os.environ.get("GSIM_REQUIRE_GSIM_PY"):
        pytest.skip("GSIM_REQUIRE_GSIM_PY is not set, so a missing gsim_py may skip")
    assert has_gsim_py(), "GSIM_REQUIRE_GSIM_PY is set, but gsim_py does not import"
    assert binding_carries_the_l4_record(), (
        "GSIM_REQUIRE_GSIM_PY is set, but the installed gsim_py predates gsim-core#156"
    )
    assert binding_refuses_an_undeclared_ground_port(), (
        "GSIM_REQUIRE_GSIM_PY is set, but the installed gsim_py predates gsim-core#204"
    )
    assert binding_refuses_any_undeclared_port(), (
        "GSIM_REQUIRE_GSIM_PY is set, but the installed gsim_py predates gsim-core#211"
    )
    assert binding_names_what_was_duplicated(), (
        "GSIM_REQUIRE_GSIM_PY is set, but the installed gsim_py predates gsim-core#217"
    )
    assert binding_refuses_a_bus_type_declared_twice(), (
        "GSIM_REQUIRE_GSIM_PY is set, but the installed gsim_py predates gsim-core#228"
    )


# ---------------------------------------------------------------------------
# No gsim_py needed
# ---------------------------------------------------------------------------


def test_importing_the_module_never_requires_gsim_py():
    """The whole reason the gsim_py import is lazy.

    Checked in a subprocess with ``gsim_py`` forced unimportable, because on this machine it
    may well be built -- an in-process check would prove nothing. Importing
    ``gsim_tools`` itself and ``gsim_tools.schematic`` must both succeed, and so must a
    ``results``/``measure`` round trip, since keeping those usable with no Rust toolchain is
    the entire reason for the lazy import.
    """
    script = textwrap.dedent(
        """
        import sys
        sys.modules["gsim_py"] = None  # any import of it now raises ImportError
        import gsim_tools
        import gsim_tools.schematic as S
        from gsim_tools import measure, results
        trace = results.read_csv("t,V(a)\\n0,0\\n1,2\\n")
        assert measure.integ(trace.samples("V(a)")) == 1.0
        assert S.Schematic is not None
        print("ok")
        """
    )
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "ok"


def test_missing_gsim_py_raises_one_actionable_error(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "gsim_py":
            raise ImportError("no module named gsim_py")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(S.GsimPyNotAvailable) as excinfo:
        S.Schematic("x")
    message = str(excinfo.value)
    # The error has to say what to install and how, not just "ImportError".
    assert "maturin develop" in message
    assert "gsim-core" in message
    assert "gsim_tools.results" in message  # and that the rest of the package still works
    # It is also an ImportError, so an optional-feature probe can catch it generically.
    assert isinstance(excinfo.value, ImportError)


@pytest.mark.parametrize(
    ("type_", "expected"),
    [
        ("passive.resistor", "physical-network"),
        ("passive.capacitor", "physical-network"),
        ("thermal.mass", "physical-network"),
        ("routing.ground", "physical-network"),
        ("source.voltage.dc", "physical-network"),
        ("source.current.dc", "physical-network"),
        ("control.gain", "signal-flow"),
        ("power.pwm1", "signal-flow"),
        ("source.const", "signal-flow"),
        ("extensibility.pyblock", "signal-flow"),
        ("converter.sig2phys", "converter"),
        ("hierarchy.subsystem", "hierarchy"),
        ("annotation.note", "annotation"),
        # The rest of the compile registry's signal-flow families. machine.pmsm is
        # signal-flow despite modelling a physical machine: every one of its ports is
        # kind=signal (vd/vq/t_load in, id/iq/omega/theta_e out).
        ("machine.pmsm", "signal-flow"),
        ("math.fn3", "signal-flow"),
        ("math.table_lookup", "signal-flow"),
        ("logic.gate", "signal-flow"),
        ("logic.flip_flop", "signal-flow"),
        ("source.pulsewave", "signal-flow"),
        ("source.expwave", "signal-flow"),
        ("source.sffmwave", "signal-flow"),
        ("source.time", "signal-flow"),
        # A dependent source is an electrical device, like an independent one.
        ("source.dependent.vcvs", "physical-network"),
        ("source.dependent.cccs", "physical-network"),
        # goto/from are paradigm-agnostic tunnels, unlike routing.ground above.
        ("routing.goto", "routing"),
        ("routing.from", "routing"),
        # No safe default: better a clear error than a guess that fails downstream.
        ("something.unknown", None),
        ("source.mystery", None),
    ],
)
def test_paradigm_inference_matches_the_real_examples(type_, expected):
    assert S.infer_paradigm(type_) == expected


def test_endpoint_coercion_accepts_tuples_and_endpoints():
    ep = S.Endpoint("R1", "p")
    assert S._as_endpoint(ep) is ep
    assert S._as_endpoint(("R1", "p")) == ep
    assert S._as_endpoint(["R1", "p"]) == ep
    assert repr(ep) == "R1.p"
    with pytest.raises(TypeError, match="Endpoint"):
        S._as_endpoint("R1.p")


# ---------------------------------------------------------------------------
# The L4 record decides the exception type (#27)
# ---------------------------------------------------------------------------


def refusal(code: str, *, message: str = "", stage: str = "compile", **extra) -> ValueError:
    """A ``gsim_py`` refusal, shaped the way the binding shapes one.

    The message is ``"<code>: <sentence>"`` and the record is attached as a ``dict``, which is
    exactly what ``diagnostic_to_py`` in ``gsim-core/crates/gsim-py/src/lib.rs`` raises. The
    record is built here rather than scraped from the message -- that is the whole point of #27 --
    and the fixture-backed tests below use the contract's own recorded bytes instead.
    """
    exc = ValueError(f"{code}: {message or 'the engine refused this document'}")
    exc.diagnostic = {
        "record": "diagnostic",
        "stage": stage,
        "code": code,
        "severity": "error",
        "message": message or "the engine refused this document",
        **extra,
    }
    return exc


@pytest.mark.parametrize(("code", "cls"), sorted(
    (code, cls) for code, cls in S._ERROR_CLASSES.items()
), ids=lambda v: v if isinstance(v, str) else v.__name__)
def test_every_mapped_code_raises_its_own_class(code, cls):
    err = S._raise_typed(refusal(code))
    assert isinstance(err, cls)
    assert isinstance(err, S.SchematicError)
    assert err.code == code
    # The record travels with the exception, so a caller reads fields rather than the sentence.
    assert err.diagnostic is not None
    assert err.diagnostic.code == code


def test_the_recorded_refusal_carries_its_where_onto_the_exception():
    """The contract's own bytes, end to end: a record in, a typed exception with a block out."""
    record = l4_record("build-port-kind-mismatch.json")
    exc = ValueError(f"{record['code']}: {record['message']}")
    exc.diagnostic = record

    err = S._raise_typed(exc)
    assert isinstance(err, S.PortKindMismatchError)
    assert err.code == "port-kind-mismatch"
    assert err.diagnostic.where.blocks == ("sum1",)
    assert err.diagnostic.where.port == "in2"
    assert err.diagnostic.fields["found"] == "physical-electrical"
    # The sentence is carried for a person and is not what decided any of the above.
    assert err.message == f"{record['code']}: {record['message']}"


def test_a_code_with_no_class_is_a_schematic_error_carrying_the_record():
    """Rule 4 from this module's side: a code it does not special-case still arrives whole."""
    record = l4_record("compile-retired-param.json")
    exc = ValueError(f"{record['code']}: {record['message']}")
    exc.diagnostic = record

    err = S._raise_typed(exc)
    assert type(err) is S.SchematicError
    assert err.code == "retired-param"
    assert err.diagnostic.fields["param"] == "form"
    assert err.diagnostic.where.blocks == ("pid1",)


def test_a_code_from_a_newer_producer_is_neither_a_crash_nor_a_silent_success():
    err = S._raise_typed(refusal("a-code-this-consumer-has-never-heard-of"))
    assert type(err) is S.SchematicError
    assert err.code == "a-code-this-consumer-has-never-heard-of"


def test_a_refusal_with_no_record_reports_no_code_rather_than_guessing_one():
    """The keyword prefix is still on the front of the message. Nothing reads it (#27).

    A ``ValueError`` from elsewhere in the binding -- malformed JSON, say -- looks exactly like a
    refusal to a prefix parser, which is one of the reasons that parser was wrong. With no record
    there is no code, and ``None`` is the honest answer (contract rule 3).
    """
    err = S._raise_typed(ValueError("invalid model JSON: expected value at line 1"))
    assert type(err) is S.SchematicError
    assert err.code is None
    assert err.diagnostic is None
    assert err.message == "invalid model JSON: expected value at line 1"

    # Including when the message carries a real code in front of it: still not read.
    err = S._raise_typed(ValueError("port-kind-mismatch: sum1.in2 wants a signal wire"))
    assert type(err) is S.SchematicError
    assert err.code is None


def test_keyword_is_the_former_name_for_code():
    err = S._raise_typed(refusal("duplicate"))
    assert err.keyword == err.code == "duplicate"


def test_an_error_this_module_raises_itself_has_no_code():
    err = S.SchematicError("no default paradigm known for block type 'mystery.thing'")
    assert err.code is None
    assert err.diagnostic is None


# ---------------------------------------------------------------------------
# The gate that survives #17: every declared code is a decision, not an oversight
# ---------------------------------------------------------------------------


def test_every_contract_code_is_either_typed_or_deliberately_generic():
    """#17's one durable half, re-pointed at the contract instead of at scraped keywords.

    #17 observed that eleven of the binding's error keywords had no typed exception and -- the
    part worth keeping -- that *nothing said so when a twelfth landed*. It was closed into #27
    because the fifteen (now twenty-one) classes it proposed would have been built on the prose
    the record replaces. The gate is what survives, and it reads ``gsim-core``'s own
    ``codes.json``, which that repository derives from the one mapping both bindings use.

    A new code therefore lands here as a failing test naming it, which is what #17 asked for,
    and the answer to that failure is a line in :data:`S._DELIBERATELY_GENERIC` as often as it is
    a class -- rule 4 means an unmapped code already works.
    """
    stages = l4_codes()["stages"]
    declared = set(stages["build"]["codes"]) | set(stages["compile"]["codes"])
    accounted = set(S._ERROR_CLASSES) | set(S._DELIBERATELY_GENERIC)

    unaccounted = sorted(declared - accounted)
    assert not unaccounted, (
        "gsim-core declares codes this module has never looked at: "
        f"{', '.join(unaccounted)}. Map each to an exception class in _ERROR_CLASSES, or add it "
        "to _DELIBERATELY_GENERIC to say it is deliberately a plain SchematicError."
    )

    stale = sorted(accounted - declared)
    assert not stale, (
        "this module names codes the contract does not declare, so they can never be raised: "
        f"{', '.join(stale)}. A respelled or removed code is a schema_version bump upstream; "
        "re-copy tests/fixtures/l4-diagnostics/codes.json and follow it."
    )


def test_no_code_is_both_typed_and_deliberately_generic():
    assert not set(S._ERROR_CLASSES) & set(S._DELIBERATELY_GENERIC)


def test_this_module_names_only_gsim_cores_own_codes():
    """`schematic` builds and compiles documents; it never runs one, so it maps no engine code.

    Since gsim-core#207 (``schema_version`` 2), ``codes.json`` lists only what gsim-core raises
    -- the ``build`` and ``compile`` stages -- and the engine's ``solve``, ``parse`` and ``io``
    codes are declared in general-simulator's own ``solve-codes.json``. So "names no solve code"
    is now "names nothing outside gsim-core's file", and the file is checked to be that file.
    """
    codes = l4_codes()
    assert codes["schema_version"] == 2
    assert codes["producer"] == "gsim-core"
    assert set(codes["stages"]) == {"build", "compile"}
    own = {code for stage in codes["stages"].values() for code in stage["codes"]}
    assert set(S._ERROR_CLASSES) | set(S._DELIBERATELY_GENERIC) <= own


# ---------------------------------------------------------------------------
# Real gsim_py calls
# ---------------------------------------------------------------------------


@requires_gsim_py
def test_build_and_compile_an_rc_lowpass():
    sch = S.Schematic("rc", "RC low-pass")
    vin = sch.add("source.voltage.dc", id="Vin", at=(0, 0), V=5.0)
    r1 = sch.add("passive.resistor", id="R1", at=(60, 0), R=1000.0)
    c1 = sch.add("passive.capacitor", id="C1", at=(120, 0), C=1e-6)
    gnd = sch.add("routing.ground", id="gnd", at=(60, 80))

    # Wire kind is inferred -- every one of these is physical-network.
    w = sch.connect(vin.p, r1.p, net="in")
    assert w.kind == "physical-electrical"
    sch.connect(r1.n, c1.p, net="out")
    sch.connect(c1.n, gnd.gnd)
    sch.connect(vin.n, gnd.gnd)

    assert len(sch.blocks) == 4
    assert len(sch.wires) == 4
    assert "R1" in sch and sch["R1"].type == "passive.resistor"

    netlist = sch.compile()
    # `net=` named the nodes, so these are the real emitted cards.
    assert "Vin in 0 5" in netlist
    assert "R1 in out 1000" in netlist
    assert "C1 out 0 1e-6" in netlist


@requires_gsim_py
def test_compile_full_returns_notes_and_write_helper(tmp_path):
    sch = S.Schematic("rc")
    r1 = sch.add("passive.resistor", id="R1", R=1000.0)
    gnd = sch.add("routing.ground", id="gnd")
    vin = sch.add("source.voltage.dc", id="Vin", V=1.0)
    sch.connect(vin.p, r1.p)
    sch.connect(r1.n, gnd.gnd)
    sch.connect(vin.n, gnd.gnd)

    result = sch.compile_full()
    assert isinstance(result.notes, list)
    assert str(result) == result.netlist
    path = tmp_path / "out.cir"
    result.write(path)
    assert path.read_text() == result.netlist


@requires_gsim_py
def test_ids_are_assigned_when_omitted():
    sch = S.Schematic("auto")
    a = sch.add("passive.resistor", R=1.0)
    b = sch.add("passive.resistor", R=2.0)
    assert a.id and b.id and a.id != b.id
    assert sch[a.id] is a


@requires_gsim_py
def test_the_installed_binding_attaches_the_l4_record():
    """The one test that fails loudly when the extension is older than gsim-core#156.

    Everything below reads ``err.diagnostic``, so an extension built before the bindings carried
    the record would fail several tests at once for one reason. This says that reason in one
    place: the record is what this package reads, and a ``gsim_py`` that does not attach one
    needs rebuilding (``maturin develop --release`` in ``gsim-core/crates/gsim-py``).
    """
    sch = S.Schematic("dup")
    sch.add("passive.resistor", id="R1", R=1.0)
    with pytest.raises(S.SchematicError) as excinfo:
        sch.add("passive.resistor", id="R1", R=2.0)
    assert excinfo.value.diagnostic is not None, (
        "the installed gsim_py raised a refusal with no L4 record attached, so it predates "
        "gsim-core#156. Rebuild it from the sibling checkout: the typed exceptions and "
        "err.diagnostic.code both come from that record now, not from the message."
    )
    assert excinfo.value.diagnostic.stage == "build"


@requires_gsim_py
@requires_l4_record
def test_duplicate_id_raises_the_typed_exception():
    sch = S.Schematic("dup")
    sch.add("passive.resistor", id="R1", R=1.0)
    with pytest.raises(S.DuplicateIdError) as excinfo:
        sch.add("passive.resistor", id="R1", R=2.0)
    assert excinfo.value.code == "duplicate"
    # Still a ValueError-free, specific type -- the whole point of the mapping.
    assert not isinstance(excinfo.value, ValueError)


@requires_gsim_py
@requires_l4_record
def test_unknown_block_endpoint_raises_dangling_wire_error():
    sch = S.Schematic("dangle")
    r1 = sch.add("passive.resistor", id="R1", R=1.0)
    with pytest.raises(S.DanglingWireError) as excinfo:
        sch.connect(r1.n, ("NO_SUCH_BLOCK", "p"), kind="physical-electrical")
    assert excinfo.value.code == "dangling"
    # Rule 2's document half, from the producer rather than from a regex over the sentence:
    # `BuilderError::DanglingWire` records the block, so the record names it.
    assert excinfo.value.diagnostic.where.blocks == ("NO_SUCH_BLOCK",)


@requires_gsim_py
@pytest.mark.skipif(
    has_gsim_py() and not binding_refuses_any_undeclared_port(),
    reason="the installed gsim_py predates gsim-core#211, which refuses any undeclared port",
)
def test_a_mistyped_port_name_surfaces_at_compile_as_an_unknown_port():
    """Documents where a port typo actually gets caught, since it is not at connect() time.

    gsim_py validates the block id but accepts any port name on a known block, so
    ``r1.typo_port`` makes a wire to a port that does not exist. The compiler is what notices
    (gsim-core#211), and it names the typo itself -- before the real ``n`` it leaves unwired
    could be reported as floating -- along with the ports the type does declare.
    """
    sch = S.Schematic("typo")
    vin = sch.add("source.voltage.dc", id="V1", V=1.0)
    r1 = sch.add("passive.resistor", id="R1", R=1.0)
    gnd = sch.add("routing.ground", id="gnd")
    sch.connect(vin.p, r1.p)
    sch.connect(r1.typo_port, gnd.gnd)  # accepted here...
    sch.connect(vin.n, gnd.gnd)

    with pytest.raises(S.UnknownPortError) as excinfo:  # ...caught here
        sch.compile()
    record = excinfo.value.diagnostic
    assert record.where.blocks == ("R1",)
    assert record.where.port == "typo_port"
    assert "n" in record.fields["declared"]


@requires_gsim_py
@requires_l4_record
def test_a_declared_port_left_unwired_is_a_floating_port():
    """The other half of the typo above: no wrong name, just a real port nobody wired."""
    sch = S.Schematic("floating")
    vin = sch.add("source.voltage.dc", id="V1", V=1.0)
    r1 = sch.add("passive.resistor", id="R1", R=1.0)
    gnd = sch.add("routing.ground", id="gnd")
    sch.connect(vin.p, r1.p)
    sch.connect(vin.n, gnd.gnd)

    with pytest.raises(S.FloatingPortError, match=r"R1\.n"):
        sch.compile()


@requires_gsim_py
@pytest.mark.skipif(
    has_gsim_py() and not binding_refuses_an_undeclared_ground_port(),
    reason="the installed gsim_py predates gsim-core#204, which refuses gnd.p -- rebuild it",
)
def test_a_ground_wired_through_p_is_refused_at_compile_as_an_unknown_port():
    """``routing.ground`` declares one port, ``gnd`` (gsim-core#204, gsim-tools#43).

    ``connect()`` accepts the wire, as it accepts any port name on a known block; the compiler
    refuses it rather than quietly joining it to node ``0``, and the record says which ports the
    type does declare.
    """
    sch = S.Schematic("ground_p")
    vin = sch.add("source.voltage.dc", id="V1", V=1.0)
    r1 = sch.add("passive.resistor", id="R1", R=1.0)
    gnd = sch.add("routing.ground", id="gnd")
    sch.connect(vin.p, r1.p)
    sch.connect(r1.n, gnd.gnd)
    sch.connect(vin.n, gnd.p)  # accepted here...

    with pytest.raises(S.UnknownPortError) as excinfo:  # ...refused here
        sch.compile()
    record = excinfo.value.diagnostic
    assert record.code == "unknown-port"
    assert record.where.blocks == ("gnd",)
    assert record.where.port == "p"
    assert list(record.fields["declared"]) == ["gnd"]


@requires_gsim_py
@requires_l4_record
@pytest.mark.parametrize(("provoke", "code", "name"), _DUPLICATES)
def test_a_duplicate_that_is_not_a_block_is_still_a_duplicate_id_error(provoke, code, name):
    """On any binding: ``duplicate`` before gsim-core#217, its own code after, one class."""
    sch = S.Schematic("dup")
    with pytest.raises(S.DuplicateIdError) as excinfo:
        provoke(sch)
    assert excinfo.value.code in ("duplicate", code)
    assert name in excinfo.value.diagnostic.fields.values()


@requires_gsim_py
@pytest.mark.skipif(
    has_gsim_py() and not binding_names_what_was_duplicated(),
    reason="the installed gsim_py predates gsim-core#217, which names what was duplicated",
)
@pytest.mark.parametrize(("provoke", "code", "name"), _DUPLICATES)
def test_a_duplicate_says_what_it_duplicated(provoke, code, name):
    """gsim-core#217: the code says which kind, the name is in ``fields``, and no block is named."""
    sch = S.Schematic("dup")
    with pytest.raises(S.DuplicateIdError) as excinfo:
        provoke(sch)
    record = excinfo.value.diagnostic
    assert record.code == code
    assert name in record.fields.values()
    assert record.where.blocks == ()


def _sheet_declaring_meas_twice() -> str:
    """A ``.gsim_sch`` whose ``model.bus_types`` names ``meas`` twice, with two member orders.

    A creator on ``meas`` feeds a selector, so the name is used and its meaning matters. The
    builder's ``declare_bus_type`` refuses a second declaration, but a document written by hand
    or by another tool never goes through it, so this is only refused at compile.
    """

    def block(block_id, block_type, params):
        paradigm = "routing" if block_type.startswith("routing.") else "signal-flow"
        return {
            "id": block_id,
            "type": block_type,
            "paradigm": paradigm,
            "domain": "signal",
            "position": [0, 0],
            "params": params,
        }

    def wire(wire_id, src, dst, kind):
        return {
            "id": wire_id,
            "kind": kind,
            "net": None,
            "from": {"block": src[0], "port": src[1]},
            "to": {"block": dst[0], "port": dst[1]},
        }

    return json.dumps(
        {
            "schema_version": 2,
            "model": {
                "id": "top",
                "name": "Top",
                "grid": 10,
                "bus_types": [
                    {"name": "meas", "members": ["v", "i"]},
                    {"name": "meas", "members": ["i", "v"]},
                ],
                "blocks": [
                    block("v", "source.const", {"value": 1.0}),
                    block("i", "source.const", {"value": 2.0}),
                    block("mk", "routing.bus_creator", {"bus_type": "meas"}),
                    block("pick", "routing.bus_selector", {"bus_type": "meas", "select": ["i"]}),
                    block("integ", "control.integrator", {}),
                ],
                "wires": [
                    wire("w1", ("v", "out"), ("mk", "in0"), "signal"),
                    wire("w2", ("i", "out"), ("mk", "in1"), "signal"),
                    wire("w3", ("mk", "out"), ("pick", "in"), "signal-bus"),
                    wire("w4", ("pick", "out0"), ("integ", "in"), "signal"),
                ],
            },
        }
    )


def binding_refuses_a_bus_type_declared_twice() -> bool:
    """Whether the importable ``gsim_py`` refuses a bus type declared twice (gsim-core#228).

    Probed by behaviour, like the others: before #228 such a document compiled without a word.
    """
    if not binding_carries_the_l4_record():
        return False
    try:
        S.Schematic.load(_sheet_declaring_meas_twice()).compile()
    except S.SchematicError as exc:
        return exc.code == "duplicate-bus-type"
    return False


@requires_gsim_py
@pytest.mark.skipif(
    has_gsim_py() and not binding_refuses_a_bus_type_declared_twice(),
    reason="the installed gsim_py predates gsim-core#228, which refuses a bus type declared twice",
)
def test_a_bus_type_declared_twice_in_a_loaded_sheet_is_refused_at_compile():
    """gsim-core#228: ``duplicate-bus-type`` at compile, the same class as the builder's.

    The record names the type and both member lists, and no block, since a declaration is not
    one.
    """
    sch = S.Schematic.load(_sheet_declaring_meas_twice())
    with pytest.raises(S.DuplicateIdError) as excinfo:
        sch.compile()
    record = excinfo.value.diagnostic
    assert record.code == "duplicate-bus-type"
    assert record.fields["name"] == "meas"
    assert list(record.fields["first_members"]) == ["v", "i"]
    assert list(record.fields["second_members"]) == ["i", "v"]
    assert record.where.blocks == ()


@requires_gsim_py
@requires_l4_record
def test_cross_paradigm_wire_is_rejected_with_its_own_type():
    """A signal-flow output wired straight into a physical-network pin: §8.3's boundary rule."""
    sch = S.Schematic("boundary")
    k = sch.add("control.gain", id="K1", k=2.0)
    r = sch.add("passive.resistor", id="R1", R=1.0)
    assert k.paradigm == "signal-flow"
    assert r.paradigm == "physical-network"

    # Inference refuses to pick a side, because picking one would turn a real modelling
    # mistake into a confusing downstream error.
    with pytest.raises(S.SchematicError, match="different kinds"):
        sch.connect(k.out, r.p)

    # Forcing a kind gets the authoritative rejection from gsim_py itself.
    with pytest.raises(S.CrossParadigmError):
        sch.connect(k.out, r.p, kind="signal")


@requires_gsim_py
def test_signal_wires_are_inferred_between_signal_flow_blocks():
    sch = S.Schematic("sig")
    src = sch.add("source.const", id="U1", value=1.0)
    gain = sch.add("control.gain", id="K1", k=2.5)
    w = sch.connect(src.out, gain["in"])
    assert w.kind == "signal"


@requires_gsim_py
@requires_l4_record
def test_one_known_endpoint_is_enough_to_infer_a_wire_kind():
    """A raw tuple endpoint is fine as long as the other side implies a kind.

    And when the tuple names a block that does not exist, the error comes from gsim_py's own
    check, not from a guess made here -- which is the more useful message of the two.
    """
    sch = S.Schematic("partial")
    vin = sch.add("source.voltage.dc", id="V1", V=1.0)
    r1 = sch.add("passive.resistor", id="R1", R=1.0)
    w = sch.connect(vin.p, ("R1", "p"))
    assert w.kind == "physical-electrical"

    with pytest.raises(S.DanglingWireError):
        sch.connect(r1.n, ("SOMEWHERE_ELSE", "p"))


def test_no_wire_kind_can_be_inferred_between_two_bridging_blocks():
    """Both sides bridging: nothing implies a kind, so this asks rather than guessing."""
    sch = S.Schematic.__new__(S.Schematic)
    sch._blocks = {
        "CV1": S.Block(sch, "CV1", "converter.sig2phys", "converter"),
        "G1": S.Block(sch, "G1", "routing.goto", "routing"),
    }
    # routing.* defaults to physical-network, so force the paradigm-agnostic case explicitly.
    sch._blocks["G1"].paradigm = "hierarchy"
    with pytest.raises(S.SchematicError, match="both blocks bridge paradigms"):
        sch._infer_wire_kind(S.Endpoint("CV1", "out"), S.Endpoint("G1", "in"))


@requires_gsim_py
def test_set_param_and_add_param_and_remove():
    sch = S.Schematic("mutate")
    r1 = sch.add("passive.resistor", id="R1", R=1000.0)
    gnd = sch.add("routing.ground", id="gnd")
    sch.connect(r1.n, gnd.gnd)

    r1.set(R=2200.0)
    assert next(b for b in sch.model["blocks"] if b["id"] == "R1")["params"]["R"] == 2200.0

    sch.add_param("temp", 27.0)
    # Model-level params are a list of {"name", "value"} records in the document.
    assert {"name": "temp", "value": 27.0} in sch.model["params"]

    # Removing a block cascades to its wires, in the model and in the bookkeeping.
    sch.remove("R1")
    assert "R1" not in sch
    assert sch.wires == []
    assert all(b["id"] != "R1" for b in sch.model["blocks"])


@requires_gsim_py
def test_save_and_load_round_trip(tmp_path):
    sch = S.Schematic("roundtrip", "Round trip")
    vin = sch.add("source.voltage.dc", id="Vin", at=(0, 0), V=5.0)
    r1 = sch.add("passive.resistor", id="R1", at=(60, 0), R=1000.0)
    gnd = sch.add("routing.ground", id="gnd", at=(60, 80))
    sch.connect(vin.p, r1.p)
    sch.connect(r1.n, gnd.gnd)
    sch.connect(vin.n, gnd.gnd)
    original = sch.compile()

    path = tmp_path / "roundtrip.gsim_sch"
    sch.save(path)
    assert path.exists()

    loaded = S.Schematic.load(path)
    assert set(loaded.blocks) == {"Vin", "R1", "gnd"}
    assert loaded["R1"].type == "passive.resistor"
    assert len(loaded.wires) == 3
    # The real test: the reloaded document compiles to the same netlist.
    assert loaded.compile() == original


@requires_gsim_py
def test_comments_reach_the_netlist_as_comment_lines():
    sch = S.Schematic("commented")
    vin = sch.add("source.voltage.dc", id="Vin", V=5.0)
    r1 = sch.add(
        "passive.resistor",
        id="R1",
        R=1000.0,
        comment_before="series element",
        comment_after="tolerance not modeled",
    )
    gnd = sch.add("routing.ground", id="gnd")
    sch.connect(vin.p, r1.p)
    sch.connect(r1.n, gnd.gnd)
    sch.connect(vin.n, gnd.gnd)

    lines = sch.compile().splitlines()
    i = next(n for n, line in enumerate(lines) if line.startswith("R1 "))
    assert lines[i - 1] == "* series element"
    assert lines[i + 1] == "* tolerance not modeled"


@requires_gsim_py
@requires_l4_record
def test_unknown_paradigm_type_asks_for_one_instead_of_guessing():
    sch = S.Schematic("guess")
    with pytest.raises(S.SchematicError, match="no default paradigm"):
        sch.add("mystery.thing")
    # An explicit paradigm gets past this layer -- gsim-core accepts any well-formed type at
    # add_block time and only rejects an unknown one when it has to emit a card for it, so
    # that is where the typed error shows up.
    sch.add("mystery.thing", id="M1", paradigm="signal-flow")
    with pytest.raises(S.UnknownTypeError):
        sch.compile()


@requires_gsim_py
def test_context_manager_and_model_escape_hatch():
    with S.Schematic("ctx") as sch:
        sch.add("passive.resistor", id="R1", R=1.0)
        text = sch.model_json
        assert '"R1"' in text
        # replace_model puts a model built by a raw gsim_py call back in.
        sch.replace_model(text)
        assert sch.model["id"] == "ctx"


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------


def _signal_chain():
    """A small multi-layer signal-flow graph with a fan-out and a feedback wire.

    ``src -> sum -> pi -> plant``, ``pi -> monitor`` (fan-out, so one column holds two
    blocks), and ``plant -> sum`` (the feedback that makes the graph cyclic, exactly as a real
    control loop is). A two-input ``control.sum`` declares ``in0``, ``in1`` and ``out``.
    """
    sch = S.Schematic("chain", "Chain", grid=10)
    src = sch.add("source.const", id="src", value=1.0)
    junction = sch.add("control.sum", id="sum", signs=["+", "-"])
    pi = sch.add("control.gain", id="pi", k=2.0)
    plant = sch.add("control.gain", id="plant", k=0.5)
    monitor = sch.add("control.gain", id="monitor", k=1.0)
    sch.connect(src.out, junction["in0"])
    sch.connect(junction.out, pi["in"])
    sch.connect(pi.out, plant["in"])
    sch.connect(pi.out, monitor["in"])
    feedback = sch.connect(plant.out, junction["in1"])
    return sch, feedback


@requires_gsim_py
def test_the_signal_chain_is_a_sheet_the_compiler_accepts():
    """The layout tests never compile it, so this is what keeps its port names real (#50)."""
    sch, _ = _signal_chain()
    assert "sum kind=sum inputs=src,plant signs=1,-1" in sch.compile()


@requires_gsim_py
def test_layered_layout_orders_blocks_along_the_signal_flow():
    sch, feedback = _signal_chain()
    pos = sch.layered_layout(skip_wires=[feedback.id])

    assert set(pos) == {"src", "sum", "pi", "plant", "monitor"}
    # Each stage strictly further along +x than the one feeding it.
    assert pos["src"][0] < pos["sum"][0] < pos["pi"][0] < pos["plant"][0]
    # The fan-out pair shares a column and is separated vertically instead.
    assert pos["plant"][0] == pos["monitor"][0]
    assert pos["plant"][1] != pos["monitor"][1]
    # And the model itself was rewritten, not just the return value.
    by_id = {b["id"]: tuple(b["position"]) for b in sch.model["blocks"]}
    assert by_id == pos


@requires_gsim_py
def test_layered_layout_leaves_no_two_blocks_overlapping():
    sch, feedback = _signal_chain()
    size = (100, 80)
    pos = sch.layered_layout(skip_wires=[feedback.id], default_size=size)

    rects = [(x, y, x + size[0], y + size[1]) for x, y in pos.values()]
    for i, a in enumerate(rects):
        for b in rects[i + 1 :]:
            assert not (a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3])


@requires_gsim_py
def test_layered_layout_snaps_to_the_grid_and_honours_the_origin():
    sch, feedback = _signal_chain()
    pos = sch.layered_layout(skip_wires=[feedback.id], origin=(400, 200))
    assert all(x % 10 == 0 and y % 10 == 0 for x, y in pos.values())
    assert min(x for x, _ in pos.values()) == 400
    assert min(y for _, y in pos.values()) == 200


@requires_gsim_py
def test_layered_layout_can_compute_without_applying():
    sch, feedback = _signal_chain()
    before = {b["id"]: tuple(b["position"]) for b in sch.model["blocks"]}
    pos = sch.layered_layout(skip_wires=[feedback.id], apply=False)
    after = {b["id"]: tuple(b["position"]) for b in sch.model["blocks"]}
    assert after == before
    assert pos != before  # it really did compute something


@requires_gsim_py
def test_layered_layout_accepts_an_explicit_edge_list_and_per_block_sizes():
    """An edge naming a block that is not in the model is ignored, not an error."""
    sch, _ = _signal_chain()
    pos = sch.layered_layout(
        edges=[("src", "plant"), ("plant", "GHOST")],
        bboxes={"src": (40, 40), "plant": (200, 40)},
    )
    assert pos["src"][0] < pos["plant"][0]
    # Only the one real edge constrains anything; everything else lands in the first column.
    assert pos["src"][0] == pos["sum"][0] == pos["pi"][0] == pos["monitor"][0]


def _mixed_paradigm_sheet():
    """A power stage plus the control chain around it -- the normal power-electronics shape.

    ``src -> gain -> converter -> switch`` is the control chain; the switch, the source, the
    resistor and the ground are a *physical network*, joined conductively with no signal
    direction at all and with the ground node joined to two of them.
    """
    sch = S.Schematic("mixed", "Mixed", grid=10)
    gnd = sch.add("routing.ground", id="gnd")
    vdc = sch.add("source.voltage.dc", id="Vdc", V=10.0)
    sw = sch.add(
        "passive.switch.ideal", id="SW", r_on=0.1, body_g_breakdown=0.0,
        body_v_breakdown=-100.0, body_g_off=1e-9, body_v_f=0.5, body_g_on=5.0,
    )
    rload = sch.add("passive.resistor", id="R", R=10.0)
    e = "physical-electrical"
    sch.connect(vdc.p, sw.d, e)
    sch.connect(sw.s, rload.p, e)
    sch.connect(rload.n, gnd.gnd, e)
    sch.connect(vdc.n, gnd.gnd, e)

    ref = sch.add("source.const", id="ref", value=0.5)
    duty = sch.add("control.gain", id="duty", k=1.0)
    gate = sch.add("converter.sig2phys", id="gate", params={"domain": "voltage"})
    sch.connect(ref.out, duty["in"])
    sch.connect(duty.out, gate["in"])
    sch.connect(gate.out, sw.g, e)  # the paradigm boundary
    return sch


@requires_gsim_py
def test_layered_layout_without_blocks_drags_the_power_stage_into_the_first_column():
    """Why ``blocks`` exists: every block takes part, so untouched ones pile into layer 0."""
    sch = _mixed_paradigm_sheet()
    pos = sch.layered_layout(apply=False)

    assert set(pos) == {"gnd", "Vdc", "SW", "R", "ref", "duty", "gate"}
    first_column = {b for b, (x, _) in pos.items() if x == min(x for x, _ in pos.values())}
    # The control chain's own head shares its column with three power-stage blocks.
    assert {"ref", "Vdc"} <= first_column


@requires_gsim_py
def test_layered_layout_over_a_subset_leaves_every_other_block_alone():
    sch = _mixed_paradigm_sheet()
    power = {"gnd", "Vdc", "SW", "R"}
    before = {b["id"]: tuple(b["position"]) for b in sch.model["blocks"]}
    sch.set_positions({b: (500, 500) for b in power})

    control = ["ref", "duty", "gate"]
    pos = sch.layered_layout({"ref": (40, 40)}, blocks=control, apply=True)

    # Only the named blocks come back, and only they moved.
    assert set(pos) == set(control)
    assert pos["ref"][0] < pos["duty"][0] < pos["gate"][0]
    after = {b["id"]: tuple(b["position"]) for b in sch.model["blocks"]}
    assert {b: after[b] for b in power} == {b: (500, 500) for b in power}
    assert before["ref"] == (0, 0)

    # The gate wire leaves the subset, so it constrains nothing and needed no skip_wires.
    assert "SW" not in pos


@requires_gsim_py
def test_layered_layout_blocks_ignores_an_id_the_model_does_not_have():
    sch = _mixed_paradigm_sheet()
    pos = sch.layered_layout(blocks=["ref", "duty", "GHOST"], apply=False)
    assert set(pos) == {"ref", "duty"}


@requires_gsim_py
def test_layered_layout_tolerates_a_pure_cycle_without_hanging():
    sch, _ = _signal_chain()
    pos = sch.layered_layout()  # feedback wire included: the graph is cyclic
    assert len(pos) == 5


@requires_gsim_py
def test_set_positions_applies_a_nudged_layout():
    """The compute-nudge-apply workflow: layout, move one block, put it back."""
    sch, feedback = _signal_chain()
    pos = sch.layered_layout(skip_wires=[feedback.id], apply=False)
    pos["monitor"] = (pos["monitor"][0], 999)
    sch.set_positions({"monitor": pos["monitor"], "UNKNOWN": (5, 5)})  # unknown id ignored

    by_id = {b["id"]: tuple(b["position"]) for b in sch.model["blocks"]}
    assert by_id["monitor"] == pos["monitor"]
    assert by_id["src"] == (0, 0)  # untouched blocks keep what they had


@requires_gsim_py
def test_place_without_overlap_steps_around_an_occupied_spot():
    sch = S.Schematic("place", grid=10)
    sch.add("control.gain", id="a", at=(0, 0), k=1.0)
    sch.add("control.gain", id="b", at=(500, 500), k=1.0)

    # Asking for exactly where 'a' sits pushes 'b' clear of it along x, and the model moves.
    x, y = sch.place_without_overlap("b", (0, 0), size=(100, 80), default_size=(100, 80))
    assert (x, y) != (0, 0)
    assert abs(x) >= 100
    assert y == 0
    assert (
        tuple(next(b for b in sch.model["blocks"] if b["id"] == "b")["position"]) == (x, y)
    )

    # A clear spot is returned untouched, and 'vertical' moves along y instead.
    assert sch.place_without_overlap("b", (600, 300), apply=False) == (600, 300)
    _, vy = sch.place_without_overlap("b", (0, 0), axis="vertical", apply=False)
    assert vy != 0


@requires_gsim_py
def test_place_without_overlap_rejects_an_unknown_block_and_a_bad_axis():
    sch = S.Schematic("place2", grid=10)
    sch.add("control.gain", id="a", k=1.0)
    with pytest.raises(S.UnknownBlockError):
        sch.place_without_overlap("nope", (0, 0))
    with pytest.raises(S.SchematicError, match="invalid axis"):
        sch.place_without_overlap("a", (0, 0), axis="diagonal")


# ---------------------------------------------------------------------------
# The catalogue decides what a block is, not this module's guess
# ---------------------------------------------------------------------------


@requires_gsim_py
def test_a_blocks_domain_comes_from_the_catalogue_not_from_a_default():
    """GLODI-Engineering/gsim-core#15 item 4.

    ``add()`` used to hard-default ``domain="electrical"``, so every signal-flow block claimed
    a domain it does not have -- and even a passive was wrong, because the catalogue says
    ``physical-electrical``. The catalogue is the one place that knows what a component is.
    """
    sch = S.Schematic("domains")
    sch.add("signal.step", id="STEP1", before=0.0, after=1.0, t_step=0.02)
    sch.add("passive.resistor", id="R1", R=1000.0)
    sch.add("sinks.scope", id="SC1", t_window=10)

    model = json.loads(sch.model_json)
    by_id = {b["id"]: b for b in model["blocks"]}

    assert by_id["STEP1"]["domain"] == "signal"
    assert by_id["STEP1"]["paradigm"] == "signal-flow"
    assert by_id["R1"]["domain"] == "physical-electrical"
    assert by_id["R1"]["paradigm"] == "physical-network"
    assert by_id["SC1"]["domain"] == "signal"


@requires_gsim_py
def test_an_explicit_domain_still_wins():
    sch = S.Schematic("domains")
    sch.add("passive.resistor", id="R1", R=1000.0, domain="physical-thermal")
    model = json.loads(sch.model_json)
    assert model["blocks"][0]["domain"] == "physical-thermal"


@requires_gsim_py
def test_a_type_the_tables_never_knew_gets_its_paradigm_from_the_catalogue():
    """`signal.step` is in the catalogue and was in none of this module's tables.

    Before the catalogue lookup, `sch.add("signal.step", ...)` raised "no default paradigm
    known for block type 'signal.step'" and the caller had to pass one.
    """
    assert S.infer_paradigm("signal.step") == "signal-flow"
    sch = S.Schematic("inferred")
    sch.add("signal.step", id="STEP1", before=0.0, after=1.0, t_step=0.02)
    model = json.loads(sch.model_json)
    assert model["blocks"][0]["paradigm"] == "signal-flow"


# ---------------------------------------------------------------------------
# The simulation directive (#16): a sheet says how to run it
# ---------------------------------------------------------------------------

#: What the ``.gsim_sch`` document schema says about ``AnalysisTRAN``
#: (``packages/schemas/definitions/model/gsim_sch.schema.json`` in GLODI-Engineering/
#: omni-schematics), transcribed so these tests assert against the schema's requirements rather
#: than against whatever this module happens to emit. It is ``additionalProperties: false``, so
#: ALLOWED is exhaustive, not a sample.
TRAN_REQUIRED = {"id", "type", "t_end", "t_step"}
TRAN_ALLOWED = TRAN_REQUIRED | {"t_start", "uic", "sweeps"}


def assert_is_schema_valid_tran(analysis):
    """Assert ``analysis`` is a document-schema ``AnalysisTRAN``."""
    assert TRAN_REQUIRED <= set(analysis), f"missing {TRAN_REQUIRED - set(analysis)}"
    assert set(analysis) <= TRAN_ALLOWED, f"not in the schema: {set(analysis) - TRAN_ALLOWED}"
    assert analysis["type"] == "TRAN"  # a const in the schema
    assert isinstance(analysis["id"], str) and analysis["id"]  # minLength 1
    for field in ("t_start", "t_end", "t_step"):
        if field in analysis:
            # ParamValue: a number, or a string that is an expression or a param reference.
            value = analysis[field]
            assert isinstance(value, (int, float, str)) and not isinstance(value, bool)
    if "uic" in analysis:
        assert isinstance(analysis["uic"], bool)
    # Nothing is ever written as null: the schema types each field, and none of them is nullable.
    assert all(value is not None for value in analysis.values())


def test_tran_analysis_emits_exactly_what_the_document_schema_requires():
    analysis = S.tran_analysis(t_end=5e-3, t_step=1e-7)
    assert_is_schema_valid_tran(analysis)
    assert analysis == {"id": "tran", "type": "TRAN", "t_end": 5e-3, "t_step": 1e-7}


def test_tran_analysis_omits_the_optional_fields_it_was_not_given():
    """Absent, not null: ``"t_start": null`` would fail the schema where no key passes it."""
    assert set(S.tran_analysis(t_end=1e-3, t_step=1e-9)) == TRAN_REQUIRED
    full = S.tran_analysis(
        t_end=1e-3,
        t_step=1e-9,
        t_start=1e-4,
        uic=True,
        sweeps=[{"param": "R1", "values": [1.0, 2.0]}],
        id="full",
    )
    assert_is_schema_valid_tran(full)
    assert set(full) == TRAN_ALLOWED
    assert full["uic"] is True
    assert full["sweeps"] == [{"param": "R1", "values": [1.0, 2.0]}]


def test_an_integer_window_is_written_as_a_number_the_schema_accepts():
    analysis = S.tran_analysis(t_end=5, t_step=1)
    assert analysis["t_end"] == 5.0
    assert isinstance(analysis["t_end"], float)


@pytest.mark.parametrize(
    "kwargs,match",
    [
        ({"t_end": 0.0, "t_step": 1e-7}, "t_end must be positive"),
        ({"t_end": -1e-3, "t_step": 1e-7}, "t_end must be positive"),
        ({"t_end": 1e-3, "t_step": 0.0}, "t_step must be positive"),
        ({"t_end": 1e-3, "t_step": -1e-7}, "t_step must be positive"),
        ({"t_end": 1e-6, "t_step": 1e-3}, "has no steps in it"),
        ({"t_end": 1e-3, "t_step": 1e-7, "t_start": 2e-3}, "is not before t_end"),
        ({"t_end": 1e-3, "t_step": 1e-7, "t_start": -1.0}, "must not be negative"),
        ({"t_end": float("inf"), "t_step": 1e-7}, "must be finite"),
        ({"t_end": float("nan"), "t_step": 1e-7}, "must be finite"),
        ({"t_end": True, "t_step": 1e-7}, "not bool"),
        ({"t_end": None, "t_step": 1e-7}, "not NoneType"),
        ({"t_end": "5 ms", "t_step": 1e-7}, "neither a"),
        ({"t_end": 1e-3, "t_step": 1e-7, "uic": "yes"}, "uic must be a bool"),
        ({"t_end": 1e-3, "t_step": 1e-7, "sweeps": [{"values": [1.0]}]}, "at least 'param'"),
        ({"t_end": 1e-3, "t_step": 1e-7, "sweeps": "R1"}, "sequence of Sweep dicts"),
        ({"t_end": 1e-3, "t_step": 1e-7, "id": ""}, "non-empty string"),
    ],
)
def test_a_window_nothing_downstream_would_check_is_refused_here(kwargs, match):
    """``model.simulation`` is opaque to gsim-core, so this layer is the only check there is."""
    with pytest.raises(S.AnalysisError, match=match):
        S.tran_analysis(**kwargs)


def test_an_expression_or_a_param_reference_is_accepted_and_not_compared():
    """A window given symbolically type-checks; its number is not known here, so no ordering."""
    analysis = S.tran_analysis(t_end="{20*T_sw}", t_step="dt", t_start="t_settle")
    assert_is_schema_valid_tran(analysis)
    assert analysis["t_end"] == "{20*T_sw}"
    assert analysis["t_step"] == "dt"
    # The mixed case: a symbolic t_end cannot be compared to a numeric t_step, and is not.
    assert S.tran_analysis(t_end="{T}", t_step=1.0)["t_step"] == 1.0


def test_an_analysis_error_is_a_schematic_error_carrying_no_code():
    """Raised on this module's own authority, so there is no record and no code to report."""
    with pytest.raises(S.SchematicError) as excinfo:
        S.tran_analysis(t_end=0.0, t_step=1.0)
    assert isinstance(excinfo.value, S.AnalysisError)
    assert excinfo.value.code is None
    assert excinfo.value.diagnostic is None


@requires_gsim_py
def test_a_fresh_sheet_declares_no_analysis():
    """The #16 symptom, pinned: a sheet that says nothing saves ``"simulation": {}``."""
    sch = S.Schematic("bare")
    assert sch.simulation == {}
    assert sch.analyses == []
    assert sch.default_analysis is None
    assert json.loads(sch.save())["model"]["simulation"] == {}
    with pytest.raises(S.AnalysisError, match="declares no analysis"):
        sch.analysis()


def _rc_sheet(id="directive"):
    """The RC low-pass of the README, built for the directive tests."""
    sch = S.Schematic(id, "RC low-pass")
    vin = sch.add("source.voltage.dc", id="Vin", at=(0, 0), V=5.0)
    r1 = sch.add("passive.resistor", id="R1", at=(60, 0), R=1000.0)
    c1 = sch.add("passive.capacitor", id="C1", at=(120, 0), C=1e-6)
    gnd = sch.add("routing.ground", id="gnd", at=(60, 80))
    sch.connect(vin.p, r1.p, net="in")
    sch.connect(r1.n, c1.p, net="out")
    sch.connect(c1.n, gnd.gnd)
    sch.connect(vin.n, gnd.gnd)
    return sch


@requires_gsim_py
def test_a_tran_directive_survives_save_and_load(tmp_path):
    """The round trip #16 asks for: declared in Python, written to the document, read back.

    Asserted on the document *text* as well as on the reloaded object, because the point of
    the issue is what a consumer reading the file sees -- gsim-core keeps ``model.simulation``
    opaque, so nothing downstream would have put it there.
    """
    sch = _rc_sheet()
    netlist_before = sch.compile()
    assert sch.tran(t_end=5e-3, t_step=1e-7) is sch  # chainable, like set_param

    path = tmp_path / "rc.gsim_sch"
    sch.save(path)
    document = json.loads(path.read_text())
    emitted = document["model"]["simulation"]
    assert emitted["default_analysis"] == "tran"
    assert len(emitted["analyses"]) == 1
    assert_is_schema_valid_tran(emitted["analyses"][0])
    assert emitted["analyses"][0] == {
        "id": "tran",
        "type": "TRAN",
        "t_end": 5e-3,
        "t_step": 1e-7,
    }
    # default_analysis names a declared analysis -- a dangling one sends the consumer back to
    # its own default, which is the bug.
    assert emitted["default_analysis"] in [a["id"] for a in emitted["analyses"]]

    loaded = S.Schematic.load(path)
    assert loaded.simulation == sch.simulation
    assert loaded.default_analysis == "tran"
    assert loaded.analysis() == {"id": "tran", "type": "TRAN", "t_end": 5e-3, "t_step": 1e-7}
    # And it is still the same circuit: the directive is document state, not netlist state.
    assert loaded.compile() == netlist_before


@requires_gsim_py
def test_the_first_analysis_is_the_default_and_the_default_can_be_moved():
    sch = _rc_sheet("two_windows")
    sch.tran(t_end=5e-3, t_step=1e-7)
    sch.tran(t_end=50e-6, t_step=1e-9, id="zoom")
    assert [a["id"] for a in sch.analyses] == ["tran", "zoom"]
    assert sch.default_analysis == "tran"  # a second declaration does not steal it

    sch.default_analysis = "zoom"
    assert sch.default_analysis == "zoom"
    assert sch.analysis()["t_end"] == 50e-6
    assert sch.analysis("tran")["t_end"] == 5e-3

    sch.default_analysis = None  # cleared, not set to a dangling id
    assert sch.default_analysis is None
    assert "default_analysis" not in json.loads(sch.save())["model"]["simulation"]
    # With no default named, consumers run the first analysis declared; so does analysis().
    assert sch.analysis()["id"] == "tran"


@requires_gsim_py
def test_declining_the_default_and_claiming_it_later_both_work():
    sch = _rc_sheet("explicit_default")
    sch.tran(t_end=1e-3, t_step=1e-9, id="first", default=False)
    assert sch.default_analysis is None
    sch.tran(t_end=2e-3, t_step=1e-9, id="second", default=True)
    assert sch.default_analysis == "second"


@requires_gsim_py
def test_a_dangling_default_analysis_and_a_duplicate_id_are_both_refused():
    sch = _rc_sheet("refusals")
    sch.tran(t_end=1e-3, t_step=1e-9)
    with pytest.raises(S.AnalysisError, match="no analysis 'nope'"):
        sch.default_analysis = "nope"
    with pytest.raises(S.AnalysisError, match="already declared"):
        sch.tran(t_end=2e-3, t_step=1e-9)  # the same default id twice
    with pytest.raises(S.AnalysisError, match="no analysis 'nope'"):
        sch.analysis("nope")
    assert sch.simulation["default_analysis"] == "tran"
    assert len(sch.analyses) == 1  # a refusal changed nothing


@requires_gsim_py
def test_add_analysis_takes_a_hand_built_dict_and_checks_it(tmp_path):
    """A hand-built ``OP``/``DC`` dict is accepted when it is what the typed builder would make."""
    sch = _rc_sheet("op")
    sch.add_analysis({"id": "bias", "type": "OP"})
    sch.add_analysis({"id": "sweep", "type": "DC", "source": "Vin", "start": 0.0,
                      "stop": 5.0, "step": 0.1})
    assert sch.default_analysis == "bias"
    assert sch.analysis("sweep")["source"] == "Vin"

    path = tmp_path / "op.gsim_sch"
    sch.save(path)
    assert S.Schematic.load(path).simulation == sch.simulation

    with pytest.raises(S.AnalysisError, match="needs a 'type'"):
        sch.add_analysis({"id": "mystery"})
    with pytest.raises(S.AnalysisError, match="non-empty string 'id'"):
        sch.add_analysis({"type": "OP"})
    with pytest.raises(S.AnalysisError, match="must be a dict"):
        sch.add_analysis("OP")


# --- the rest of the directive (#28): OP, AC, DC, solver, initial conditions, output ---


def test_op_ac_and_dc_build_exactly_what_the_document_schema_requires():
    assert S.op_analysis() == {"id": "op", "type": "OP"}
    assert S.ac_analysis(sweep="DEC", n_points=20, f_start=10, f_end=1e6) == {
        "id": "ac",
        "type": "AC",
        "sweep": "DEC",
        "n_points": 20,
        "f_start": 10.0,
        "f_end": 1e6,
    }
    assert S.dc_analysis(source="Vin", start=0, stop=5, step=0.5, id="sweep") == {
        "id": "sweep",
        "type": "DC",
        "source": "Vin",
        "start": 0.0,
        "stop": 5.0,
        "step": 0.5,
    }
    # n_points is a count, so a whole float is written as an int.
    assert isinstance(S.ac_analysis(sweep="LIN", n_points=5.0, f_start=0, f_end=1)["n_points"], int)
    # A sweep may run down, and symbolic values are type-checked but not compared.
    assert S.dc_analysis(source="V1", start=5, stop=0, step=-1)["step"] == -1.0
    symbolic = S.ac_analysis(sweep="OCT", n_points="N", f_start="{f0/10}", f_end="f_max")
    assert symbolic["n_points"] == "N"


@pytest.mark.parametrize(
    "build,match",
    [
        (lambda: S.op_analysis(id=""), "non-empty string"),
        (lambda: S.ac_analysis(sweep="LOG", n_points=10, f_start=1, f_end=10), "one of LIN"),
        (lambda: S.ac_analysis(sweep="DEC", n_points=0, f_start=1, f_end=10), "positive whole"),
        (lambda: S.ac_analysis(sweep="DEC", n_points=2.5, f_start=1, f_end=10), "positive whole"),
        (lambda: S.ac_analysis(sweep="DEC", n_points=10, f_start=0, f_end=10), "positive for a"),
        (lambda: S.ac_analysis(sweep="LIN", n_points=10, f_start=-1, f_end=10), "non-negative"),
        (lambda: S.ac_analysis(sweep="LIN", n_points=10, f_start=10, f_end=10), "not above"),
        (lambda: S.dc_analysis(source="", start=0, stop=1, step=0.1), "source must be"),
        (lambda: S.dc_analysis(source="V1", start=0, stop=1, step=0), "must not be zero"),
        (lambda: S.dc_analysis(source="V1", start=0, stop=1, step=-0.1), "points away"),
        (lambda: S.dc_analysis(source="V1", start=0, stop=1, step=2), "no steps in it"),
        (lambda: S.dc_analysis(source="V1", start="5 V", stop=1, step=2), "neither a"),
    ],
)
def test_a_sweep_nothing_downstream_would_check_is_refused_here(build, match):
    with pytest.raises(S.AnalysisError, match=match):
        build()


def test_solver_ic_and_output_builders_write_only_what_they_were_given():
    assert S.solver_options() == {}
    assert S.solver_options(method="trap", reltol=1e-4, abstol=1) == {
        "abstol": 1.0,
        "reltol": 1e-4,
        "method": "trap",
    }
    assert S.node_ic("out", 0) == {"kind": "node", "name": "out", "value": 0.0}
    assert S.block_ic("L1", "i", "{I0}") == {
        "kind": "block",
        "block": "L1",
        "var": "i",
        "value": "{I0}",
    }
    assert S.output_options() == {}
    assert S.output_options(save_all_nodes=False, save_nodes=("out",)) == {
        "save_all_nodes": False,
        "save_nodes": ["out"],
    }


@pytest.mark.parametrize(
    "build,match",
    [
        (lambda: S.solver_options(method="euler"), "method must be one of"),
        (lambda: S.solver_options(reltol=0), "finite and positive"),
        (lambda: S.solver_options(abstol="{tol}"), "must be a number"),
        (lambda: S.solver_options(vntol=float("nan")), "finite and positive"),
        (lambda: S.solver_options(method_options=[1]), "method_options must be a dict"),
        (lambda: S.node_ic("", 0.0), "name must be"),
        (lambda: S.block_ic("L1", "", 0.0), "var must be"),
        (lambda: S.node_ic("out", None), "not NoneType"),
        (lambda: S.output_options(save_all_nodes=1), "must be a bool"),
        (lambda: S.output_options(save_nodes="out"), "sequence of names"),
        (lambda: S.output_options(save_currents=["L1", "L1"]), "twice"),
        (lambda: S.output_options(save_block_states=[""]), "every entry"),
    ],
)
def test_a_solver_ic_or_output_the_schema_would_refuse_is_refused_here(build, match):
    with pytest.raises(S.AnalysisError, match=match):
        build()


@requires_gsim_py
def test_op_ac_and_dc_are_declared_like_tran():
    sch = _rc_sheet("three_more")
    assert sch.op() is sch
    sch.ac(sweep="DEC", n_points=10, f_start=1.0, f_end=1e5)
    sch.dc(source="Vin", start=0.0, stop=5.0, step=0.5, default=True)
    assert [a["type"] for a in sch.analyses] == ["OP", "AC", "DC"]
    assert sch.default_analysis == "dc"
    assert sch.analysis("ac")["sweep"] == "DEC"


@requires_gsim_py
@pytest.mark.parametrize(
    "analysis,match",
    [
        ({"id": "x", "type": "SPECTRUM"}, "does not define"),
        ({"id": "x", "type": "OP", "t_end": 1.0}, "does not allow 't_end'"),
        ({"id": "x", "type": "AC", "sweep": "DEC", "f_start": 1.0, "f_end": 10.0}, "'n_points'"),
        ({"id": "x", "type": "DC", "source": "Vin", "start": 0, "stop": 1, "step": 0}, "zero"),
        ({"id": "x", "type": "TRAN", "t_end": 1e-3, "t_step": 1.0}, "no steps in it"),
    ],
)
def test_add_analysis_checks_a_hand_built_dict_as_its_builder_would(analysis, match):
    sch = _rc_sheet("hand_built")
    with pytest.raises(S.AnalysisError, match=match):
        sch.add_analysis(analysis)
    assert sch.simulation == {}  # a refusal wrote nothing


@requires_gsim_py
def test_a_reserved_analysis_type_passes_through_with_its_fields():
    """``NOISE`` and ``TF`` are reserved by the schema with any fields at all."""
    sch = _rc_sheet("reserved")
    sch.add_analysis({"id": "tf", "type": "TF", "output": "V(out)", "input": "Vin"})
    assert sch.analysis("tf")["output"] == "V(out)"


@requires_gsim_py
def test_solver_initial_conditions_and_output_survive_save_and_load(tmp_path):
    sch = _rc_sheet("whole_directive")
    sch.tran(t_end=5e-3, t_step=1e-7, uic=True)
    sch.set_solver(method="trap", reltol=1e-4)
    sch.set_initial_conditions([S.node_ic("out", 0.0)])
    sch.add_initial_condition({"kind": "block", "block": "C1", "var": "v", "value": 1.0})
    sch.set_output(save_nodes=["out", "in"], save_currents=["R1"])

    path = tmp_path / "whole.gsim_sch"
    sch.save(path)
    emitted = json.loads(path.read_text())["model"]["simulation"]
    assert emitted["solver"] == {"reltol": 1e-4, "method": "trap"}
    assert emitted["initial_conditions"] == [
        {"kind": "node", "name": "out", "value": 0.0},
        {"kind": "block", "block": "C1", "var": "v", "value": 1.0},
    ]
    assert emitted["output"] == {"save_nodes": ["out", "in"], "save_currents": ["R1"]}
    assert S.Schematic.load(path).simulation == sch.simulation

    # Setting replaces, and setting nothing removes the key.
    sch.set_solver(abstol=1e-9)
    assert sch.simulation["solver"] == {"abstol": 1e-9}
    sch.set_solver()
    sch.set_output()
    sch.set_initial_conditions([])
    assert set(sch.simulation) == {"analyses", "default_analysis"}


@requires_gsim_py
def test_one_net_or_state_given_two_initial_values_is_refused():
    sch = _rc_sheet("ic_twice")
    sch.set_initial_conditions([S.node_ic("out", 0.0)])
    with pytest.raises(S.AnalysisError, match="node out is given an initial condition twice"):
        sch.add_initial_condition(S.node_ic("out", 1.0))
    with pytest.raises(S.AnalysisError, match="block C1 v"):
        sch.set_initial_conditions([S.block_ic("C1", "v", 0.0), S.block_ic("C1", "v", 1.0)])
    with pytest.raises(S.AnalysisError, match="does not allow 'extra'"):
        sch.add_initial_condition({"kind": "node", "name": "in", "value": 0.0, "extra": 1})
    with pytest.raises(S.AnalysisError, match="needs 'value'"):
        sch.add_initial_condition({"kind": "node", "name": "in"})
    with pytest.raises(S.AnalysisError, match="'node' or 'block'"):
        sch.add_initial_condition({"kind": "net", "name": "in", "value": 0.0})
    assert sch.simulation["initial_conditions"] == [S.node_ic("out", 0.0)]


@requires_gsim_py
def test_an_analysis_can_be_removed_and_the_directive_cleared():
    sch = _rc_sheet("revise")
    sch.tran(t_end=1e-3, t_step=1e-9)
    sch.tran(t_end=1e-4, t_step=1e-9, id="zoom")
    sch.set_solver(method="gear")

    assert sch.remove_analysis("tran") is sch
    # Removing the default clears it rather than guessing a successor.
    assert sch.default_analysis is None
    assert [a["id"] for a in sch.analyses] == ["zoom"]
    with pytest.raises(S.AnalysisError, match="no analysis 'tran'"):
        sch.remove_analysis("tran")

    sch.remove_analysis("zoom")
    assert sch.simulation == {"solver": {"method": "gear"}}
    # The id is free again, so a sheet built in a loop can be revised in place.
    sch.tran(t_end=2e-3, t_step=1e-9)
    assert sch.default_analysis == "tran"

    assert sch.clear_simulation() is sch
    assert sch.simulation == {}
    assert json.loads(sch.save())["model"]["simulation"] == {}


@requires_gsim_py
def test_the_directive_does_not_disturb_the_rest_of_the_model():
    """Hand-written JSON goes in one key and leaves every other one alone."""
    sch = _rc_sheet("untouched")
    before = sch.model
    sch.tran(t_end=1e-3, t_step=1e-9)
    after = sch.model
    assert after["simulation"] != before["simulation"]
    del before["simulation"], after["simulation"]
    assert after == before
