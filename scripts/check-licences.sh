#!/usr/bin/env bash
# The package declares one licence and both built distributions ship its text (gsim-core#170,
# rule 4; gsim-tools#62).
#
# The wheel and the sdist go out as GitHub release assets (wheels.yml). Cargo was found never to
# look above a crate directory, so fourteen of seventeen crates shipped with no licence; a Python
# build backend can drop a file just as quietly. So this checks the things that must agree: what
# pyproject.toml declares, what LICENSE says, and what each built distribution carries -- read
# from the built files, not from the build configuration.
set -euo pipefail

cd "$(dirname "$0")/.."

readonly HEADER="GNU AFFERO GENERAL PUBLIC LICENSE"
readonly CLASSIFIER="License :: OSI Approved :: GNU Affero General Public License v3 or later (AGPLv3+)"

fail=0
note() { printf '  %s\n' "$1"; fail=1; }
hint() { printf '  hint: %s\n' "$1"; }

echo "Licences:"

if grep -qE '^license[[:space:]]*=[[:space:]]*\{[[:space:]]*file[[:space:]]*=[[:space:]]*"LICENSE"[[:space:]]*\}' pyproject.toml; then
  echo "  ✓ pyproject.toml declares the licence as the file LICENSE"
else
  note "✗ pyproject.toml does not declare license = { file = \"LICENSE\" }"
fi
if grep -qF "\"$CLASSIFIER\"" pyproject.toml; then
  echo "  ✓ pyproject.toml's classifier is AGPLv3+"
else
  note "✗ pyproject.toml has no '$CLASSIFIER' classifier"
fi
if head -2 LICENSE | grep -q "$HEADER"; then
  echo "  ✓ LICENSE is the $HEADER text"
else
  note "✗ LICENSE does not begin with the $HEADER text"
fi

out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
if ! uv build --quiet --out-dir "$out" >"$out/build.log" 2>&1; then
  cat "$out/build.log"
  note "✗ uv build failed, so no distribution could be checked"
else
  # Every built file is read, and having built none is a failure rather than a pass.
  if ! .venv/bin/python - "$out" LICENSE <<'PY'
import pathlib, sys, tarfile, zipfile

out, licence = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]).read_bytes()
wheels, sdists = sorted(out.glob("*.whl")), sorted(out.glob("*.tar.gz"))
ok = bool(wheels) and bool(sdists)
if not wheels:
    print("  ✗ the build produced no wheel")
if not sdists:
    print("  ✗ the build produced no sdist")
for wheel in wheels:
    with zipfile.ZipFile(wheel) as z:
        hits = [n for n in z.namelist() if ".dist-info/" in n and n.rsplit("/", 1)[-1] == "LICENSE"]
        if not hits:
            print(f"  ✗ {wheel.name} carries no LICENSE in its .dist-info")
            ok = False
        elif any(z.read(n) != licence for n in hits):
            print(f"  ✗ {wheel.name}'s LICENSE differs from the root LICENSE")
            ok = False
        else:
            print(f"  ✓ {wheel.name} carries LICENSE ({hits[0]})")
for sdist in sdists:
    with tarfile.open(sdist) as t:
        hits = [m for m in t.getmembers() if m.isfile() and m.name.count("/") == 1 and m.name.endswith("/LICENSE")]
        if not hits:
            print(f"  ✗ {sdist.name} carries no top-level LICENSE")
            ok = False
        elif t.extractfile(hits[0]).read() != licence:
            print(f"  ✗ {sdist.name}'s LICENSE differs from the root LICENSE")
            ok = False
        else:
            print(f"  ✓ {sdist.name} carries LICENSE ({hits[0].name})")
sys.exit(0 if ok else 1)
PY
  then
    fail=1
  fi
fi

if [ "$fail" -ne 0 ]; then
  hint "the licence is declared in pyproject.toml and shipped by the build backend; fix the declaration or the build configuration, never this check"
  exit 1
fi
