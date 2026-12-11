#!/usr/bin/env python3
"""Write the gsim_py build recipe into README.md from the one place it is stated.

The recipe is ``_GSIM_PY_HELP`` in ``src/gsim_tools/schematic.py``: the message
``GsimPyNotAvailable`` carries, which is what a user without the extension actually sees. The
README used to restate it by hand, and by 2026-12-11 the README, ``pyproject.toml``, the example
header and the message gave three different recipes. Now the README quotes the message between
these markers and nothing else repeats it:

    <!-- generated:gsim-py-recipe (scripts/gen-gsim-py-recipe.py) - do not edit by hand -->
    ...
    <!-- /generated:gsim-py-recipe -->

The string is read with ``ast``, not by importing the package, so the script needs no install
and cannot run any of the package's code.

    scripts/gen-gsim-py-recipe.py           rewrite the README section
    scripts/gen-gsim-py-recipe.py --check   exit 1 and print the diff if it is out of date

``scripts/gates.sh`` runs ``--check``. A missing source, constant or marker fails both modes.
"""

from __future__ import annotations

import ast
import difflib
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCE = ROOT / "src" / "gsim_tools" / "schematic.py"
PAGE = ROOT / "README.md"
CONSTANT = "_GSIM_PY_HELP"
BEGIN = "<!-- generated:gsim-py-recipe (scripts/gen-gsim-py-recipe.py) - do not edit by hand -->"
END = "<!-- /generated:gsim-py-recipe -->"


def fail(message: str) -> None:
    print(f"gen-gsim-py-recipe: {message}", file=sys.stderr)
    sys.exit(1)


def recipe() -> str:
    try:
        tree = ast.parse(SOURCE.read_text(encoding="utf-8"), filename=str(SOURCE))
    except OSError as exc:
        fail(f"cannot read {SOURCE.relative_to(ROOT)}: {exc}")
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == CONSTANT
        ):
            value = ast.literal_eval(node.value)
            if not isinstance(value, str) or not value.strip():
                fail(f"{CONSTANT} is not a non-empty string literal")
            return value
    fail(f"{SOURCE.relative_to(ROOT)} has no module-level {CONSTANT} = '...'")
    raise AssertionError("unreachable")


def render(page: str, text: str) -> str:
    if page.count(BEGIN) != 1 or page.count(END) != 1:
        fail(f"{PAGE.name} must contain each marker exactly once:\n  {BEGIN}\n  {END}")
    head, rest = page.split(BEGIN, 1)
    _, tail = rest.split(END, 1)
    if "```" in text:
        fail(f"{CONSTANT} contains a code fence, which would break the README's block")
    body = f"\n```text\n{text}\n```\n"
    return f"{head}{BEGIN}{body}{END}{tail}"


def main(argv: list[str]) -> int:
    check = argv[1:] == ["--check"]
    if argv[1:] and not check:
        fail("usage: gen-gsim-py-recipe.py [--check]")
    try:
        current = PAGE.read_text(encoding="utf-8")
    except OSError as exc:
        fail(f"cannot read {PAGE.name}: {exc}")
    wanted = render(current, recipe())
    if not check:
        if wanted != current:
            PAGE.write_text(wanted, encoding="utf-8")
            print(f"rewrote the gsim_py recipe in {PAGE.name}")
        else:
            print(f"{PAGE.name}'s gsim_py recipe is already GsimPyNotAvailable's message")
        return 0
    if wanted != current:
        sys.stdout.writelines(
            difflib.unified_diff(
                current.splitlines(keepends=True),
                wanted.splitlines(keepends=True),
                f"{PAGE.name} (committed)",
                f"{PAGE.name} (from {CONSTANT})",
            )
        )
        print(
            f"\n{PAGE.name}'s gsim_py recipe is not {CONSTANT} in "
            f"{SOURCE.relative_to(ROOT)}. Edit the message there, never the README, then run "
            "scripts/gen-gsim-py-recipe.py.",
            file=sys.stderr,
        )
        return 1
    print(f"{PAGE.name}'s gsim_py recipe is GsimPyNotAvailable's message")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
