r"""Structured reading of what ``general-simulator`` writes about a run.

Three separate channels, deliberately kept separate by the CLI itself and therefore here too:

* **the L4 diagnostic record.** A failed run appends one JSONL ``{"record": "diagnostic", ...}``
  line to its event stream, carrying a stable ``code``, the ``where``/``when`` the producer knows
  and its structured ``fields`` (general-simulator#188). That is the machine-readable half of a
  failure, and it lives in :mod:`gsim_tools.diagnostics`, not here.

* **the stderr sentence.** Every failure still exits via one ``eprintln!("error: {message}")`` in
  ``general-simulator-cli/src/main.rs``'s ``main``, because a person at a terminal needs a
  sentence. :func:`error_sentences` lifts those sentences out of a stderr capture and does
  **nothing else with them** -- see its own docstring, and the note below.

* **the measurement log.** ``kind=measure`` results are written to ``<netlist stem>.log`` as
  ``name = value`` lines (``write_measurements_log`` in the same file), matching real SPICE
  tools' ``.measure`` logging convention -- a log file, not stdout/stderr, so stdout stays pure
  CSV and stderr stays free of measurement text. A measurement that could not be evaluated is
  written as ``measurement '<name>' failed: <reason>`` instead, on its own, without failing the
  run: one bad measurement must never abort the others. :func:`parse_measurement_log` returns
  the numeric results; :func:`parse_measurement_failures` returns the failed ones; and
  :func:`parse_measurement_report` returns both together.

What used to be here, and why it is gone
----------------------------------------

This module used to classify a failure by matching seven regular expressions against that stderr
sentence -- including one that read a Rust ``Debug`` dump to recover a ``DaeError`` variant name
(``^(?P<variant>[A-Z][A-Za-z0-9]*)\s*[{(]``). It worked, and it made the spelling of another
repository's enum variants and the wording of its English sentences into a public API that nobody
had declared: rewording a message to be kinder broke this classifier and nothing went red
(gsim-tools#27).

The contract now declares that API -- ``gsim-core``'s ``docs/contract/l4-diagnostics.md``, whose
rule 1 is that ``code`` is the API and ``message`` is for a person and is parsed by nobody. So the
classification is gone, along with ``ErrorKind`` and ``SimulatorError``, and
:mod:`gsim_tools.diagnostics` reads the record instead.

:func:`error_sentences` is what is left, and it is **not** a fallback classifier. It extracts; it
does not interpret. It reads the stream's documented framing -- the ``error: `` prefix that one
``eprintln!`` writes -- to recover the message a person should be shown, and it derives no code,
no kind and no field from the text. A failure with no record is reported as a failure with no
record (rule 3: absence means the producer does not know), never as a guess dressed up as a
classification.

``parse_measurement_log`` is a direct port of ``general-simulator/tests/measure/_lib.py``'s
``parse_measurements``, extended only to also surface the failure lines that function silently
skipped (it returned ``{name: float}`` and dropped anything that didn't parse as a float --
fine for a test harness asserting on known-good fixtures, not fine for a library where a
silently-missing key is the worst possible way to learn a measurement failed).

Nothing in this module imports ``gsim_py``, numpy, or runs a subprocess.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = [
    "MeasurementFailure",
    "MeasurementReport",
    "error_sentences",
    "parse_measurement_log",
    "parse_measurement_failures",
    "parse_measurement_report",
]


# One `eprintln!("error: {message}")` in main.rs's main() -- every failure exits through it. This
# is the stream's framing, not a classifier: it says where a message starts, and says nothing
# about what the message means.
_ERROR_LINE_RE = re.compile(r"^error:\s*(?P<message>.*)$")


def error_sentences(stderr: str) -> list[str]:
    """Every ``error: ...`` message in a ``general-simulator`` stderr capture, as plain text.

    For showing a person: an exception's detail line, a CI annotation, a log. The text is the
    full message with the ``error: `` prefix removed and nothing else done to it -- not
    classified, not shortened, not rewritten. **Do not branch on it.** The thing to branch on is
    ``code`` on the L4 record (:mod:`gsim_tools.diagnostics`); a message is reworded whenever a
    maintainer finds a kinder wording, which is deliberately not a breaking change.

    Normally at most one, since ``main()`` prints one message and exits, but a list is returned
    rather than an ``Optional`` so a caller aggregating several runs' stderr (a batch script, a CI
    log) needs no special case. Continuation lines belonging to a message -- the usage dump that
    follows ``unrecognized argument``, or a multi-line explanation -- stay with that message
    rather than being reported as separate failures.
    """
    sentences: list[str] = []
    pending: list[str] | None = None

    def flush() -> None:
        if pending:
            sentences.append("\n".join(pending).strip())

    for raw in stderr.splitlines():
        m = _ERROR_LINE_RE.match(raw)
        if m:
            flush()
            pending = [m.group("message")]
        elif pending is not None:
            pending.append(raw)
    flush()
    return sentences


# ---------------------------------------------------------------------------
# The kind=measure log file
# ---------------------------------------------------------------------------

# `writeln!(writer, "{label} = {value}")` in write_measurements_log.
_MEASUREMENT_RE = re.compile(r"^(?P<name>\S+) = (?P<value>.+)$")
# `writeln!(writer, "measurement '{name}' failed: {e}")` in the same function.
_MEASUREMENT_FAILED_RE = re.compile(r"^measurement '(?P<name>[^']*)' failed:\s*(?P<reason>.*)$")


@dataclass(frozen=True)
class MeasurementFailure:
    """One ``measurement '<name>' failed: <reason>`` line from the measurement log.

    A failed measurement is *not* a failed run -- the CLI still exits zero, because one bad
    measurement must not abort the others. That makes these lines the only signal that a
    measurement you asked for produced nothing, which is why they are surfaced as data rather
    than skipped.
    """

    name: str
    reason: str


@dataclass(frozen=True)
class MeasurementReport:
    """Everything a ``<netlist stem>.log`` file said: the values and the failures."""

    values: dict[str, float]
    failures: list[MeasurementFailure]

    def __getitem__(self, name: str) -> float:
        try:
            return self.values[name]
        except KeyError:
            for failure in self.failures:
                if failure.name == name:
                    raise KeyError(
                        f"measurement {name!r} failed: {failure.reason}"
                    ) from None
            raise KeyError(
                f"no measurement {name!r} in this log; present: "
                f"{', '.join(sorted(self.values))}"
            ) from None

    def __contains__(self, name: str) -> bool:
        return name in self.values


def parse_measurement_report(log_text: str) -> MeasurementReport:
    """Parse a ``kind=measure`` log file into its values and its failures.

    Ported from ``general-simulator/tests/measure/_lib.py``'s ``parse_measurements``, with the
    failure lines that function dropped now captured. A ``four`` measurement's harmonic
    sub-results (``<name>_h1_mag``, ``<name>_h1_phase_deg``, ``<name>_dc``,
    ``<name>_thd_percent``) come back as ordinary extra keys, exactly as printed.
    """
    values: dict[str, float] = {}
    failures: list[MeasurementFailure] = []
    for raw in log_text.splitlines():
        line = raw.strip()
        if not line:
            continue
        failed = _MEASUREMENT_FAILED_RE.match(line)
        if failed:
            failures.append(
                MeasurementFailure(failed.group("name"), failed.group("reason").strip())
            )
            continue
        m = _MEASUREMENT_RE.match(line)
        if not m:
            continue
        try:
            values[m.group("name")] = float(m.group("value"))
        except ValueError:
            continue
    return MeasurementReport(values, failures)


def parse_measurement_log(log_text: str) -> dict[str, float]:
    """The ``{name: value}`` numeric results from a ``kind=measure`` log file.

    The exact behavior of ``measure/_lib.py``'s ``parse_measurements``, kept as the common
    case. Use :func:`parse_measurement_report` when you also need to know whether a
    measurement *failed* rather than simply being absent.
    """
    return parse_measurement_report(log_text).values


def parse_measurement_failures(log_text: str) -> list[MeasurementFailure]:
    """Just the failed measurements from a ``kind=measure`` log file."""
    return parse_measurement_report(log_text).failures
