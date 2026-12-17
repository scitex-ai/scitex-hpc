"""scitex-hpc CLI package.

Re-exports ``main`` and the click ``cli`` group so existing imports
``from scitex_hpc._cli import main`` continue to work.

``scitex-hpc hook check`` runs before every shell command an agent issues,
so :func:`main` dispatches it without importing the click command tree (and
with it pydantic, scitex-ssh and the scheduler stack). Everything else, and
the ``cli`` / ``Reservation`` names, load on first use.
"""

from __future__ import annotations

from typing import Optional, Sequence

__all__ = ["Reservation", "cli", "main"]


def main(argv: Optional[Sequence[str]] = None) -> int:
    import sys

    args = list(sys.argv[1:] if argv is None else argv)
    if args[:2] == ["hook", "check"] and not {"-h", "--help"} & set(args[2:]):
        from ..site_policy._hook import main as hook_main

        return hook_main(args[2:])
    from ._root import main as root_main

    return root_main(args)


def __getattr__(name):
    if name == "cli":
        from ._root import cli

        return cli
    if name == "Reservation":  # re-export for legacy tests
        from .._reservation import Reservation

        return Reservation
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
