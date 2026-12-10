"""Print the engine build the simulator CI job uses, as ``name=sha`` lines for ``$GITHUB_OUTPUT``.

The pin is written in exactly one place, ``tests/conftest.py``: ``ENGINE_COMMIT`` (the
general-simulator commit) and ``ENGINE_SIBLINGS`` (the path-dependency checkouts its workspace
builds against). Those are the commits the committed fixtures were produced by, so building
them is building the engine the fixtures describe. This script only reads them -- with ``ast``,
so it needs neither pytest nor the package installed -- and never states a commit of its own.

Usage::

    python .github/scripts/engine_pins.py            # the pinned build
    python .github/scripts/engine_pins.py --tip      # each repository's default-branch head

``--tip`` resolves every repository's current head with ``git ls-remote``, so a tip run is still
built from, cached under, and reported as exact commits.
"""

from __future__ import annotations

import ast
import pathlib
import subprocess
import sys

CONFTEST = pathlib.Path(__file__).resolve().parents[2] / "tests" / "conftest.py"
ORG = "GLODI-Engineering"


def pinned() -> dict[str, str]:
    """``{repository: commit}`` for the engine and its siblings, read from ``conftest.py``."""
    values: dict[str, object] = {}
    for node in ast.parse(CONFTEST.read_text()).body:
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            targets = [node.target.id]
        else:
            continue
        for name in targets:
            if name in ("ENGINE_COMMIT", "ENGINE_SIBLINGS") and node.value is not None:
                values[name] = ast.literal_eval(node.value)
    engine, siblings = values["ENGINE_COMMIT"], values["ENGINE_SIBLINGS"]
    assert isinstance(engine, str) and isinstance(siblings, dict)
    return {"general-simulator": engine, **siblings}


def tip(repo: str) -> str:
    out = subprocess.run(
        ["git", "ls-remote", f"https://github.com/{ORG}/{repo}", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.split()
    return out[0]


def main(argv: list[str]) -> int:
    pins = pinned()
    if "--tip" in argv:
        pins = {repo: tip(repo) for repo in pins}
    for repo, sha in pins.items():
        if len(sha) != 40 or any(c not in "0123456789abcdef" for c in sha):
            print(f"{repo}: {sha!r} is not a full commit hash", file=sys.stderr)
            return 1
        print(f"{repo}={sha}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
