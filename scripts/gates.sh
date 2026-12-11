#!/usr/bin/env bash
# The gate. What AGENTS.md, README.md and CONTRIBUTING.md tell you to run before pushing, and what
# CI's "Python" jobs run -- the same file, so the documented gate and the green check cannot be
# two things with one name (gsim-core#170, rule 6; gsim-tools#62).
#
# It needs the environment the documents set up first (`uv venv && uv pip install -e '.[dev]'`),
# and `uv` on PATH for the licence check's build.
#
# Every invocation names its scope (rule 5): pytest is given `tests`, because without a path it
# collects whatever `testpaths` says today, and the root holds `examples/` too. ruff is given `.`,
# the whole repository, on purpose. `check-gate-scope.sh` rejects the unscoped forms.
#
# What does not run here, and why -- each runs in CI as its own job:
#   - check-skill-copies.sh (`shared-files-match-gsim-core` in ci.yml): it fetches gsim-core's
#     files over the network;
#   - the tests that need gsim_py or the simulator: they skip here without them, and run in
#     bindings.yml (which runs this file with a built gsim_py) and simulator.yml;
#   - the wheel's release path (wheels.yml): it runs on a tag push.
set -euo pipefail

cd "$(dirname "$0")/.."

step() { printf '\n== %s\n' "$*"; }

step "ruff"
.venv/bin/python -m ruff check .

step "pytest"
.venv/bin/python -m pytest -q -rs tests

step "README's gsim_py recipe is GsimPyNotAvailable's message"
.venv/bin/python scripts/gen-gsim-py-recipe.py --check

step "repository checks"
./scripts/check-licences.sh
./scripts/check-anchored-statements.sh
./scripts/check-advertised-gates-tracked.sh
./scripts/check-gate-scope.sh
./scripts/check-documented-gate-is-ci.sh

printf '\nAll gates passed.\n'
