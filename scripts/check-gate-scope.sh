#!/usr/bin/env bash
# Every gate invocation names its scope (gsim-core#170, rule 5; gsim-tools#62).
#
# `pytest` with no path collects whatever `testpaths` in pyproject.toml says today, and without it
# everything under the root, `examples/` included; `ruff check` with no path checks the current
# directory, which is the root only when the caller happens to be there. Either default can
# change what a green run checked without any gate file changing. So every pytest and `ruff check`
# invocation in scripts/gates.sh and the workflows names its path.
#
# Read: scripts/gates.sh and every workflow, comments skipped. An invocation is a line running
# `pytest` (as a command or `-m pytest`) or `ruff check`. It never passes vacuously: finding no
# invocation at all is a failure.
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

hint() { printf '  hint: %s\n' "$1"; }

files=(scripts/gates.sh)
while IFS= read -r f; do files+=("$f"); done < <(ls .github/workflows/*.yml .github/workflows/*.yaml 2>/dev/null || true)

found=0
fail=0
for f in "${files[@]}"; do
  [ -f "$f" ] || { echo "✗ $f does not exist"; fail=1; continue; }
  n=0
  while IFS= read -r line; do
    n=$((n + 1))
    code="${line%%#*}"
    # `- name: pytest` labels a step; only a command line runs one.
    case "$code" in
      *name:*) continue ;;
    esac
    for tool in pytest "ruff check"; do
      if [ "$tool" = pytest ]; then
        rest=$(printf '%s\n' "$code" | grep -oE '(^|[[:space:]])(-m[[:space:]]+)?pytest([[:space:]].*)?$' | sed -E 's/^[[:space:]]*(-m[[:space:]]+)?pytest//') || continue
      else
        rest=$(printf '%s\n' "$code" | grep -oE '(^|[[:space:]])ruff[[:space:]]+check([[:space:]].*)?$' | sed -E 's/^[[:space:]]*ruff[[:space:]]+check//') || continue
      fi
      found=$((found + 1))
      scoped=0
      for arg in $rest; do
        case "$arg" in
          -m | -k | -p | --select | --ignore) skip_next=1; continue ;;
          -*) continue ;;
        esac
        if [ "${skip_next:-0}" -eq 1 ]; then skip_next=0; continue; fi
        if git ls-files --error-unmatch -- "$arg" >/dev/null 2>&1 || [ "$arg" = . ] || [ -n "$(git ls-files -- "$arg" | head -1)" ]; then
          scoped=1
        fi
      done
      skip_next=0
      if [ "$scoped" -eq 1 ]; then
        echo "✓ $f:$n: $tool names its path"
      else
        echo "✗ $f:$n runs $tool without naming a tracked path:$code"
        fail=1
      fi
    done
  done <"$f"
done

if [ "$found" -eq 0 ]; then
  echo "✗ no pytest or ruff check invocation found in ${files[*]}"
  hint "if the gate moved, this script is not reading where it is"
  exit 1
fi
if [ "$fail" -ne 0 ]; then
  hint "name the path the invocation is meant to cover: 'pytest tests', 'ruff check .'"
  exit 1
fi
