"""An ergonomic Python layer over ``gsim_py`` for building ``.gsim_sch`` schematics.

``gsim_py`` (the PyO3 bindings in the sibling ``gsim-core`` repo) is deliberately stateless and
string-in/string-out: every call takes JSON text, returns JSON text, and the caller threads the
model through by hand::

    model = gsim_py.new_model("rc", "RC", 10)
    r = json.loads(gsim_py.add_block(model, json.dumps({...})))
    model = json.dumps(r["model"])

That shape is right for a thin binding and wrong for a script author. This module keeps the
model JSON in a :class:`Schematic` object and hands back real Python values::

    from gsim_tools.schematic import Schematic

    sch = Schematic("rc_lowpass", "RC low-pass")
    vin = sch.add("source.voltage.dc", id="Vin", at=(0, 0), V=5.0)
    r1 = sch.add("passive.resistor", id="R1", at=(60, 0), R=1000.0)
    c1 = sch.add("passive.capacitor", id="C1", at=(120, 0), C=1e-6)
    gnd = sch.add("routing.ground", id="gnd", at=(60, 80))

    sch.connect(vin.p, r1.p)
    sch.connect(r1.n, c1.p)
    sch.connect(c1.n, gnd.gnd)
    sch.connect(vin.n, gnd.gnd)

    netlist = sch.compile()

**This is a wrapper, not a reimplementation.** Every document operation -- validating a block
spec, assigning ids, checking a wire's paradigm and port compatibility, laying blocks out,
compiling to a netlist -- is performed by ``gsim_py``, which performs it by calling
``gsim-core``. Nothing here hand-constructs ``.gsim_sch`` JSON beyond assembling the argument
objects each ``gsim_py`` function documents. Two conveniences are genuinely added on top, and
both are overridable defaults rather than rules: paradigm inference from a block's type prefix
(see :func:`infer_paradigm`) and wire-kind inference from the two endpoints' paradigms (see
:meth:`Schematic.connect`).

**The simulation directive is the exception, deliberately.** ``model.simulation`` -- the default
analysis and the list of analyses -- is the one part of the document this module writes into the
model JSON itself, because ``gsim-core`` carries that object as *opaque* JSON (a conscious scope
boundary, stated in its ``document/model.rs`` docstring) and ``gsim_py`` therefore exposes no
function to build it. A sheet that cannot say how to run it is a sheet whose consumer has to
invent a window, which is how an editor came to run a 100 kHz converter for 10 s (issue #16).
:meth:`Schematic.tran`, :meth:`~Schematic.op`, :meth:`~Schematic.ac`, :meth:`~Schematic.dc`,
:meth:`~Schematic.add_analysis`, :meth:`~Schematic.set_solver`,
:meth:`~Schematic.set_initial_conditions` and :meth:`~Schematic.set_output` write it;
:meth:`save` emits it unchanged; :meth:`load` hands it back. The shape is the document schema's
``SimulationDirective`` and everything in it, and it is validated here rather than by the core.

**Typed errors, from the record rather than from the sentence.** ``gsim_py`` attaches the L4
diagnostic record to every refusal it raises -- ``e.diagnostic``, a ``dict`` holding a stable
``code``, the ``where`` the compiler knew and its structured ``fields`` (gsim-core#156, contract
``docs/contract/l4-diagnostics.md``). This module reads that record, puts it on the exception as
:attr:`SchematicError.diagnostic`, and raises the :class:`SchematicError` subclass registered for
its ``code``, so ``except PortKindMismatchError`` works and ``err.diagnostic.where.blocks`` says
which block to look at. The message is preserved verbatim and is for a person to read.

It used to read the ``"<keyword>: "`` prefix off the front of the message instead, which made the
wording of another repository's sentences a public API that nobody had declared. That is deleted
(gsim-tools#27): a refusal that carries no record is raised as a plain :class:`SchematicError`
with ``diagnostic`` of ``None``, which is the contract's rule 3 -- absence means the producer did
not say -- rather than a classification recovered from prose.

**Not every code has its own class, by design.** The contract's rule 4 is that an unknown code
must render rather than crash, so a code with no class here is not a gap: it arrives as a
:class:`SchematicError` carrying the full record, and a caller branches on ``err.diagnostic.code``
exactly as it would on the class. The classes are a convenience for the codes a script is most
likely to want to catch separately; ``tests/test_schematic.py`` gates the table against the
contract's own ``codes.json`` so a *new* code shows up as a failing test here rather than as a
surprise in production.

**``gsim_py`` is optional.** It is a local Rust extension built with ``maturin``, not something
on PyPI, so it is not a hard dependency. Importing this module without it is fine; the first
call that actually needs it raises :class:`GsimPyNotAvailable` explaining how to build it. That
keeps :mod:`gsim_tools.results` and :mod:`gsim_tools.measure` usable with no Rust toolchain
anywhere on the system.
"""

from __future__ import annotations

import functools
import json
import math
import re
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Union

from .diagnostics import Diagnostic, diagnostic_on

__all__ = [
    "Schematic",
    "Block",
    "Endpoint",
    "Wire",
    "CompileResult",
    "infer_paradigm",
    "tran_analysis",
    "op_analysis",
    "ac_analysis",
    "dc_analysis",
    "solver_options",
    "node_ic",
    "block_ic",
    "output_options",
    "DEFAULT_BLOCK_SIZE",
    "SchematicError",
    "GsimPyNotAvailable",
    "DuplicateIdError",
    "DanglingWireError",
    "CrossParadigmError",
    "PortReservedKindError",
    "PortKindMismatchError",
    "PortFanInOnSignalError",
    "PortDimMismatchError",
    "UnknownBlockError",
    "InvalidBlockError",
    "UnknownSubcktDefError",
    "CyclicSubcktDefError",
    "InvalidSubcktError",
    "UnknownTypeError",
    "UnknownTargetError",
    "UnknownPortError",
    "FloatingPortError",
    "UnconnectedRefError",
    "MissingParamError",
    "UnconnectedSubcktPortError",
    "UnknownVariantError",
    "VectorOutputPortError",
    "IndexedRefArityError",
    "UnresolvedFromTagError",
    "AmbiguousFromTagError",
    "CyclicFromTagError",
    "RoutingKindUnsupportedError",
    "AnalysisError",
]


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class SchematicError(Exception):
    """Base class for every failure this module reports.

    ``diagnostic`` is the L4 record the refusal carried
    (:class:`gsim_tools.diagnostics.Diagnostic`), or ``None`` when it carried none -- an older
    ``gsim_py``, or a failure this module raised on its own authority. ``code`` is the record's
    ``code``, the thing to branch on, and is ``None`` for the same reason: with no record there
    is no code, and this layer invents neither.

    ``message`` is the full original text, unmodified -- this layer classifies and never rewrites
    or truncates what the Rust error said.
    """

    def __init__(
        self,
        message: str,
        diagnostic: Diagnostic | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.diagnostic = diagnostic

    @property
    def code(self) -> str | None:
        """The record's stable ``code``, or ``None`` when there is no record."""
        return self.diagnostic.code if self.diagnostic is not None else None

    @property
    def keyword(self) -> str | None:
        """The former name for :attr:`code`, kept so existing callers keep working.

        The value is the record's own ``code`` now, not a prefix scraped off the message, so it
        says the same thing by a better route. New code should read ``code``.
        """
        return self.code


class GsimPyNotAvailable(SchematicError, ImportError):
    """``gsim_py`` is not installed, and this operation needs it.

    Also an ``ImportError``, so ``except ImportError`` around an optional-feature probe works.
    """


class AnalysisError(SchematicError):
    """A simulation directive this module refused to write: see :func:`tran_analysis`.

    The one failure class raised by this module on its own authority rather than carried out of
    ``gsim_py``, because ``model.simulation`` is opaque to the core: nothing downstream would
    reject a duplicate analysis id, an unsampleable window or a ``default_analysis`` naming no
    analysis -- the consumer would silently fall back to a default of its own, which is exactly
    the failure #16 is about.

    There is no record and so no :attr:`SchematicError.code`: this module is not a declared L4
    producer, and giving itself a code would put a name in the contract's vocabulary that the
    contract's own gate has never seen.
    """


# --- document-builder failures (gsim-py's builder_err_to_py keywords) ---


class DuplicateIdError(SchematicError):
    """A block id, wire id, ``SubcktDef`` id, sheet parameter or bus type was already declared.

    One class for five codes: ``duplicate`` (a block id) and, since gsim-core#217,
    ``duplicate-subckt-def``, ``duplicate-param``, ``duplicate-bus-type`` and ``duplicate-wire``.
    Before #217 all five arrived as ``duplicate``. ``err.code`` says which kind, and the record's
    ``fields`` name it (``id`` or ``name``); only a block id is in ``where.blocks``.
    """


class DanglingWireError(SchematicError):
    """A wire endpoint names a block or port that does not exist."""


class CrossParadigmError(SchematicError):
    """A wire tried to join two different paradigms directly.

    A ``signal`` wire and a ``physical-electrical`` wire cannot connect without a
    ``converter.*`` block between them -- the ``.gsim_sch`` format's §8.3 cross-paradigm
    boundary rule.
    """


class PortReservedKindError(SchematicError):
    """A port's kind is reserved by a later schema version and cannot be wired yet."""


class PortKindMismatchError(SchematicError):
    """The two endpoints' port kinds are incompatible (§8.1)."""


class PortFanInOnSignalError(SchematicError):
    """More than one driver was wired into a single ``signal`` input port.

    A signal-flow input takes exactly one source; joining several needs an explicit
    ``routing.merge``.
    """


class PortDimMismatchError(SchematicError):
    """The two endpoints' port dimensions differ (§8.2)."""


class UnknownBlockError(SchematicError):
    """An operation named a block id that is not in the model."""


class InvalidBlockError(SchematicError):
    """A block spec was rejected -- an invalid id or type pattern, or an invalid rotation."""


class UnknownSubcktDefError(SchematicError):
    """A ``def_ref`` names no ``SubcktDef`` in the model."""


class CyclicSubcktDefError(SchematicError):
    """The ``.SUBCKT`` definitions reference each other in a cycle."""


class InvalidSubcktError(SchematicError):
    """A ``SubcktDef`` was rejected -- an invalid id pattern or port kind."""


# --- compiler failures (gsim-py's compile_err_to_py keywords) ---


class UnknownTypeError(SchematicError):
    """The compiler has no emitter for one of the block types used."""


class UnknownTargetError(SchematicError):
    """The requested compile target is not one the compiler knows."""


class UnknownPortError(SchematicError):
    """A wire lands on a port the block's type does not declare.

    Raised at compile time (gsim-core#204), not at :meth:`Schematic.connect`, which accepts any
    port name on a known block. Today the compiler checks it for ``routing.ground``, whose one
    port is ``gnd``: ``gnd.p`` is refused here rather than silently compiled to node ``0``.
    ``err.diagnostic.fields["declared"]`` lists the ports the type does declare.
    """


class FloatingPortError(SchematicError):
    """A port that must be wired was left unconnected."""


class UnconnectedRefError(SchematicError):
    """A block referenced another block's output that is not actually wired."""


class MissingParamError(SchematicError):
    """A block is missing a parameter its emitter requires."""


class UnconnectedSubcktPortError(SchematicError):
    """A ``.SUBCKT`` instance left one of the definition's ports unwired."""


class UnknownVariantError(SchematicError):
    """A parameter selected a variant the emitter does not implement."""


class VectorOutputPortError(SchematicError):
    """A vector-valued output port was used where a scalar is required."""


class IndexedRefArityError(SchematicError):
    """An indexed reference's arity does not match the referenced port's dimension."""


class UnresolvedFromTagError(SchematicError):
    """A ``routing.from`` tag has no matching ``routing.goto``."""


class AmbiguousFromTagError(SchematicError):
    """A ``routing.from`` tag matches more than one ``routing.goto``."""


class CyclicFromTagError(SchematicError):
    """``routing.goto``/``routing.from`` tags form a cycle."""


class RoutingKindUnsupportedError(SchematicError):
    """A routing block was used on a wire kind it does not support."""


#: Maps an L4 diagnostic ``code`` -- from the ``build`` and ``compile`` stages of
#: ``gsim-core``'s ``docs/contract/codes.json``, which is derived from the one mapping both
#: bindings read -- to the exception class raised for it. A code not in this table arrives as a
#: plain :class:`SchematicError` carrying the whole record, never as a silent success and never as
#: a crash (contract rule 4). Every code is either here or in :data:`_DELIBERATELY_GENERIC`, and
#: ``tests/test_schematic.py`` fails when the contract grows one that is in neither.
_ERROR_CLASSES: dict[str, type[SchematicError]] = {
    "duplicate": DuplicateIdError,
    "duplicate-subckt-def": DuplicateIdError,
    "duplicate-param": DuplicateIdError,
    "duplicate-bus-type": DuplicateIdError,
    "duplicate-wire": DuplicateIdError,
    "dangling": DanglingWireError,
    "cross-paradigm": CrossParadigmError,
    "port-reserved-kind": PortReservedKindError,
    "port-kind-mismatch": PortKindMismatchError,
    "port-fan-in-on-signal": PortFanInOnSignalError,
    "port-dim-mismatch": PortDimMismatchError,
    "unknown-block": UnknownBlockError,
    "invalid-block": InvalidBlockError,
    "unknown-subckt-def": UnknownSubcktDefError,
    "cyclic-subckt-def": CyclicSubcktDefError,
    "invalid-subckt": InvalidSubcktError,
    "unknown-type": UnknownTypeError,
    "unknown-target": UnknownTargetError,
    "unknown-port": UnknownPortError,
    "floating-port": FloatingPortError,
    "unconnected-ref": UnconnectedRefError,
    "missing-param": MissingParamError,
    "unconnected-subckt-port": UnconnectedSubcktPortError,
    "unknown-variant": UnknownVariantError,
    "vector-output-port": VectorOutputPortError,
    "indexed-ref-arity": IndexedRefArityError,
    "unresolved-from-tag": UnresolvedFromTagError,
    "ambiguous-from-tag": AmbiguousFromTagError,
    "cyclic-from-tag": CyclicFromTagError,
    "routing-kind-unsupported": RoutingKindUnsupportedError,
}

#: Codes the contract declares that this module deliberately raises as a plain
#: :class:`SchematicError`, carrying the record. Not a backlog: the record is the API, so a class
#: per code buys a caller nothing it does not already have in ``err.diagnostic.code``, and
#: thirty-three more names nobody imports would make this module harder to read, not safer. What
#: the gate in ``tests/test_schematic.py`` insists on is that the decision was *taken* -- a code
#: in neither table is one nobody has looked at.
#:
#: Each of these is acted on by reading the record's ``fields`` (which parameter, which bus
#: member, which net) rather than by catching a distinct type; several only became possible to
#: raise after this table was last extended by hand, which is the fragility #17 was filed about.
_DELIBERATELY_GENERIC: frozenset[str] = frozenset(
    {
        # The bus vocabulary (gsim-core#166). A bus refusal names a member or a type in `fields`.
        "bus-type-mismatch",
        "cyclic-bus",
        "invalid-bus-type",
        "not-a-bus-source",
        "unknown-bus-member",
        "unknown-bus-type",
        # Parameters, ratings and promotion: the fix is always "read which parameter".
        "bad-code-build",
        "bad-initial-condition",
        "bad-params",
        "bad-promotion",
        "bad-rating",
        "pid-gain-not-a-number",
        "pid-integral-time-zero",
        "retired-param",
        "undeclared-subckt-param",
        "underivable-define",
        "wrong-number-form",
        # Grouped subsystems, flattened at compile (gsim-core#191): the record's `where` and
        # `fields` name the subsystem and the port, id or parameter that clashed.
        "subsystem-bad-param",
        "subsystem-boundary-missing",
        "subsystem-bus-type-clash",
        "subsystem-code-build-clash",
        "subsystem-duplicate-id",
        "subsystem-param-clash",
        "subsystem-subckt-def-clash",
        "subsystem-unknown-port",
        "subsystem-unsupported-content",
        "subsystem-wire-crosses-boundary",
        # Names colliding in the emitted netlist rather than in the document.
        "duplicate-name",
        "duplicate-net",
        # Measurement points, which a document declares and the compiler resolves.
        "conflicting-measurement-point",
        "measures-a-net-nothing-stamps-into",
        # References and converters that resolve to the wrong kind of thing.
        "ref-not-an-output",
        "sig2phys-drives-a-node",
    }
)


def _raise_typed(exc: Exception) -> SchematicError:
    """Translate a ``gsim_py`` ``ValueError`` into the matching typed exception.

    The class comes from the L4 record's ``code`` (``exc.diagnostic``), which ``gsim_py`` attaches
    to every refusal it raises. Nothing is read out of the message: it is carried verbatim onto
    the exception for a person, and the record is what decides the type.

    A refusal with no record -- an older ``gsim_py``, or a ``ValueError`` from somewhere else in
    the binding such as malformed JSON -- becomes a plain :class:`SchematicError` with
    ``diagnostic`` of ``None``. That is deliberately not backfilled by looking at the text: the
    ``"<code>: "`` prefix is still there on the front of the message, and reading it is exactly
    the habit gsim-tools#27 deleted, because it makes another repository's wording an undeclared
    API. No record means nobody declared a code for this failure, and saying so is the honest
    answer (contract rule 3).
    """
    message = str(exc)
    record = diagnostic_on(exc)
    if record is None:
        return SchematicError(message)
    cls = _ERROR_CLASSES.get(record.code, SchematicError)
    return cls(message, record)


# ---------------------------------------------------------------------------
# gsim_py access
# ---------------------------------------------------------------------------

#: The one statement of how to get ``gsim_py``. README.md quotes it between generated markers,
#: written by ``scripts/gen-gsim-py-recipe.py`` and checked by ``scripts/gates.sh``; every other
#: place that needs the recipe points here instead of repeating it. Change it here, then rerun
#: that script.
_GSIM_PY_HELP = """gsim_py is not installed, and gsim_tools.schematic needs it.

gsim_py is the PyO3 extension built from gsim-core's crates/gsim-py. gsim-py is published on
crates.io, but a crates.io release is source, not a wheel, so build the wheel once and install
it into the same environment as gsim-tools:

    git clone https://github.com/GLODI-Engineering/gsim-core
    cd gsim-core/crates/gsim-py
    pip install maturin
    maturin build --release
    pip install "$(ls -t ../../target/wheels/gsim_py-*.whl | head -1)"

The wheel lands in gsim-core's workspace target directory, two levels up from the crate you
build in; with an existing checkout, look in <gsim-core>/target/wheels/. In an environment made
by uv, which has no pip, use `uv pip install` for both installs.

gsim_tools.results, gsim_tools.measure, gsim_tools.diagnostics and gsim_tools.logs do not need
gsim_py at all -- only schematic building does."""


def _gsim_py() -> Any:
    """Import ``gsim_py`` on first use, with one clear, actionable error if it is missing.

    Deliberately *not* a module-level import: ``import gsim_tools.schematic`` must not fail on
    a machine with no Rust toolchain, and neither must importing :mod:`gsim_tools` itself.
    """
    try:
        import gsim_py
    except ImportError as exc:
        raise GsimPyNotAvailable(_GSIM_PY_HELP) from exc
    return gsim_py


# ---------------------------------------------------------------------------
# Paradigm inference
# ---------------------------------------------------------------------------

#: Default paradigm per block-type prefix. These follow the assignments the real
#: ``gsim-core/examples/*.py`` scripts use for each type family; ``routing.*`` is mapped to
#: ``physical-network`` because that is what those examples pass for ``routing.ground`` (the
#: format does have a paradigm-agnostic ``routing`` paradigm, but a ground pin in a real
#: circuit is wired as a physical-network block). Anything not listed here has no default and
#: must be given ``paradigm=`` explicitly -- guessing wrong would produce a confusing
#: cross-paradigm rejection later instead of a clear error now.
_PARADIGM_BY_PREFIX: dict[str, str] = {
    "passive": "physical-network",
    "thermal": "physical-network",
    "routing": "physical-network",
    "control": "signal-flow",
    "power": "signal-flow",
    "extensibility": "signal-flow",
    # Every remaining signal-flow family in the compile registry. `machine.*` is listed here
    # even though a real machine is a physical device: `machine.pmsm`'s ports are all
    # `kind=signal` (vd/vq/t_load in, id/iq/omega/theta_e out), so it is a signal-flow block.
    "machine": "signal-flow",
    "math": "signal-flow",
    "logic": "signal-flow",
    "converter": "converter",
    "hierarchy": "hierarchy",
    "annotation": "annotation",
}

#: Types whose family default does not apply. ``source.*`` splits: an independent electrical
#: source is physical-network, a signal-flow constant/waveform generator is signal-flow.
#: ``routing.goto``/``routing.from`` are paradigm-agnostic tunnels (paradigm ``routing``),
#: unlike ``routing.ground``, which the prefix default correctly calls physical-network.
_PARADIGM_BY_TYPE: dict[str, str] = {
    "source.const": "signal-flow",
    "source.step": "signal-flow",
    "source.ramp": "signal-flow",
    "source.sine": "signal-flow",
    "source.sinwave": "signal-flow",
    "source.square": "signal-flow",
    "source.pulse": "signal-flow",
    "source.pulsewave": "signal-flow",
    "source.expwave": "signal-flow",
    "source.sffmwave": "signal-flow",
    "source.time": "signal-flow",
    "routing.goto": "routing",
    "routing.from": "routing",
}


@functools.lru_cache(maxsize=1)
def _catalogue_index() -> dict[str, tuple[str, str]]:
    """``type -> (paradigm, domain)``, read from the engine's own component catalogue.

    The catalogue is the one place that knows what a component *is*; this module's tables
    below are a fallback for a machine with no ``gsim_py``, not a second opinion. Reading it
    costs one call and is cached for the process.

    Returns an empty index when ``gsim_py`` is unavailable, so an import-time caller or a
    paradigm lookup on a toolchain-less machine still works off the tables.
    """
    try:
        import gsim_py
    except ImportError:  # pragma: no cover - exercised on machines without the extension
        return {}
    try:
        catalogue = json.loads(gsim_py.catalog())
    except Exception:  # pragma: no cover - a catalogue this old has no paradigm/domain
        return {}
    index: dict[str, tuple[str, str]] = {}
    for entry in catalogue.get("components", []):
        component = entry.get("component", entry)
        type_ = component.get("id")
        paradigm = component.get("paradigm")
        domain = component.get("domain")
        if type_ and paradigm and domain:
            index[type_] = (paradigm, domain)
    return index


def infer_paradigm(type_: str) -> str | None:
    """The default paradigm for a block ``type``, or ``None`` if there is no safe default.

    A convenience so ordinary scripts need not repeat ``paradigm="physical-network"`` on every
    resistor. It is only ever a default: :meth:`Schematic.add` accepts an explicit
    ``paradigm=`` that always wins, and a type with no inferred paradigm raises a clear error
    asking for one rather than guessing.

    The engine's own catalogue is consulted first and the tables below are the fallback, so a
    type this module has never heard of still gets the paradigm it declares.
    """
    from_catalogue = _catalogue_index().get(type_)
    if from_catalogue is not None:
        return from_catalogue[0]
    if type_ in _PARADIGM_BY_TYPE:
        return _PARADIGM_BY_TYPE[type_]
    prefix = type_.split(".", 1)[0]
    if prefix == "source":
        # An electrical source (source.voltage.*, source.current.*, source.dependent.*) is
        # physical-network; anything else under source.* is a signal generator, handled by
        # _PARADIGM_BY_TYPE.
        parts = type_.split(".")
        if len(parts) >= 2 and parts[1] in ("voltage", "current", "dependent"):
            return "physical-network"
        return None
    return _PARADIGM_BY_PREFIX.get(prefix)


#: The wire kind used when both endpoints agree on a paradigm. ``converter``/``routing``/
#: ``hierarchy``/``annotation``/``spice-subckt`` blocks bridge paradigms (they have no
#: paradigm of their own for this purpose), so a wire touching one takes its kind from the
#: other endpoint.
_WIRE_KIND_BY_PARADIGM: dict[str, str] = {
    "physical-network": "physical-electrical",
    "signal-flow": "signal",
}

_BRIDGING_PARADIGMS = frozenset(
    {"converter", "routing", "hierarchy", "annotation", "spice-subckt"}
)

#: The ``(width, height)`` assumed for a block whose real size the caller did not supply to
#: :meth:`Schematic.layered_layout` or :meth:`Schematic.place_without_overlap`. The underlying
#: ``gsim_py`` functions treat an unknown block as zero-sized, which collapses a whole column
#: onto one point; a generous rectangle (roomier than the catalogue's ~40-80 unit symbols, so
#: that a long authored name has somewhere to go) is the useful default instead.
DEFAULT_BLOCK_SIZE: tuple[int, int] = (100, 80)


# ---------------------------------------------------------------------------
# The simulation directive
# ---------------------------------------------------------------------------

#: A ``ParamValue`` string is either a ``{...}`` expression or a bare reference to a named
#: model param -- the document schema's own two cases. A number is the third and commonest.
_PARAM_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _param_value(field: str, value: Any) -> float | str:
    """Coerce ``value`` to a document ``ParamValue``, or raise :class:`AnalysisError`.

    A number becomes a ``float`` (so ``t_end=5`` serializes as ``5.0`` rather than as an int
    the schema would accept but the editor would show as an integer second). A string has to be
    one of the schema's two string cases. A ``bool`` is rejected even though it is an ``int`` in
    Python, because a time of ``True`` is a mistake, not a value.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise AnalysisError(
            f"{field} must be a number, a '{{expression}}' string or a model-param name, "
            f"not {type(value).__name__}"
        )
    if isinstance(value, str):
        is_expression = value.startswith("{") and value.endswith("}") and len(value) > 2
        if not is_expression and not _PARAM_NAME_RE.match(value):
            raise AnalysisError(
                f"{field}={value!r} is neither a '{{expression}}' nor a model-param name "
                "([A-Za-z_][A-Za-z0-9_]*)"
            )
        return value
    number = float(value)
    if not math.isfinite(number):
        raise AnalysisError(f"{field} must be finite, not {value!r}")
    return number


def tran_analysis(
    *,
    t_end: float | str,
    t_step: float | str,
    t_start: float | str | None = None,
    uic: bool | None = None,
    sweeps: Sequence[dict[str, Any]] | None = None,
    id: str = "tran",
) -> dict[str, Any]:
    """Build one validated ``AnalysisTRAN`` dict -- the document schema's transient analysis.

    Needs no ``gsim_py``: it builds the object :meth:`Schematic.tran` stores, and is public so
    a caller assembling a directive by hand gets the same validation. ``id`` and ``type`` and
    the window are required by the schema; ``t_start``, ``uic`` and ``sweeps`` are optional and
    are omitted entirely when not given, rather than written as nulls the schema forbids. Those
    seven keys are all it allows (``additionalProperties: false``), which is why this takes
    named arguments rather than ``**kwargs``: a key the schema does not list invalidates the
    document.

    The window is checked for being *sampleable* as well as well-typed -- ``t_step`` positive
    and no larger than ``t_end``, ``t_start`` before ``t_end`` -- because nothing downstream
    checks it: a 10 s window on a 100 kHz converter solves, plots as a smear, and reports no
    error anywhere (GLODI-Engineering/omni-schematics#145). A value given as an expression or a
    param reference is type-checked but not compared, since its number is not known here.
    """
    analysis: dict[str, Any] = {"id": _analysis_id(id), "type": "TRAN"}
    if t_start is not None:
        analysis["t_start"] = _param_value("t_start", t_start)
    analysis["t_end"] = _param_value("t_end", t_end)
    analysis["t_step"] = _param_value("t_step", t_step)
    if uic is not None:
        if not isinstance(uic, bool):
            raise AnalysisError(f"uic must be a bool, not {type(uic).__name__}")
        analysis["uic"] = uic
    if sweeps is not None:
        analysis["sweeps"] = _sweeps(sweeps)

    end, step = analysis["t_end"], analysis["t_step"]
    start = analysis.get("t_start")
    if isinstance(end, float) and end <= 0.0:
        raise AnalysisError(f"t_end must be positive, not {end!r}")
    if isinstance(step, float):
        if step <= 0.0:
            raise AnalysisError(f"t_step must be positive, not {step!r}")
        if isinstance(end, float) and step > end:
            raise AnalysisError(
                f"t_step={step!r} is larger than t_end={end!r}: that window has no steps in it"
            )
    if isinstance(start, float):
        if start < 0.0:
            raise AnalysisError(f"t_start must not be negative, not {start!r}")
        if isinstance(end, float) and start >= end:
            raise AnalysisError(f"t_start={start!r} is not before t_end={end!r}")
    return analysis


def _analysis_id(id: Any) -> str:
    if not isinstance(id, str) or not id:
        raise AnalysisError("an analysis id must be a non-empty string")
    return id


def _sweeps(sweeps: Any) -> list[dict[str, Any]]:
    if isinstance(sweeps, (str, bytes)) or not isinstance(sweeps, Sequence):
        raise AnalysisError("sweeps must be a sequence of Sweep dicts")
    for sweep in sweeps:
        if not isinstance(sweep, dict) or "param" not in sweep:
            raise AnalysisError("every sweep must be a dict carrying at least 'param'")
    return [dict(sweep) for sweep in sweeps]


def _name(field: str, value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise AnalysisError(f"{field} must be a non-empty string, not {value!r}")
    return value


def op_analysis(*, id: str = "op") -> dict[str, Any]:
    """Build one ``AnalysisOP`` dict: the operating point, which has nothing but an ``id``."""
    return {"id": _analysis_id(id), "type": "OP"}


#: ``AnalysisAC.sweep``: points spread linearly, per decade, or per octave.
AC_SWEEPS: tuple[str, ...] = ("LIN", "DEC", "OCT")


def ac_analysis(
    *,
    sweep: str,
    n_points: int | str,
    f_start: float | str,
    f_end: float | str,
    sweeps: Sequence[dict[str, Any]] | None = None,
    id: str = "ac",
) -> dict[str, Any]:
    """Build one validated ``AnalysisAC`` dict -- a small-signal frequency sweep.

    ``sweep`` is ``"LIN"``, ``"DEC"`` or ``"OCT"``; ``n_points`` is the total for ``LIN`` and
    the count per decade or octave otherwise. Numbers are checked for being sweepable, as
    :func:`tran_analysis` checks a window: ``n_points`` a positive whole number, ``f_start``
    positive for a logarithmic sweep (``0`` is allowed for ``LIN``), and ``f_end`` above
    ``f_start``. An expression or a param reference is type-checked and not compared.
    """
    analysis: dict[str, Any] = {"id": _analysis_id(id), "type": "AC"}
    if sweep not in AC_SWEEPS:
        raise AnalysisError(f"sweep must be one of {', '.join(AC_SWEEPS)}, not {sweep!r}")
    analysis["sweep"] = sweep
    points = _param_value("n_points", n_points)
    if isinstance(points, float):
        if points < 1 or points != int(points):
            raise AnalysisError(f"n_points must be a positive whole number, not {n_points!r}")
        points = int(points)
    analysis["n_points"] = points
    analysis["f_start"] = start = _param_value("f_start", f_start)
    analysis["f_end"] = end = _param_value("f_end", f_end)
    if sweeps is not None:
        analysis["sweeps"] = _sweeps(sweeps)

    if isinstance(start, float):
        if start < 0.0 or (start == 0.0 and sweep != "LIN"):
            kind = "positive" if sweep != "LIN" else "non-negative"
            raise AnalysisError(f"f_start must be {kind} for a {sweep} sweep, not {start!r}")
    if isinstance(end, float):
        if end <= 0.0:
            raise AnalysisError(f"f_end must be positive, not {end!r}")
        if isinstance(start, float) and end <= start:
            raise AnalysisError(f"f_end={end!r} is not above f_start={start!r}")
    return analysis


def dc_analysis(
    *,
    source: str,
    start: float | str,
    stop: float | str,
    step: float | str,
    sweeps: Sequence[dict[str, Any]] | None = None,
    id: str = "dc",
) -> dict[str, Any]:
    """Build one validated ``AnalysisDC`` dict -- a source swept through operating points.

    ``source`` is the id of the source being swept. A sweep can run down as well as up, so
    ``step`` may be negative, but it must not be zero and must point from ``start`` towards
    ``stop``, or the sweep never arrives. An expression or a param reference is type-checked
    and not compared.
    """
    analysis: dict[str, Any] = {"id": _analysis_id(id), "type": "DC"}
    analysis["source"] = _name("source", source)
    analysis["start"] = first = _param_value("start", start)
    analysis["stop"] = last = _param_value("stop", stop)
    analysis["step"] = increment = _param_value("step", step)
    if sweeps is not None:
        analysis["sweeps"] = _sweeps(sweeps)

    if isinstance(increment, float):
        if increment == 0.0:
            raise AnalysisError("step must not be zero: that sweep never reaches stop")
        if isinstance(first, float) and isinstance(last, float) and first != last:
            if (last - first) * increment < 0.0:
                raise AnalysisError(
                    f"step={increment!r} points away from stop={last!r} (start={first!r})"
                )
            if abs(increment) > abs(last - first):
                raise AnalysisError(
                    f"step={increment!r} is larger than the range {first!r} to {last!r}: "
                    "that sweep has no steps in it"
                )
    return analysis


#: ``SolverOptions.method``, the document schema's enumeration.
SOLVER_METHODS: tuple[str, ...] = ("trap", "gear", "bdf", "radau", "rk45", "rk23")


def solver_options(
    *,
    method: str | None = None,
    abstol: float | None = None,
    reltol: float | None = None,
    vntol: float | None = None,
    method_options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build one validated ``SolverOptions`` dict. Every field is optional; absent ones are omitted.

    The tolerances are plain numbers in the schema (not ``ParamValue``s), so an expression is
    refused here, and each must be finite and positive: a zero tolerance cannot be met.
    """
    options: dict[str, Any] = {}
    for field, value in (("abstol", abstol), ("reltol", reltol), ("vntol", vntol)):
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise AnalysisError(f"{field} must be a number, not {type(value).__name__}")
        number = float(value)
        if not math.isfinite(number) or number <= 0.0:
            raise AnalysisError(f"{field} must be finite and positive, not {value!r}")
        options[field] = number
    if method is not None:
        if method not in SOLVER_METHODS:
            raise AnalysisError(
                f"method must be one of {', '.join(SOLVER_METHODS)}, not {method!r}"
            )
        options["method"] = method
    if method_options is not None:
        if not isinstance(method_options, dict):
            raise AnalysisError(
                f"method_options must be a dict, not {type(method_options).__name__}"
            )
        options["method_options"] = dict(method_options)
    return options


def node_ic(name: str, value: float | str) -> dict[str, Any]:
    """Build one ``ICEntryNode``: the initial voltage of the net named ``name``."""
    return {"kind": "node", "name": _name("name", name), "value": _param_value("value", value)}


def block_ic(block: str, var: str, value: float | str) -> dict[str, Any]:
    """Build one ``ICEntryBlock``: the initial value of state ``var`` of block ``block``."""
    return {
        "kind": "block",
        "block": _name("block", block),
        "var": _name("var", var),
        "value": _param_value("value", value),
    }


def _ic_entry(entry: Any) -> dict[str, Any]:
    """Re-validate an ``ICEntry`` dict through :func:`node_ic` or :func:`block_ic`."""
    if not isinstance(entry, dict):
        raise AnalysisError(f"an initial condition must be a dict, not {type(entry).__name__}")
    kind = entry.get("kind")
    allowed = {"node": {"kind", "name", "value"}, "block": {"kind", "block", "var", "value"}}
    if kind not in allowed:
        raise AnalysisError(f"an initial condition's kind must be 'node' or 'block', not {kind!r}")
    _no_extra_keys(f"a {kind} initial condition", entry, allowed[kind])
    try:
        if kind == "node":
            return node_ic(entry["name"], entry["value"])
        return block_ic(entry["block"], entry["var"], entry["value"])
    except KeyError as exc:
        raise AnalysisError(f"a {kind} initial condition needs {exc.args[0]!r}") from None


def output_options(
    *,
    save_all_nodes: bool | None = None,
    save_nodes: Sequence[str] | None = None,
    save_currents: Sequence[str] | None = None,
    save_block_states: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Build one validated ``OutputOptions`` dict: what the run should save.

    Every field is optional and an absent one is omitted. Each list holds non-empty names and
    no name twice.
    """
    options: dict[str, Any] = {}
    if save_all_nodes is not None:
        if not isinstance(save_all_nodes, bool):
            raise AnalysisError(
                f"save_all_nodes must be a bool, not {type(save_all_nodes).__name__}"
            )
        options["save_all_nodes"] = save_all_nodes
    for field, names in (
        ("save_nodes", save_nodes),
        ("save_currents", save_currents),
        ("save_block_states", save_block_states),
    ):
        if names is None:
            continue
        if isinstance(names, (str, bytes)) or not isinstance(names, Sequence):
            raise AnalysisError(f"{field} must be a sequence of names, not {names!r}")
        checked = [_name(f"every entry of {field}", name) for name in names]
        if len(set(checked)) != len(checked):
            raise AnalysisError(f"{field} names something twice: {checked!r}")
        options[field] = checked
    return options


def _no_extra_keys(what: str, given: dict[str, Any], allowed: Collection[str]) -> None:
    extra = sorted(set(given) - set(allowed))
    if extra:
        raise AnalysisError(
            f"{what} does not allow {', '.join(repr(k) for k in extra)}; "
            f"the document schema allows only {', '.join(sorted(allowed))}"
        )


#: What each analysis type's builder takes, beside ``type``. ``NOISE`` and ``TF`` are reserved
#: by the schema with any fields at all, so they have no entry and pass through unchecked.
_ANALYSIS_BUILDERS: dict[str, Any] = {
    "OP": op_analysis,
    "TRAN": tran_analysis,
    "AC": ac_analysis,
    "DC": dc_analysis,
}
_RESERVED_ANALYSES = ("NOISE", "TF")


def _validated_analysis(analysis: dict[str, Any]) -> dict[str, Any]:
    """Check a hand-built analysis dict the way its typed builder would have built it."""
    import inspect

    analysis_id = analysis.get("id")
    if not isinstance(analysis_id, str) or not analysis_id:
        raise AnalysisError("an analysis needs a non-empty string 'id'")
    type_ = analysis.get("type")
    if not isinstance(type_, str) or not type_:
        raise AnalysisError(f"analysis {analysis_id!r} needs a 'type' (OP, TRAN, AC, DC, ...)")
    if type_ in _RESERVED_ANALYSES:
        return dict(analysis)
    builder = _ANALYSIS_BUILDERS.get(type_)
    if builder is None:
        known = ", ".join([*_ANALYSIS_BUILDERS, *_RESERVED_ANALYSES])
        raise AnalysisError(
            f"analysis {analysis_id!r} has type {type_!r}, which the document schema does not "
            f"define; it defines {known}"
        )
    parameters = inspect.signature(builder).parameters
    fields = {key: value for key, value in analysis.items() if key != "type"}
    _no_extra_keys(f"a {type_} analysis", fields, parameters)
    missing = [
        name
        for name, parameter in parameters.items()
        if parameter.default is inspect.Parameter.empty and name not in fields
    ]
    if missing:
        raise AnalysisError(
            f"a {type_} analysis needs {', '.join(repr(m) for m in missing)}"
        )
    return builder(**fields)


# ---------------------------------------------------------------------------
# Value types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Endpoint:
    """One end of a wire: a block id plus a port id.

    Normally obtained as ``block.p`` or ``block["p"]`` rather than constructed directly.
    """

    block: str
    port: str

    def as_json(self) -> str:
        return json.dumps({"block": self.block, "port": self.port})

    def __repr__(self) -> str:
        return f"{self.block}.{self.port}"


#: Anything :meth:`Schematic.connect` accepts as an endpoint: an :class:`Endpoint`, or a plain
#: ``("block_id", "port_id")`` tuple for callers who never made a :class:`Block` object.
EndpointLike = Union[Endpoint, "tuple[str, str]", "Sequence[str]"]


def _as_endpoint(value: EndpointLike) -> Endpoint:
    if isinstance(value, Endpoint):
        return value
    if isinstance(value, (tuple, list)) and len(value) == 2:
        return Endpoint(str(value[0]), str(value[1]))
    raise TypeError(
        f"expected an Endpoint (e.g. r1.p) or a (block_id, port_id) pair, got {value!r}"
    )


class Block:
    """A block that has been added to a :class:`Schematic`.

    Access a port by attribute (``r1.p``) or by item (``r1["p"]``); both yield an
    :class:`Endpoint`. No port-name validation happens here -- port names are a property of the
    block's GSF contract, which this layer deliberately does not duplicate.

    Note what that means in practice: ``gsim_py``'s ``connect`` validates the *block* id (an
    unknown one is :class:`DanglingWireError`) but accepts any port name on a known block, so a
    mistyped port makes a wire to nowhere and the block's real port is then left unwired. That
    surfaces at :meth:`Schematic.compile` as :class:`FloatingPortError` naming the port that
    never got a node -- late, but specific, and from the authoritative check rather than a
    guess made here.
    """

    __slots__ = ("_schematic", "id", "paradigm", "type")

    def __init__(self, schematic: Schematic, block_id: str, type_: str, paradigm: str):
        self.id = block_id
        self.type = type_
        self.paradigm = paradigm
        self._schematic = schematic

    def port(self, name: str) -> Endpoint:
        """This block's ``name`` port as an :class:`Endpoint`."""
        return Endpoint(self.id, name)

    def __getitem__(self, name: str) -> Endpoint:
        return Endpoint(self.id, name)

    def __getattr__(self, name: str) -> Endpoint:
        if name.startswith("_"):
            raise AttributeError(name)
        return Endpoint(self.id, name)

    def set(self, **params: Any) -> Block:
        """Set one or more parameters on this block, in place. Returns ``self`` for chaining."""
        for name, value in params.items():
            self._schematic.set_param(self.id, name, value)
        return self

    def __repr__(self) -> str:
        return f"Block(id={self.id!r}, type={self.type!r}, paradigm={self.paradigm!r})"


@dataclass(frozen=True)
class Wire:
    """A wire that has been added to a :class:`Schematic`."""

    id: str
    from_: Endpoint
    to: Endpoint
    kind: str

    def __repr__(self) -> str:
        return f"Wire({self.id!r}: {self.from_!r} -> {self.to!r}, kind={self.kind!r})"


@dataclass(frozen=True)
class CompileResult:
    """The output of :meth:`Schematic.compile_full`.

    ``netlist`` is the emitted text; ``notes`` are the compiler's own info-level remarks about
    decisions it made. :meth:`Schematic.compile` returns just the netlist, since that is what
    almost every caller wants.
    """

    netlist: str
    notes: list[str]

    def __str__(self) -> str:
        return self.netlist

    def write(self, path: Any) -> None:
        """Write the netlist text to ``path``."""
        import pathlib

        pathlib.Path(path).write_text(self.netlist)


# ---------------------------------------------------------------------------
# Schematic
# ---------------------------------------------------------------------------


class Schematic:
    """A ``.gsim_sch`` schematic being built up in Python.

    Holds the model JSON that ``gsim_py``'s stateless functions thread between calls, so a
    caller never has to. Every mutating method calls straight into ``gsim_py`` and replaces the
    held model with what came back; nothing is cached or shadowed, so the object's state is
    always exactly what ``gsim-core`` last produced.

    Usable as a context manager, which is only sugar for scoping -- there is nothing to close::

        with Schematic("rc", "RC low-pass") as sch:
            r = sch.add("passive.resistor", R=1e3)
            ...
    """

    def __init__(
        self,
        id: str,
        name: str | None = None,
        grid: int = 10,
        *,
        contracts: dict[str, Any] | None = None,
    ) -> None:
        """Create an empty schematic.

        ``contracts`` is an optional ``{block type: ComponentContract}`` map. Supplying it
        makes ``gsim_py``'s per-port compatibility check resolve each endpoint's real kind and
        dim from the block's own params instead of approximating from its paradigm -- which is
        what makes :class:`PortKindMismatchError` exact and :class:`PortDimMismatchError`
        possible at all. Omitting it changes nothing that used to work: an unregistered type
        keeps the coarser check. It is passed per ``connect`` call because ``gsim_py`` is
        stateless; this object holds it so callers only build it once.
        """
        gsim_py = _gsim_py()
        self.id = id
        self.name = name if name is not None else id
        self.contracts: dict[str, Any] = dict(contracts or {})
        self._model: str = gsim_py.new_model(id, self.name, grid)
        self._blocks: dict[str, Block] = {}
        self._wires: list[Wire] = []

    # -- context manager (scoping sugar only) --------------------------------

    def __enter__(self) -> Schematic:
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    # -- state ---------------------------------------------------------------

    @property
    def model_json(self) -> str:
        """The current model as ``gsim_py``-shaped JSON text.

        The escape hatch: anything this wrapper does not cover can be done by passing this to
        ``gsim_py`` directly and feeding the result back through :meth:`replace_model`.
        """
        return self._model

    @property
    def model(self) -> dict[str, Any]:
        """The current model as a parsed Python dict (a fresh copy on every access)."""
        return json.loads(self._model)

    def replace_model(self, model_json: str) -> None:
        """Replace the held model with ``model_json`` -- the counterpart to :attr:`model_json`.

        Used after calling a ``gsim_py`` function this wrapper does not expose. Block and wire
        bookkeeping is *not* re-derived, so ids this object never saw will not appear in
        :attr:`blocks`; the model itself is always authoritative.
        """
        self._model = model_json

    @property
    def blocks(self) -> dict[str, Block]:
        """Blocks added through this object, by id."""
        return dict(self._blocks)

    @property
    def wires(self) -> list[Wire]:
        """Wires added through this object, in creation order."""
        return list(self._wires)

    def __getitem__(self, block_id: str) -> Block:
        try:
            return self._blocks[block_id]
        except KeyError:
            raise KeyError(
                f"no block {block_id!r} in this schematic; have: "
                f"{', '.join(sorted(self._blocks))}"
            ) from None

    def __contains__(self, block_id: str) -> bool:
        return block_id in self._blocks

    def __repr__(self) -> str:
        return (
            f"Schematic(id={self.id!r}, blocks={len(self._blocks)}, "
            f"wires={len(self._wires)})"
        )

    # -- building ------------------------------------------------------------

    def add(
        self,
        type: str,
        *,
        id: str | None = None,
        at: tuple[int, int] = (0, 0),
        paradigm: str | None = None,
        domain: str | None = None,
        rotation: int = 0,
        mirror: str | None = None,
        fidelity: str | None = None,
        label: str | None = None,
        ic: dict[str, Any] | None = None,
        comment_before: str | Sequence[str] | None = None,
        comment_after: str | Sequence[str] | None = None,
        params: dict[str, Any] | None = None,
        **param_kwargs: Any,
    ) -> Block:
        """Add a block and return it.

        ``type`` is a ``.gsim_sch`` block type such as ``"passive.resistor"``. Parameters may
        be given as keyword arguments (``sch.add("passive.resistor", R=1e3)``) or, when a
        parameter name would collide with one of this method's own keywords, in the explicit
        ``params=`` dict; the two are merged with ``params=`` taking precedence.

        ``at`` is the block's ``(x, y)`` position on the grid. Position matters for the saved
        document and for layout, not for the compiled netlist, so a script that only wants a
        netlist can leave every block at the default and call :meth:`auto_arrange` -- or not
        bother at all.

        ``id`` is optional; ``gsim_py`` assigns one when it is omitted, and the assigned id is
        what the returned :class:`Block` carries. ``paradigm`` and ``domain`` both default to
        what the engine's catalogue declares for the type -- a `signal-flow` block gets
        ``domain="signal"``, a passive gets ``"physical-electrical"`` -- falling back to
        :func:`infer_paradigm`'s tables and then to ``"physical-electrical"`` for a type the
        catalogue does not carry.

        ``ic`` is a ``{name: value}`` map of initial conditions (a ``.gsim_sch`` block's ``ic``
        field is a map, not a scalar -- ``ic={"V": 0.0}`` on a capacitor, not ``ic=0.0``).

        ``comment_before``/``comment_after`` are authoring comments emitted as ``*``-prefixed
        SPICE comment lines immediately above/below this block's card(s); a single string
        containing newlines becomes several comment lines.

        Raises :class:`DuplicateIdError`, :class:`InvalidBlockError`, or another
        :class:`SchematicError` subclass on rejection.
        """
        gsim_py = _gsim_py()

        declared = _catalogue_index().get(type)
        resolved_paradigm = paradigm or infer_paradigm(type)
        if resolved_paradigm is None:
            raise SchematicError(
                f"no default paradigm known for block type {type!r} -- pass "
                "paradigm='physical-network' / 'signal-flow' / 'converter' / 'routing' / "
                "'hierarchy' / 'annotation' / 'spice-subckt' explicitly"
            )

        # The domain is the component's own, not a guess from its paradigm: the catalogue
        # says `physical-electrical` for a passive and `signal` for a signal-flow block, and a
        # hard default of "electrical" here made every signal-flow block claim a domain it does
        # not have. See GLODI-Engineering/gsim-core#15 item 4.
        resolved_domain = domain or (declared[1] if declared else None)
        if resolved_domain is None:
            resolved_domain = (
                "signal" if resolved_paradigm == "signal-flow" else "physical-electrical"
            )

        merged: dict[str, Any] = dict(param_kwargs)
        merged.update(params or {})

        spec: dict[str, Any] = {
            "type": type,
            "paradigm": resolved_paradigm,
            "domain": resolved_domain,
            "position": list(at),
            "rotation": rotation,
            "params": merged,
        }
        if id is not None:
            spec["id"] = id
        for key, value in (
            ("mirror", mirror),
            ("fidelity", fidelity),
            ("label", label),
            ("ic", ic),
            ("comment_before", comment_before),
            ("comment_after", comment_after),
        ):
            if value is not None:
                spec[key] = value

        try:
            raw = gsim_py.add_block(self._model, json.dumps(spec))
        except ValueError as exc:
            raise _raise_typed(exc) from exc

        result = json.loads(raw)
        self._model = json.dumps(result["model"])
        block = Block(self, result["block_id"], type, resolved_paradigm)
        self._blocks[block.id] = block
        return block

    def connect(
        self,
        from_: EndpointLike,
        to: EndpointLike,
        kind: str | None = None,
        *,
        id: str | None = None,
        net: str | None = None,
        label: str | None = None,
        pinned: bool | None = None,
        waypoints: Sequence[Sequence[int]] | None = None,
    ) -> Wire:
        """Wire two endpoints together and return the resulting :class:`Wire`.

        Endpoints may be :class:`Endpoint` objects (``r1.n``) or ``("R1", "n")`` pairs.

        ``kind`` defaults to the wire kind implied by the two blocks' paradigms:
        ``physical-electrical`` between two ``physical-network`` blocks, ``signal`` between two
        ``signal-flow`` blocks, and the non-bridging side's kind when one endpoint is a
        bridging block (``converter.*``, ``routing.*``, a subckt instance). If the two sides
        disagree, no kind is inferred and one must be given -- inferring here would only pick a
        side and turn a real cross-paradigm mistake into a confusing downstream error.

        Raises :class:`DanglingWireError` for an endpoint that does not exist,
        :class:`CrossParadigmError` for a paradigm boundary crossed without a converter,
        :class:`PortKindMismatchError` / :class:`PortDimMismatchError` /
        :class:`PortFanInOnSignalError` for the per-port §8.1/§8.2 rules.
        """
        gsim_py = _gsim_py()
        a, b = _as_endpoint(from_), _as_endpoint(to)
        resolved_kind = kind or self._infer_wire_kind(a, b)

        opts: dict[str, Any] = {}
        if id is not None:
            opts["id"] = id
        if net is not None:
            opts["net"] = net
        if label is not None:
            opts["label"] = label
        if pinned is not None:
            opts["pinned"] = pinned
        opts["waypoints"] = [list(p) for p in (waypoints or [])]

        try:
            raw = gsim_py.connect(
                self._model,
                a.as_json(),
                b.as_json(),
                resolved_kind,
                json.dumps(opts),
                json.dumps(self.contracts) if self.contracts else None,
            )
        except ValueError as exc:
            raise _raise_typed(exc) from exc

        result = json.loads(raw)
        self._model = json.dumps(result["model"])
        wire = Wire(result["wire_id"], a, b, resolved_kind)
        self._wires.append(wire)
        return wire

    def connect_all(
        self, pairs: Iterable[tuple[EndpointLike, EndpointLike]], kind: str | None = None
    ) -> list[Wire]:
        """Make several wires in one call. Sugar over :meth:`connect`, same semantics."""
        return [self.connect(a, b, kind) for a, b in pairs]

    def _infer_wire_kind(self, a: Endpoint, b: Endpoint) -> str:
        """The wire kind implied by two endpoints' blocks' paradigms.

        A bridging block (converter/routing/hierarchy/annotation/spice-subckt) contributes no
        kind of its own, so the other end decides -- and so does a block this object never
        added, since there is nothing to read a paradigm from. When one side still implies a
        kind, that is used and ``gsim_py`` gets the final say (an endpoint naming a block that
        does not exist comes back as :class:`DanglingWireError` from the authoritative check,
        which is a better error than anything invented here). Only when *no* side implies a
        kind, or the two disagree, is a "pass kind=" error raised.
        """
        kinds: set[str] = set()
        unknown: list[str] = []
        for endpoint in (a, b):
            block = self._blocks.get(endpoint.block)
            if block is None:
                unknown.append(endpoint.block)
                continue
            if block.paradigm in _BRIDGING_PARADIGMS:
                continue
            wire_kind = _WIRE_KIND_BY_PARADIGM.get(block.paradigm)
            if wire_kind is not None:
                kinds.add(wire_kind)

        if len(kinds) == 1:
            return next(iter(kinds))
        if unknown:
            raise SchematicError(
                f"cannot infer a wire kind: block(s) {', '.join(sorted(unknown))} were not "
                "added through this Schematic -- pass kind='physical-electrical' or "
                "kind='signal' explicitly"
            )
        if not kinds:
            raise SchematicError(
                f"cannot infer a wire kind between {a!r} and {b!r}: both blocks bridge "
                "paradigms, so neither implies one -- pass kind= explicitly"
            )
        raise SchematicError(
            f"cannot infer a wire kind between {a!r} and {b!r}: they imply different kinds "
            f"({', '.join(sorted(kinds))}) -- a paradigm boundary needs a converter.* block, "
            "or pass kind= explicitly if that is really what you mean"
        )

    def set_param(self, block_id: str, name: str, value: Any) -> Schematic:
        """Set one parameter on one block. Returns ``self`` for chaining."""
        gsim_py = _gsim_py()
        try:
            self._model = gsim_py.set_param(
                self._model, block_id, name, json.dumps(value)
            )
        except ValueError as exc:
            raise _raise_typed(exc) from exc
        return self

    def add_param(self, name: str, value: Any) -> Schematic:
        """Add a model-level (schematic-wide) parameter. Returns ``self`` for chaining."""
        gsim_py = _gsim_py()
        try:
            self._model = gsim_py.add_model_param(self._model, name, json.dumps(value))
        except ValueError as exc:
            raise _raise_typed(exc) from exc
        return self

    def remove(self, block_id: str) -> Schematic:
        """Remove a block, cascading to every wire touching it. Returns ``self``."""
        gsim_py = _gsim_py()
        self._model = gsim_py.remove_block(self._model, block_id)
        self._blocks.pop(block_id, None)
        self._wires = [
            w for w in self._wires if block_id not in (w.from_.block, w.to.block)
        ]
        return self

    # -- subcircuits ---------------------------------------------------------

    def add_subckt_def(self, definition: dict[str, Any]) -> str:
        """Add a reusable ``.SUBCKT`` definition; returns its assigned id.

        ``definition`` is a ``SubcktDef`` dict -- ``{"id", "name", "ports": [{"id", "kind"}],
        "params"?, "blocks"?, "wires"?, "instances"?}``, exactly the shape ``gsim_py``'s
        ``add_subckt_def`` documents. Passed through unchanged.
        """
        gsim_py = _gsim_py()
        try:
            raw = gsim_py.add_subckt_def(self._model, json.dumps(definition))
        except ValueError as exc:
            raise _raise_typed(exc) from exc
        result = json.loads(raw)
        self._model = json.dumps(result["model"])
        return result["def_id"]

    def instantiate_subckt(
        self,
        def_ref: str,
        *,
        id: str | None = None,
        at: tuple[int, int] = (0, 0),
        rotation: int = 0,
        domain: str | None = None,
        params: dict[str, Any] | None = None,
        label: str | None = None,
    ) -> Block:
        """Instantiate a ``SubcktDef`` as a top-level block; returns it.

        The created block's wireable ports are exactly the referenced definition's
        ``ports[].id`` list -- wire them with ordinary :meth:`connect` calls. Its paradigm is
        ``spice-subckt``, which bridges paradigms, so wires touching it take their kind from
        the other end (or from an explicit ``kind=``).
        """
        gsim_py = _gsim_py()
        spec: dict[str, Any] = {
            "def_ref": def_ref,
            "position": list(at),
            "rotation": rotation,
        }
        if id is not None:
            spec["id"] = id
        if domain is not None:
            spec["domain"] = domain
        if params is not None:
            spec["params"] = params
        if label is not None:
            spec["label"] = label
        try:
            raw = gsim_py.instantiate_subckt(self._model, json.dumps(spec))
        except ValueError as exc:
            raise _raise_typed(exc) from exc
        result = json.loads(raw)
        self._model = json.dumps(result["model"])
        block = Block(self, result["block_id"], f"subckt:{def_ref}", "spice-subckt")
        self._blocks[block.id] = block
        return block

    # -- layout --------------------------------------------------------------

    def auto_arrange(
        self,
        bboxes: dict[str, tuple[int, int]] | None = None,
        column_gap: int = 40,
        row_gap: int = 40,
    ) -> Schematic:
        """Rewrite every block's position by ``gsim_py``'s own auto-arrange. Returns ``self``.

        ``bboxes`` maps block id to ``(width, height)``; a block missing from the map is
        treated as zero-sized, as ``gsim_py.auto_arrange`` itself does. Sizes come from
        evaluating each block's GSF contract, which this layer does not do for you -- pass what
        you have, or nothing if approximate placement is fine.
        """
        gsim_py = _gsim_py()
        self._model = gsim_py.auto_arrange(
            self._model,
            json.dumps({k: list(v) for k, v in (bboxes or {}).items()}),
            column_gap,
            row_gap,
        )
        return self

    def _sized_blocks(
        self,
        bboxes: dict[str, tuple[int, int]] | None,
        default_size: tuple[int, int],
        only: Collection[str] | None = None,
    ) -> list[tuple[str, tuple[int, int]]]:
        """``(block id, (w, h))`` for every block in the *model*, in document order.

        The model is authoritative rather than :attr:`blocks`, so a schematic loaded from disk
        or rebuilt through :meth:`replace_model` lays out just as well as one built here.

        ``only`` restricts the result to those ids (document order is preserved); an id in
        ``only`` that the model does not have is simply absent from the result.
        """
        sizes = dict(bboxes or {})
        wanted = None if only is None else set(only)
        return [
            (b["id"], tuple(sizes.get(b["id"], default_size)))  # type: ignore[misc]
            for b in json.loads(self._model)["blocks"]
            if wanted is None or b["id"] in wanted
        ]

    def set_positions(self, positions: dict[str, tuple[int, int]]) -> Schematic:
        """Move the named blocks to ``{block id: (x, y)}``. Returns ``self``.

        The other half of the compute-nudge-apply workflow: take what
        :meth:`layered_layout` returns (with ``apply=False``), adjust the few blocks whose
        visual grouping the layerer cannot know, and put the result back. Blocks not named
        keep their positions; an id the model does not have is ignored.
        """
        self._apply_positions(positions)
        return self

    def _apply_positions(self, positions: dict[str, tuple[int, int]]) -> None:
        """Write ``positions`` into the held model; blocks not mentioned keep theirs."""
        model = json.loads(self._model)
        for block in model["blocks"]:
            pos = positions.get(block["id"])
            if pos is not None:
                block["position"] = [int(pos[0]), int(pos[1])]
        self._model = json.dumps(model)

    def layered_layout(
        self,
        bboxes: dict[str, tuple[int, int]] | None = None,
        *,
        blocks: Collection[str] | None = None,
        default_size: tuple[int, int] = DEFAULT_BLOCK_SIZE,
        column_gap: int = 80,
        row_gap: int = 60,
        grid: int | None = None,
        edges: Sequence[tuple[str, str]] | None = None,
        skip_wires: Collection[str] = (),
        origin: tuple[int, int] = (0, 0),
        apply: bool = True,
    ) -> dict[str, tuple[int, int]]:
        """Lay the schematic out left-to-right by signal-flow depth, and return the positions.

        Wraps ``gsim_py.layered_layout``: a longest-path (Sugiyama-style) layering over the
        wire graph via Kahn's algorithm. Every block is assigned a layer one past the deepest
        block that feeds it; layers become columns ordered along +x, and the blocks within a
        column are stacked down +y in document order. It guarantees a left-to-right reading
        order and no overlap; it does *not* minimise wire crossings, and a feedback loop (a
        cycle) leaves its members at whatever layer Kahn's algorithm had reached — both are
        the underlying algorithm's documented, deliberate limits.

        Unlike :meth:`auto_arrange` -- which is the same algorithm, but always over *all* the
        model's wires, and which only mutates the model -- this method:

        * **returns the positions** as ``{block id: (x, y)}``, so a caller can inspect them,
          nudge the few blocks whose grouping a generic layerer cannot know, and feed the
          result back (``apply=False`` computes without touching the model);
        * lets the **edge set be chosen**. That matters for a control loop: feedback wires make
          cycles, and the layering is only meaningful over the forward path. Name the feedback
          wires in ``skip_wires`` (wire ids) or pass ``edges`` -- ``[(from_block, to_block),
          ...]`` -- outright;
        * gives every block a **real default size** (:data:`DEFAULT_BLOCK_SIZE`) instead of
          treating an unmeasured block as a zero-sized point, which is what makes the vertical
          stacking inside a column actually clear;
        * snaps to the **model's own grid** by default and can be offset by ``origin``;
        * lets the **laid-out set be chosen** with ``blocks``.

        ``blocks`` is the crux for a mixed-paradigm sheet. Layering is a *signal-flow* notion:
        blocks are ordered by how deep they sit in a directed chain. A physical network has no
        such direction -- its wires are conductive joins and its ground node is joined to half
        the circuit -- so a power stage cannot be layered, only drawn. But a power-electronics
        schematic is normally *both*: a power stage plus the control loop around it. Without
        ``blocks`` every block in the model takes part, and each one the chosen edges never
        touch lands in layer 0, so laying out the control chain of a buck converter drags its
        seven power-stage blocks into the chain's first column and leaves a hole where they
        were. Naming just the control blocks lays out that sub-sheet and leaves every other
        block exactly where it was; edges to a non-member are dropped along with it, so the
        gate wire down into the switch needs no separate ``skip_wires`` entry. Place the rest
        with :meth:`set_positions` or :meth:`place_without_overlap`.

        ``bboxes`` maps block id to ``(width, height)``; sizes come from evaluating each
        block's GSF contract, which this layer does not do for you. ``column_gap``/``row_gap``
        are the clear space between columns/rows, on top of the block sizes.
        """
        gsim_py = _gsim_py()
        model = json.loads(self._model)
        sized = self._sized_blocks(bboxes, default_size, blocks)
        known = {block_id for block_id, _ in sized}

        if edges is None:
            skipped = set(skip_wires)
            edges = [
                (w["from"]["block"], w["to"]["block"])
                for w in model["wires"]
                if w["id"] not in skipped
            ]
        pairs = [(a, b) for a, b in edges if a in known and b in known and a != b]

        raw = gsim_py.layered_layout(
            json.dumps([{"id": i, "w": s[0], "h": s[1]} for i, s in sized]),
            json.dumps([list(e) for e in pairs]),
            column_gap,
            row_gap,
            model["grid"] if grid is None else grid,
        )
        positions = {
            block_id: (int(xy[0]) + origin[0], int(xy[1]) + origin[1])
            for block_id, xy in json.loads(raw).items()
        }
        if apply:
            self._apply_positions(positions)
        return positions

    def place_without_overlap(
        self,
        block_id: str,
        at: tuple[int, int],
        *,
        size: tuple[int, int] | None = None,
        bboxes: dict[str, tuple[int, int]] | None = None,
        default_size: tuple[int, int] = DEFAULT_BLOCK_SIZE,
        axis: str = "horizontal",
        margin: int = 20,
        grid: int | None = None,
        apply: bool = True,
    ) -> tuple[int, int]:
        """Move ``block_id`` to the free spot nearest ``at``, and return that ``(x, y)``.

        Wraps ``gsim_py.place_without_overlap``: starting at ``at``, it steps outward in both
        directions along ``axis`` (``"horizontal"`` or ``"vertical"``) in grid-sized steps
        until the block's rectangle clears every *other* block's rectangle by ``margin``. The
        incremental counterpart to :meth:`layered_layout` -- "drop this one block in near
        here" while building a schematic up, rather than arranging the whole sheet.

        The rectangles it avoids are the other blocks' current positions in the model, sized
        from ``bboxes`` (or ``default_size``); ``size`` is this block's own size, defaulting to
        its ``bboxes`` entry and then to ``default_size``. ``grid`` defaults to the model's.
        ``apply=False`` computes the position without moving the block.

        Raises :class:`UnknownBlockError` for an id the model does not have, and
        :class:`SchematicError` for an axis other than the two the underlying function accepts.
        """
        if axis not in ("horizontal", "vertical"):
            raise SchematicError(
                f"invalid axis {axis!r} (must be 'horizontal' or 'vertical')"
            )
        gsim_py = _gsim_py()
        model = json.loads(self._model)
        sizes = dict(bboxes or {})
        by_id = {b["id"]: b for b in model["blocks"]}
        if block_id not in by_id:
            raise UnknownBlockError(
                f"no block {block_id!r} in this schematic; have: "
                f"{', '.join(sorted(by_id))}"
            )
        w, h = size or sizes.get(block_id, default_size)
        existing = [
            {
                "x": int(b["position"][0]),
                "y": int(b["position"][1]),
                "w": int(sizes.get(b["id"], default_size)[0]),
                "h": int(sizes.get(b["id"], default_size)[1]),
            }
            for b in model["blocks"]
            if b["id"] != block_id
        ]
        raw = gsim_py.place_without_overlap(
            json.dumps(existing),
            int(w),
            int(h),
            int(at[0]),
            int(at[1]),
            axis,
            margin,
            model["grid"] if grid is None else grid,
        )
        x, y = (int(v) for v in json.loads(raw))
        if apply:
            self._apply_positions({block_id: (x, y)})
        return (x, y)

    # -- the simulation directive --------------------------------------------

    @property
    def simulation(self) -> dict[str, Any]:
        """The sheet's ``model.simulation`` directive, parsed (a fresh copy on every access).

        ``{}`` on a sheet that has declared nothing -- which is what every document this
        library wrote before #16 carried, and what makes a consumer invent a window of its own.
        """
        return json.loads(self._model).get("simulation") or {}

    @property
    def analyses(self) -> list[dict[str, Any]]:
        """Every analysis declared on this sheet, in declaration order (fresh copies)."""
        return list(self.simulation.get("analyses", []))

    @property
    def default_analysis(self) -> str | None:
        """The id of the analysis a consumer should run, or ``None`` if none was named.

        Assignable, so a sheet that declares several can choose between them::

            sch.tran(t_end=5e-3, t_step=1e-7)                 # the default, being the first
            sch.tran(t_end=50e-6, t_step=1e-9, id="zoom")
            sch.default_analysis = "zoom"

        Setting it to an id the sheet does not declare raises :class:`AnalysisError`: a
        dangling ``default_analysis`` is worse than none, because a consumer that falls back to
        the first analysis then runs a window nobody asked for. ``None`` clears it.
        """
        return self.simulation.get("default_analysis")

    @default_analysis.setter
    def default_analysis(self, analysis_id: str | None) -> None:
        simulation = self.simulation
        if analysis_id is None:
            simulation.pop("default_analysis", None)
            self._write_simulation(simulation)
            return
        declared = [a.get("id") for a in simulation.get("analyses", [])]
        if analysis_id not in declared:
            raise AnalysisError(
                f"no analysis {analysis_id!r} on this sheet; declared: "
                f"{', '.join(repr(d) for d in declared) or '(none)'}"
            )
        simulation["default_analysis"] = analysis_id
        self._write_simulation(simulation)

    def analysis(self, analysis_id: str | None = None) -> dict[str, Any]:
        """One declared analysis by id -- or the default one, when asked for none.

        The read side of the directive, for a caller that has to hand the window to something
        which does not read the document: the engine's CLI takes ``--tfinal``/``--dt``, so a
        runner reads them off the sheet rather than being told them a second time::

            results.run_netlist_text(sch.compile(), analysis=sch.analysis())

        :func:`gsim_tools.results.analysis_cli_options` maps it to those flags (gsim-tools#29).
        """
        simulation = self.simulation
        analyses = simulation.get("analyses", [])
        if analysis_id is None:
            analysis_id = simulation.get("default_analysis")
            # A directive may legitimately name no default; the consumers then run the first
            # analysis declared, so that is what this returns rather than nothing.
            if analysis_id is None:
                if not analyses:
                    raise AnalysisError(
                        "this sheet declares no analysis; call tran() or add_analysis() first"
                    )
                return analyses[0]
        for candidate in analyses:
            if candidate.get("id") == analysis_id:
                return candidate
        raise AnalysisError(
            f"no analysis {analysis_id!r} on this sheet; declared: "
            f"{', '.join(repr(a.get('id')) for a in analyses) or '(none)'}"
        )

    def tran(
        self,
        *,
        t_end: float | str,
        t_step: float | str,
        t_start: float | str | None = None,
        uic: bool | None = None,
        sweeps: Sequence[dict[str, Any]] | None = None,
        id: str = "tran",
        default: bool | None = None,
    ) -> Schematic:
        """Declare a transient analysis on this sheet. Returns ``self`` for chaining.

        The first analysis a sheet declares becomes its ``default_analysis``; a later one does
        not, unless ``default=True`` says so. ``default=False`` never sets it. Arguments are
        :func:`tran_analysis`'s, and are validated there::

            sch.tran(t_end=5e-3, t_step=1e-7)       # 5 ms at 100 ns, and that is the default

        The window is the sheet's, not the run's: :meth:`save` emits it, so an editor or a
        runner opening the document knows how long to simulate for and how finely, instead of
        falling back to a default of its own.
        """
        return self.add_analysis(
            tran_analysis(
                t_end=t_end,
                t_step=t_step,
                t_start=t_start,
                uic=uic,
                sweeps=sweeps,
                id=id,
            ),
            default=default,
        )

    def op(self, *, id: str = "op", default: bool | None = None) -> Schematic:
        """Declare an operating-point analysis. Returns ``self``; ``default`` is :meth:`tran`'s."""
        return self.add_analysis(op_analysis(id=id), default=default)

    def ac(
        self,
        *,
        sweep: str,
        n_points: int | str,
        f_start: float | str,
        f_end: float | str,
        sweeps: Sequence[dict[str, Any]] | None = None,
        id: str = "ac",
        default: bool | None = None,
    ) -> Schematic:
        """Declare an AC sweep, validated by :func:`ac_analysis`. Returns ``self``::

            sch.ac(sweep="DEC", n_points=20, f_start=10.0, f_end=1e6)
        """
        return self.add_analysis(
            ac_analysis(
                sweep=sweep,
                n_points=n_points,
                f_start=f_start,
                f_end=f_end,
                sweeps=sweeps,
                id=id,
            ),
            default=default,
        )

    def dc(
        self,
        *,
        source: str,
        start: float | str,
        stop: float | str,
        step: float | str,
        sweeps: Sequence[dict[str, Any]] | None = None,
        id: str = "dc",
        default: bool | None = None,
    ) -> Schematic:
        """Declare a DC sweep of ``source``, validated by :func:`dc_analysis`. Returns ``self``::

            sch.dc(source="Vin", start=0.0, stop=5.0, step=0.1)
        """
        return self.add_analysis(
            dc_analysis(source=source, start=start, stop=stop, step=step, sweeps=sweeps, id=id),
            default=default,
        )

    def add_analysis(
        self, analysis: dict[str, Any], *, default: bool | None = None
    ) -> Schematic:
        """Declare an already-built analysis dict. Returns ``self`` for chaining.

        The escape hatch beside :meth:`tran`, :meth:`op`, :meth:`ac` and :meth:`dc`. A dict of
        one of those four types is checked as its typed builder would have built it: no key the
        document schema does not allow, every required one present, and the values sweepable
        (#28). ``NOISE`` and ``TF``, which the schema reserves with any fields, need only an
        ``id`` and their ``type``. Any other ``type`` is refused, since the schema defines no
        such analysis and a consumer would not know how to run it. The ``id`` must be unique
        on the sheet.
        """
        if not isinstance(analysis, dict):
            raise AnalysisError(f"an analysis must be a dict, not {type(analysis).__name__}")
        analysis = _validated_analysis(analysis)
        analysis_id = analysis["id"]

        simulation = self.simulation
        analyses = list(simulation.get("analyses", []))
        if any(existing.get("id") == analysis_id for existing in analyses):
            raise AnalysisError(
                f"analysis id {analysis_id!r} is already declared on this sheet; "
                "pass id= to declare a second analysis"
            )
        analyses.append(analysis)
        simulation["analyses"] = analyses
        if default is None:
            # The first analysis declared is the one to run unless told otherwise. Leaving it
            # unnamed would send the consumer back to guessing.
            default = "default_analysis" not in simulation
        if default:
            simulation["default_analysis"] = analysis_id
        self._write_simulation(simulation)
        return self

    def remove_analysis(self, analysis_id: str) -> Schematic:
        """Remove one declared analysis. Returns ``self`` for chaining.

        An id the sheet does not declare raises :class:`AnalysisError`. Removing the default
        analysis clears ``default_analysis`` rather than moving it to another one: which window
        to run next is the caller's decision, not this module's guess.
        """
        simulation = self.simulation
        analyses = list(simulation.get("analyses", []))
        kept = [a for a in analyses if a.get("id") != analysis_id]
        if len(kept) == len(analyses):
            raise AnalysisError(
                f"no analysis {analysis_id!r} on this sheet; declared: "
                f"{', '.join(repr(a.get('id')) for a in analyses) or '(none)'}"
            )
        if kept:
            simulation["analyses"] = kept
        else:
            simulation.pop("analyses", None)
        if simulation.get("default_analysis") == analysis_id:
            simulation.pop("default_analysis")
        self._write_simulation(simulation)
        return self

    def clear_simulation(self) -> Schematic:
        """Drop the whole directive -- analyses, solver, initial conditions and output.

        The sheet then saves ``"simulation": {}`` again, as a freshly built one does. Returns
        ``self``.
        """
        self._write_simulation({})
        return self

    def set_solver(
        self,
        *,
        method: str | None = None,
        abstol: float | None = None,
        reltol: float | None = None,
        vntol: float | None = None,
        method_options: dict[str, Any] | None = None,
    ) -> Schematic:
        """Set the directive's ``solver``, validated by :func:`solver_options`. Returns ``self``.

        It replaces whatever was set before rather than merging into it, so the call states the
        whole of it. A call with no arguments removes the ``solver`` key.
        """
        options = solver_options(
            method=method,
            abstol=abstol,
            reltol=reltol,
            vntol=vntol,
            method_options=method_options,
        )
        return self._set_directive_key("solver", options or None)

    def set_output(
        self,
        *,
        save_all_nodes: bool | None = None,
        save_nodes: Sequence[str] | None = None,
        save_currents: Sequence[str] | None = None,
        save_block_states: Sequence[str] | None = None,
    ) -> Schematic:
        """Set the directive's ``output``, validated by :func:`output_options`. Returns ``self``.

        It replaces rather than merges, as :meth:`set_solver` does. With no arguments it removes
        the key, and the engine saves what it saves by default.
        """
        options = output_options(
            save_all_nodes=save_all_nodes,
            save_nodes=save_nodes,
            save_currents=save_currents,
            save_block_states=save_block_states,
        )
        return self._set_directive_key("output", options or None)

    def set_initial_conditions(self, entries: Iterable[dict[str, Any]]) -> Schematic:
        """Set the directive's ``initial_conditions``, replacing any before. Returns ``self``.

        Each entry is a :func:`node_ic` or :func:`block_ic` dict, or a hand-written one that is
        checked as if it had been built by them. One net, or one state of one block, given two
        values is refused: which of the two the engine would use is not something to leave to
        list order. An empty iterable removes the key::

            sch.set_initial_conditions([S.node_ic("out", 0.0), S.block_ic("L1", "i", 1.5)])
        """
        if isinstance(entries, dict) or not isinstance(entries, Iterable):
            raise AnalysisError("initial conditions must be an iterable of ICEntry dicts")
        checked = [_ic_entry(entry) for entry in entries]
        seen: set[tuple[str, ...]] = set()
        for entry in checked:
            key = (
                ("node", entry["name"])
                if entry["kind"] == "node"
                else ("block", entry["block"], entry["var"])
            )
            if key in seen:
                raise AnalysisError(f"{' '.join(key)} is given an initial condition twice")
            seen.add(key)
        return self._set_directive_key("initial_conditions", checked or None)

    def add_initial_condition(self, entry: dict[str, Any]) -> Schematic:
        """Append one initial condition to those already set. Returns ``self``."""
        current = self.simulation.get("initial_conditions", [])
        return self.set_initial_conditions([*current, entry])

    def _set_directive_key(self, key: str, value: Any) -> Schematic:
        simulation = self.simulation
        if value is None:
            simulation.pop(key, None)
        else:
            simulation[key] = value
        self._write_simulation(simulation)
        return self

    def _write_simulation(self, simulation: dict[str, Any]) -> None:
        """Write ``simulation`` into the held model, the way :meth:`_apply_positions` does.

        Hand-written model JSON, which nothing else in this module does -- see the module
        docstring: ``gsim-core`` keeps ``model.simulation`` opaque on purpose, so ``gsim_py``
        has no function to call for it.
        """
        model = json.loads(self._model)
        model["simulation"] = simulation
        self._model = json.dumps(model)

    # -- output --------------------------------------------------------------

    def compile(self, target: str = "general-simulator") -> str:
        """Compile to netlist text for ``target``.

        Raises :class:`FloatingPortError`, :class:`MissingParamError`,
        :class:`UnknownTypeError` and the rest of the compiler's typed failures on rejection.
        Use :meth:`compile_full` when you also want the compiler's info-level notes.
        """
        return self.compile_full(target).netlist

    def compile_full(self, target: str = "general-simulator") -> CompileResult:
        """Compile to netlist text *and* the compiler's info-level notes."""
        gsim_py = _gsim_py()
        try:
            raw = gsim_py.compile(self._model, target)
        except ValueError as exc:
            raise _raise_typed(exc) from exc
        result = json.loads(raw)
        return CompileResult(result["netlist"], list(result.get("notes", [])))

    def save(self, path: Any | None = None) -> str:
        """Serialize to a full ``.gsim_sch`` document; writes it to ``path`` when given.

        Returns the document JSON text either way. Whatever :meth:`tran` or
        :meth:`add_analysis` declared travels with it as ``model.simulation``, so the document
        says how to run itself; :meth:`load` hands the same object back.
        """
        gsim_py = _gsim_py()
        document = gsim_py.save_document(self._model)
        if path is not None:
            import pathlib

            pathlib.Path(path).write_text(document)
        return document

    @classmethod
    def load(cls, path_or_json: Any) -> Schematic:
        """Load a ``.gsim_sch`` document (a path, or the JSON text itself).

        The document is validated and canonically re-serialized by ``gsim_py.load_document``,
        so a malformed or non-v2 document is rejected here rather than surfacing later. Blocks
        loaded this way populate :attr:`blocks`, so wire-kind inference works on them too.
        """
        import pathlib

        gsim_py = _gsim_py()
        text = str(path_or_json)
        if not text.lstrip().startswith("{"):
            text = pathlib.Path(text).read_text()
        try:
            document = gsim_py.load_document(text)
        except ValueError as exc:
            raise _raise_typed(exc) from exc

        parsed = json.loads(document)
        model = parsed.get("model", parsed)
        sch = cls.__new__(cls)
        sch.id = model.get("id", "")
        sch.name = model.get("name", sch.id)
        sch.contracts = {}
        sch._model = json.dumps(model)
        sch._blocks = {}
        sch._wires = []
        for raw_block in model.get("blocks", []):
            block = Block(
                sch,
                raw_block["id"],
                raw_block.get("type", ""),
                raw_block.get("paradigm", ""),
            )
            sch._blocks[block.id] = block
        for raw_wire in model.get("wires", []):
            sch._wires.append(
                Wire(
                    raw_wire.get("id", ""),
                    Endpoint(raw_wire["from"]["block"], raw_wire["from"]["port"]),
                    Endpoint(raw_wire["to"]["block"], raw_wire["to"]["port"]),
                    raw_wire.get("kind", ""),
                )
            )
        return sch
