"""The L4 diagnostic record: a failure as data, read rather than reconstructed.

The contract is ``docs/contract/l4-diagnostics.md`` in the ``gsim-core`` repository
(gsim-core#155), and ``tests/fixtures/l4-diagnostics/`` holds its recorded examples, copied here
byte for byte so that this consumer and the editor cannot drift apart. Read that document before
changing anything here: nothing in this module invents a shape, a code or a default.

Where a record comes from
-------------------------

* **The bindings.** ``gsim_py`` raises a ``ValueError`` and attaches the record to it as
  ``e.diagnostic``, a plain ``dict`` (gsim-core#156). :func:`diagnostic_on` reads it, and
  :mod:`gsim_tools.schematic` puts the result on every :class:`~gsim_tools.schematic.SchematicError`
  it raises.
* **The engine.** ``general-simulator`` appends the record as one JSONL line to the run's event
  stream -- the file ``--events`` names, or ``<netlist stem>.events.jsonl`` when a ``kind=rule``
  card opened it (general-simulator#188). It is *not* on stderr: stderr keeps the one sentence a
  person reads. :func:`read_event_stream` and :func:`diagnostics_in_event_stream` read it, and
  :func:`gsim_tools.results.run_simulator` asks for the stream so that there is one to read.

What this module deliberately does not have
-------------------------------------------

**A copy of the code vocabulary.** Rule 4 says an unknown ``code`` must render rather than crash,
which is precisely what frees a consumer from knowing the list: a record is displayed from its own
contents. The vocabulary is the union of each producer's own gated file -- ``gsim-core``'s
``docs/contract/codes.json`` (its ``build`` and ``compile`` codes) and ``general-simulator``'s
``docs/contract/solve-codes.json`` (the engine's) -- and a ``KNOWN_CODES`` constant here would be
a copy of both, and the first thing a copy does is go stale. The one place a list is wanted is the
test that gates :mod:`gsim_tools.schematic`'s *convenience* exception classes, which are all
``gsim-core`` codes, so that test reads ``gsim-core``'s ``codes.json`` and nothing else.

**A classifier.** There is no ``ErrorKind`` here, and no ``UNKNOWN`` member. ``stage`` and ``code``
arrive from the producer; a field the producer did not fill stays empty, because rule 3 says
absence means "this producer does not know" and a substituted default cannot be told apart from a
real answer.

Nothing in this module imports ``gsim_py``, numpy, or runs a subprocess.
"""

from __future__ import annotations

import json
import os
import pathlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "RECORD",
    "STAGES",
    "SEVERITIES",
    "Where",
    "When",
    "Diagnostic",
    "diagnostic_on",
    "diagnostics_in_event_stream",
    "read_event_stream",
    "first_error",
]

#: The ``record`` tag every diagnostic carries, so a line of a mixed stream (``event``,
#: ``summary``, ``library``, ``diagnostic``) identifies itself before it is read.
RECORD = "diagnostic"

#: The contract's six stages. Carried for recognition only -- a stage outside this set is still
#: read and still rendered (the contract bumps ``schema_version`` when it adds one, and a reader
#: that crashed meanwhile would break rule 5).
STAGES = frozenset({"build", "compile", "usage", "io", "parse", "solve"})

#: The contract's two severities, and no third: it declines to rank anything between them.
SEVERITIES = frozenset({"error", "warning"})


def _as_str(value: Any) -> str | None:
    """A string field, or ``None`` when the producer did not give one.

    Anything that is not already a string is dropped rather than coerced: ``str(42)`` would
    manufacture a net name out of a number, and rule 3 prefers "nobody knows" to a value a
    consumer cannot tell from a real one. The original is still in :attr:`Diagnostic.raw`.
    """
    return value if isinstance(value, str) else None


def _as_int(value: Any) -> int | None:
    """An integer field, or ``None``. ``bool`` is rejected: ``True`` is not line 1."""
    if isinstance(value, bool):
        return None
    return value if isinstance(value, int) else None


def _as_float(value: Any) -> float | None:
    """A float field, or ``None``. An ``int`` is accepted -- JSON writes ``0`` for ``0.0``."""
    if isinstance(value, bool):
        return None
    return float(value) if isinstance(value, (int, float)) else None


def _as_strings(value: Any) -> tuple[str, ...]:
    """A list-of-strings field, as a tuple. Absent, or not a list, means the empty tuple."""
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(item for item in value if isinstance(item, str))


def _as_mapping(value: Any) -> Mapping[str, Any]:
    """A nested object, or an empty mapping when there is none to read."""
    return value if isinstance(value, Mapping) else {}


@dataclass(frozen=True)
class Where:
    """Where the failure is, in whichever vocabulary the producer has (contract rule 2).

    The compiler knows what the user drew, so it fills :attr:`blocks` and :attr:`port`. The
    engine is handed a netlist in which every device is a name, so it fills :attr:`element`,
    :attr:`net` and :attr:`netlist_line` and leaves the document half alone -- lifting one into
    the other is L0's job, not a guess made here.

    Every field is empty by default, and empty means **the producer did not say** (rule 3).
    ``where`` itself is omitted from the record when there is nothing to put in it, which is why
    this object always exists but may say nothing: see :attr:`is_empty`. A ``solve``-stage record
    is routinely in exactly that state -- ``LcpError`` is a fieldless enum -- so
    ``d.where.element`` is ``None`` there rather than an exception or a fabricated name.
    """

    blocks: tuple[str, ...] = ()
    """The drawn blocks this is about, in the document's own ids. More than one when the refusal
    is about a relationship between them."""

    port: str | None = None
    """A port of ``blocks[0]``, when the refusal is about one port rather than a whole block."""

    net: str | None = None
    """A netlist net, spelled as the deck spells it."""

    element: str | None = None
    """A netlist element or ``kind=`` block name, spelled as the deck spells it."""

    netlist_line: int | None = None
    """A line in the netlist the engine was given."""

    @property
    def is_empty(self) -> bool:
        """True when the producer said nothing about where the failure is."""
        return self == Where()

    @classmethod
    def from_record(cls, obj: Any) -> Where:
        """Read the record's ``where`` object. ``None`` or anything unreadable means empty."""
        obj = _as_mapping(obj)
        return cls(
            blocks=_as_strings(obj.get("blocks")),
            port=_as_str(obj.get("port")),
            net=_as_str(obj.get("net")),
            element=_as_str(obj.get("element")),
            netlist_line=_as_int(obj.get("netlist_line")),
        )


@dataclass(frozen=True)
class When:
    """When the failure happened, for a producer that runs in time.

    Absent for everything that does not: a compile has no step number, and of the engine's
    thirty-seven solver failures exactly one knows its own instant today. ``time`` is therefore
    ``None`` far more often than not, and that is the contract working rather than a gap --
    ``0.0`` would be indistinguishable from a failure at ``t=0``. general-simulator#187 is the
    change that gives the rest a ``when``; this reads it when it arrives, unchanged.
    """

    time: float | None = None
    """Simulation time, in seconds."""

    step: int | None = None
    """The step index."""

    @property
    def is_empty(self) -> bool:
        """True when the producer said nothing about when the failure happened."""
        return self == When()

    @classmethod
    def from_record(cls, obj: Any) -> When:
        """Read the record's ``when`` object. ``None`` or anything unreadable means empty."""
        obj = _as_mapping(obj)
        return cls(time=_as_float(obj.get("time")), step=_as_int(obj.get("step")))


@dataclass(frozen=True)
class Diagnostic:
    """One L4 diagnostic record.

    :attr:`code` is the API (rule 1): branch on it. :attr:`message` is for a person and is parsed
    by nobody -- rewording it is never a breaking change, which is exactly what made parsing it a
    mistake. :attr:`fields` is a free map, deliberately unpinned per code, and is displayed rather
    than validated.

    An unrecognised :attr:`code` is not an error condition here (rule 4): it is read, carried and
    rendered like any other, so an engine can add a diagnostic without a lockstep release of this
    package. The same goes for a :attr:`stage` or :attr:`severity` outside the contract's sets and
    for a field this version has never heard of -- :attr:`raw` keeps the record exactly as it
    arrived, so nothing is lost on the way through.
    """

    code: str
    """The stable, kebab-case code. The thing to branch on."""

    stage: str
    """Which part of the pipeline refused: one of :data:`STAGES`, normally."""

    severity: str
    """``"error"`` or ``"warning"`` (:data:`SEVERITIES`)."""

    message: str
    """The producer's own sentence, for a human reader. Never parsed, never rewritten."""

    where: Where = Where()
    """Rule 2, in whichever vocabulary the producer has. Always present as an object; ask
    :attr:`Where.is_empty` whether it says anything."""

    when: When = When()
    """Rule 3's commonest case: usually empty, because most producers do not know."""

    fields: Mapping[str, Any] = field(default_factory=dict)
    """Everything else the producer knows, under its own names. Values may be nested."""

    hint: str | None = None
    """What to do about it, when the producer has something to say."""

    raw: Mapping[str, Any] = field(default_factory=dict, compare=False, repr=False)
    """The record as it arrived, including anything this version does not model."""

    @property
    def is_error(self) -> bool:
        return self.severity == "error"

    @property
    def is_warning(self) -> bool:
        return self.severity == "warning"

    @property
    def stage_is_known(self) -> bool:
        """Whether :attr:`stage` is one the contract declares. Informational only: an unknown
        stage is still read and still rendered."""
        return self.stage in STAGES

    def __str__(self) -> str:
        return f"[{self.stage}/{self.code}] {self.message}"

    def describe(self) -> str:
        """The record as lines a person can read, including what it does not say.

        Written for a traceback, a CI annotation or a log: the code first, because that is what a
        reader can look up, then the message, then whatever ``where``, ``when`` and ``fields``
        carry. Absent parts are simply not printed -- the one rendering rule 3 allows.
        """
        lines = [f"{self.stage}/{self.code} ({self.severity}): {self.message}"]
        if not self.where.is_empty:
            parts = []
            if self.where.blocks:
                parts.append("blocks " + ", ".join(self.where.blocks))
            if self.where.port is not None:
                parts.append(f"port {self.where.port}")
            if self.where.element is not None:
                parts.append(f"element {self.where.element}")
            if self.where.net is not None:
                parts.append(f"net {self.where.net}")
            if self.where.netlist_line is not None:
                parts.append(f"netlist line {self.where.netlist_line}")
            lines.append("  where: " + "; ".join(parts))
        if not self.when.is_empty:
            parts = []
            if self.when.time is not None:
                parts.append(f"t = {self.when.time:g} s")
            if self.when.step is not None:
                parts.append(f"step {self.when.step}")
            lines.append("  when: " + ", ".join(parts))
        for name, value in self.fields.items():
            lines.append(f"  {name}: {value}")
        if self.hint is not None:
            lines.append(f"  hint: {self.hint}")
        return "\n".join(lines)

    @classmethod
    def from_record(cls, obj: Mapping[str, Any]) -> Diagnostic:
        """Read a mapping -- a parsed JSON record -- into a :class:`Diagnostic`.

        Tolerant by design, because the producer may be newer than this reader: an unknown code,
        stage, severity or extra field is kept rather than rejected, and a field whose type is
        wrong is treated as absent rather than coerced into a value that would look real.

        Raises ``ValueError`` only for something that is not a diagnostic at all -- not a mapping,
        or carrying no ``code``. A reader walking a stream should not call this directly; see
        :func:`diagnostics_in_event_stream`, which skips such a line rather than failing the run
        (rule 5).
        """
        if not isinstance(obj, Mapping):
            raise ValueError(f"an L4 diagnostic is a JSON object, not {type(obj).__name__}")
        code = _as_str(obj.get("code"))
        if not code:
            raise ValueError(f"no 'code' in this record, so there is nothing to branch on: {obj!r}")
        return cls(
            code=code,
            stage=_as_str(obj.get("stage")) or "",
            severity=_as_str(obj.get("severity")) or "",
            # The contract guarantees a message. An empty one is still read rather than refused:
            # losing a code because its sentence went missing would be the worse failure.
            message=_as_str(obj.get("message")) or "",
            where=Where.from_record(obj.get("where")),
            when=When.from_record(obj.get("when")),
            fields=dict(_as_mapping(obj.get("fields"))),
            hint=_as_str(obj.get("hint")),
            raw=dict(obj),
        )


def diagnostic_on(exc: BaseException) -> Diagnostic | None:
    """The L4 record a raised exception carries, or ``None`` when it carries none.

    ``gsim_py`` attaches the record to the ``ValueError`` it raises as a ``dict``
    (gsim-core#156). ``None`` here is not a fallback position to be filled in by guessing at the
    message: it is rule 3 at the level of the whole record, and it has two real causes --
    a ``gsim_py`` built before #156, and a failure whose producer wrote no record (the engine's
    own usage and argument refusals before general-simulator 0.18.0, general-simulator#195).

    Never raises: a diagnostic that could take down its reader would break rule 5.
    """
    record = getattr(exc, "diagnostic", None)
    if record is None:
        return None
    try:
        return Diagnostic.from_record(record)
    except (ValueError, TypeError):
        return None


def diagnostics_in_event_stream(text: str) -> list[Diagnostic]:
    """Every diagnostic in a JSONL event stream, in the order it was written.

    The stream carries four record shapes (``event``, ``summary``, ``library``, ``diagnostic``);
    this returns the fourth and ignores the rest. A line that is not JSON, or is JSON but not a
    record, is skipped rather than raised on: the stream is a report about a run, and a report
    that can kill its reader is not a report (rule 5).
    """
    found: list[Diagnostic] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, Mapping) or obj.get("record") != RECORD:
            continue
        try:
            found.append(Diagnostic.from_record(obj))
        except ValueError:
            continue
    return found


def read_event_stream(path: str | os.PathLike[str]) -> list[Diagnostic]:
    """Every diagnostic in the event-stream file at ``path``.

    A missing or unreadable file gives ``[]``: a run that failed before it opened its stream, or
    one whose caller never asked for a stream, has no record to offer, and saying so with an empty
    list is rule 3 rather than an error of its own.
    """
    try:
        text = pathlib.Path(path).read_text()
    except OSError:
        return []
    return diagnostics_in_event_stream(text)


def first_error(diagnostics: Iterable[Diagnostic]) -> Diagnostic | None:
    """The first ``severity: "error"`` record, or ``None``.

    What a caller wants when a run exited non-zero and the question is which failure ended it: a
    warning earlier in the stream is not the answer.
    """
    for diagnostic in diagnostics:
        if diagnostic.is_error:
            return diagnostic
    return None

