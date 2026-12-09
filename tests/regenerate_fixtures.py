"""Regenerate every ``tests/fixtures/<name>.csv``/``<name>.log`` pair from the real binary.

Usage, from the repository root::

    GSIM_SIMULATOR=/path/to/general-simulator .venv/bin/python tests/regenerate_fixtures.py

Each pair comes from **one** invocation, run with the arguments in ``conftest.RUNS`` on a copy
of the committed ``.cir`` in a fresh temporary directory: stdout becomes ``<name>.csv`` and the
``kind=measure`` log that same run wrote beside the netlist becomes ``<name>.log``. That pairing
is what ``test_measure_parity.py`` relies on, so the two halves are never regenerated apart.

The run's stderr must be empty and its exit status zero; anything else aborts before a single
fixture is overwritten. Afterwards, set ``conftest.ENGINE_COMMIT`` and ``ENGINE_SIBLINGS`` to
the commits the binary was built from -- the script cannot know them, and a fixture without them
describes an unknown tool.
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).parent))

from conftest import FIXTURES, RUNS

from gsim_tools import results


def main() -> int:
    binary = results.find_simulator()
    produced: dict[str, tuple[str, str]] = {}
    with tempfile.TemporaryDirectory() as tmp:
        work = pathlib.Path(tmp)
        for name, args in RUNS.items():
            netlist = work / f"{name}.cir"
            shutil.copyfile(FIXTURES / f"{name}.cir", netlist)
            proc = subprocess.run(
                [str(binary), netlist.name, *args],
                cwd=work, capture_output=True, text=True, check=False,
            )
            if proc.returncode != 0 or proc.stderr:
                print(f"{name}: exit {proc.returncode}\n{proc.stderr}", file=sys.stderr)
                return 1
            produced[name] = (proc.stdout, (work / f"{name}.log").read_text())
    for name, (csv, log) in produced.items():
        (FIXTURES / f"{name}.csv").write_text(csv)
        (FIXTURES / f"{name}.log").write_text(log)
        print(f"{name}: {csv.count(chr(10)) - 1} rows, {log.count(chr(10))} log lines")
    print(f"binary: {binary}")
    print("Now set conftest.ENGINE_COMMIT and ENGINE_SIBLINGS to what it was built from.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
