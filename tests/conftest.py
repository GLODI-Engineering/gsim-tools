"""Shared fixture access for the gsim-tools test suite.

``tests/fixtures/`` holds, for each of six netlists, three files that all describe *the same
run*:

* ``<name>.cir`` -- copied verbatim from ``general-simulator/tests/measure/fixtures/``. Each
  one's own header comment carries the hand-derivation of every value it measures. These are the
  engine's *input*, not its code, so the commit they are copied from is not :data:`ENGINE_COMMIT`
  and need not be: ``err.cir`` here is the one from general-simulator ``0193572``, which added the
  err1/err2 pair whose terms have both signs (general-simulator#315), and it runs unchanged on the
  0.20.1 binary below.
* ``<name>.csv`` -- that netlist's ``--format csv`` stdout, produced by running the real
  ``general-simulator`` release binary with the arguments in :data:`RUNS` below.
* ``<name>.log`` -- the ``kind=measure`` log the *same invocation* wrote. This is the
  simulator's own answer, computed in Rust by ``gs-waveform-measurements``.

Having the CSV and the log come from one invocation is the whole point: it lets
``test_measure_parity.py`` feed the CSV to :mod:`gsim_tools.measure` and assert the Python
answer matches the log, rather than asserting the Python port against numbers someone typed in.

Every pair is regenerated together by ``tests/regenerate_fixtures.py``, never one half alone, and
:data:`ENGINE_COMMIT` says which build of the engine produced the ones committed here. The
``simulator``-marked test in ``test_results.py`` compares a live run against them as *numbers*
within a tight tolerance, so it does not fail on a reformatted float.

``ENGINE_COMMIT`` and ``ENGINE_SIBLINGS`` are also the CI pin: ``.github/workflows/simulator.yml``
builds exactly those commits for every pull request, and the engine's tip once a week (#40).
"""

from __future__ import annotations

import json
import pathlib
from typing import Any

import pytest

FIXTURES = pathlib.Path(__file__).parent / "fixtures"

#: Recorded L4 diagnostics, copied byte for byte from ``gsim-core``'s own contract -- see that
#: directory's ``README.md`` for the commit they came from and why they are copied rather than
#: fetched. The editor is tested against the same bytes, which is the whole point: two consumers
#: reading one contract must not be reading two different illustrations of it.
L4_FIXTURES = FIXTURES / "l4-diagnostics"

#: The build of ``general-simulator`` that produced every ``.csv``/``.log`` pair here: the
#: ``general-simulator-cli`` release binary at this commit of GLODI-Engineering/general-simulator,
#: built against its path-dependency siblings at :data:`ENGINE_SIBLINGS`. Update both whenever
#: ``tests/regenerate_fixtures.py`` is run.
ENGINE_COMMIT = "08b9ae0071e2f90540f8f1b456c5ee6de9cdead3"  # the v0.20.1 release

#: The sibling checkouts the engine's workspace reads by path when it was built. The
#: ``kind=measure`` half of each ``.log`` is computed by ``gs-waveform-measurements``, so its
#: commit is as much a part of the fixture's provenance as the engine's own.
ENGINE_SIBLINGS: dict[str, str] = {
    "gs-waveform-measurements": "6b1d2d4fb34db23b5457da8f008f30fadc954b7b",
    "general-mna": "16b0bac4056b845ebd2bfb6de921a1375d519f26",
    "spice-lsp": "a75733bbecbfec0af92365971f7baae9c23d842c",
}

#: The GLODI-Engineering/gsim-core commit whose ``crates/gsim-py`` the ``bindings`` CI job builds
#: (#44), so the tests that drive a real ``gsim_py`` run on every pull request instead of
#: skipping. It is a gsim-core *release* (0.19.0), and it may trail the commit
#: ``l4-diagnostics/`` was copied from: the contract bytes follow gsim-core master, the binding
#: follows releases. A live test that needs behaviour newer than this pin probes the binding and
#: skips on an older one (see ``binding_refuses_any_undeclared_port`` in ``test_schematic.py``),
#: and runs once the pin moves past it.
#: ``.github/scripts/engine_pins.py --binding`` reads it, and nothing else states it.
BINDING_COMMIT = "9865cf19f81029c3b65393a7f02207c9dc063884"

#: The exact CLI arguments each fixture's ``.csv``/``.log`` pair was produced with, so the
#: fixtures can be regenerated. ``sine_adaptive`` has no ``--dt`` on purpose -- it is the
#: adaptive-stepping (genuinely non-uniformly sampled) case.
RUNS: dict[str, list[str]] = {
    "sine": ["--mode", "transient", "--tfinal", "0.2", "--dt", "0.0001"],
    "ramp": ["--mode", "transient", "--tfinal", "10", "--dt", "0.01"],
    "square": ["--mode", "transient", "--tfinal", "4.0", "--dt", "0.001"],
    "two_tone": ["--mode", "transient", "--tfinal", "0.1", "--dt", "0.0001"],
    "err": ["--mode", "transient", "--tfinal", "10", "--dt", "0.01"],
    "sine_adaptive": ["--mode", "transient", "--tfinal", "0.2"],
}


def fixture_text(name: str) -> str:
    """The raw text of ``tests/fixtures/<name>``."""
    return (FIXTURES / name).read_text()


def l4_record(name: str) -> dict[str, Any]:
    """One recorded L4 diagnostic, parsed: ``l4_record("parse-minimal.json")``."""
    return json.loads((L4_FIXTURES / name).read_text())


def l4_fixture_names() -> list[str]:
    """Every recorded diagnostic's file name, sorted, so a new one is picked up automatically.

    ``codes.json`` is in the same directory but is ``gsim-core``'s code list, not a record, and is
    excluded here. :func:`l4_codes` reads it.
    """
    return sorted(p.name for p in L4_FIXTURES.glob("*.json") if p.name != "codes.json")


def l4_codes() -> dict[str, Any]:
    """``gsim-core``'s own gated codes (``codes.json``), as committed.

    Since gsim-core#207 (``schema_version`` 2) this is the ``build`` and ``compile`` codes
    ``gsim-core`` raises, not the whole vocabulary: the engine's codes are in
    general-simulator's ``docs/contract/solve-codes.json``, which nothing here copies.
    """
    return json.loads((L4_FIXTURES / "codes.json").read_text())


@pytest.fixture(scope="session")
def fixtures_dir() -> pathlib.Path:
    return FIXTURES
