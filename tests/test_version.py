"""The package's own version, and the one thing that can make it lie.

There are two version stamps in this repository -- ``pyproject.toml``'s, which names the wheel,
and ``gsim_tools.__version__``, which is what a caller reads and what a bug report quotes -- and
nothing connected them. A release that bumped one and not the other would publish a wheel called
0.2.0 whose ``__version__`` said 0.1.0, and the only person who would find out is someone trying
to work out which version a traceback came from.

It is the first mistake available when cutting a release, and it was nearly made cutting 0.2.0:
``grep 0.1.0`` after editing ``pyproject.toml`` is what caught the second stamp. This test is
that grep, kept.
"""

import tomllib
from pathlib import Path

import gsim_tools


def test_the_package_version_is_the_one_the_wheel_will_carry() -> None:
    manifest = Path(__file__).resolve().parent.parent / "pyproject.toml"
    declared = tomllib.loads(manifest.read_text(encoding="utf-8"))["project"]["version"]
    assert gsim_tools.__version__ == declared, (
        f"pyproject.toml says {declared} and gsim_tools.__version__ says "
        f"{gsim_tools.__version__}; a release must move both"
    )
