#!/usr/bin/env bash
# The gate the documents name is the gate CI runs (gsim-core#170, rule 6; gsim-tools#62).
#
# AGENTS.md and CONTRIBUTING.md each spelled the gate as three commands under "CI runs the same
# three", and ci.yml repeated them inline; README.md had a fourth spelling. Nothing held them
# together. So there is one gate, scripts/gates.sh, and this checks that:
#   - ci.yml runs it;
#   - AGENTS.md, README.md and CONTRIBUTING.md each name it;
#   - none of their code blocks spells a pytest or ruff command of its own, which is how the
#     variants would come back.
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

hint() { printf '  hint: %s\n' "$1"; }
fail=0

if grep -qE '^[[:space:]]*(-[[:space:]]+)?run:[[:space:]]*\./scripts/gates\.sh[[:space:]]*$' .github/workflows/ci.yml; then
  echo "✓ ci.yml runs scripts/gates.sh"
else
  echo "✗ .github/workflows/ci.yml has no step running ./scripts/gates.sh"
  fail=1
fi

for doc in AGENTS.md README.md CONTRIBUTING.md; do
  if grep -q 'scripts/gates.sh' "$doc"; then
    echo "✓ $doc names scripts/gates.sh"
  else
    echo "✗ $doc does not name scripts/gates.sh"
    fail=1
  fi
  while IFS= read -r line; do
    echo "✗ $doc spells a gate command of its own: $line"
    fail=1
  done < <(awk '/^[[:space:]]*```/ { inside = !inside; next }
                inside && /(^|[[:space:]])(-m[[:space:]]+)?(pytest|ruff)([[:space:]]|$)/ { print }' "$doc")
done

if [ "$fail" -ne 0 ]; then
  hint "change scripts/gates.sh and point the documents at it, rather than listing commands"
  exit 1
fi
