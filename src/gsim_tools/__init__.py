"""gsim-tools -- build schematics in Python, run them, and measure what comes back.

The point of this package is the first of those: **programmatic schematic
creation**. A circuit or control diagram is an object you construct, wire up,
validate and compile to a netlist, rather than a file you draw by hand.

    from gsim_tools.schematic import Schematic

    sch = Schematic("rc", "RC low-pass")
    vin = sch.add("source.voltage.dc", id="Vin", at=(0, 0), V=5.0)
    r1 = sch.add("passive.resistor", id="R1", at=(60, 0), R=1000.0)
    c1 = sch.add("passive.capacitor", id="C1", at=(120, 0), C=1e-6)
    gnd = sch.add("routing.ground", id="gnd", at=(60, 80))
    sch.connect(vin.p, r1.p)
    sch.connect(r1.n, c1.p)
    sch.connect(c1.n, gnd.gnd)
    sch.connect(vin.n, gnd.gnd)

    netlist = sch.compile()

Validation happens as you build: a wire to a port that does not exist, a
signal port fed by two sources, a connection across incompatible paradigms or
dimensions each raise their own exception rather than producing a netlist that
fails later for a reason you have to work backwards from.

The modules
-----------

* :mod:`gsim_tools.schematic` -- build, validate and compile schematics. This
  is the main surface, and the reason the package exists.
* :mod:`gsim_tools.results` -- read simulation output back, from either format
  that exists: ``general-simulator``'s own CSV (including streaming transient
  output) and ``kernel-sidecar``'s ``SIMULATE_RESULT`` manifest directories.
* :mod:`gsim_tools.measure` -- RMS, THD, power, peak, mean, frequency,
  crossings and error norms over *non-uniformly sampled* waveforms, which is
  what a variable-step solver actually produces.
* :mod:`gsim_tools.diagnostics` -- the L4 diagnostic record a failure
  carries: a stable ``code`` to branch on, where it is, when it happened,
  and the producer's own fields. Read from the exception ``gsim_py`` raises
  and from the engine's event stream, never reconstructed from a message.
* :mod:`gsim_tools.logs` -- the ``error:`` sentences a run wrote for a person,
  and its ``kind=measure`` log files.

What needs what
---------------

``results``, ``measure``, ``logs`` and ``diagnostics`` are stdlib-only: ``pip install
gsim-tools`` is enough, no compiler and no Rust toolchain. Reading a
kernel-sidecar manifest additionally wants ``numpy``/``h5py`` -- the
``sidecar`` extra.

``schematic`` needs ``gsim_py``, the PyO3 extension built from ``gsim-core``
-- not only to compile, but from the moment you construct a
:class:`~gsim_tools.schematic.Schematic`: the document model, its validation
rules and the compile registry all live in the Rust core, and this module is
the ergonomic Python layer over them rather than a reimplementation.

Importing ``gsim_tools`` never requires it, so the measurement and result
modules work on a machine that has no Rust toolchain. The first call that
needs the extension raises
:class:`~gsim_tools.schematic.GsimPyNotAvailable` naming the build step. See
the README for installing it.
"""

from . import diagnostics, logs, measure, results, schematic
from .diagnostics import Diagnostic, When, Where
from .logs import error_sentences, parse_measurement_log
from .measure import Sample, Window, avg, four, peak, rms, thd
from .results import (
    Signal,
    SimulatorFailure,
    Trace,
    read_csv,
    read_csv_file,
    read_manifest,
    run_simulator,
)
from .schematic import (
    Block,
    CompileResult,
    Endpoint,
    GsimPyNotAvailable,
    Schematic,
    SchematicError,
    Wire,
)

__version__ = "0.3.0"

__all__ = [
    "__version__",
    "Block",
    "CompileResult",
    "Diagnostic",
    "Endpoint",
    "GsimPyNotAvailable",
    "Sample",
    "Schematic",
    "SchematicError",
    "Signal",
    "SimulatorFailure",
    "Trace",
    "When",
    "Where",
    "Window",
    "Wire",
    "avg",
    "diagnostics",
    "error_sentences",
    "four",
    "logs",
    "measure",
    "parse_measurement_log",
    "peak",
    "read_csv",
    "read_csv_file",
    "read_manifest",
    "results",
    "rms",
    "run_simulator",
    "schematic",
    "thd",
]
