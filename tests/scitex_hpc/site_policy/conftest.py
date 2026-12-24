"""Isolate every site-policy test in its own SciTeX state directory.

The ledger and approvals are host-wide by design; a test that wrote to the
real ~/.scitex/hpc/ledger would eat into the user's actual TSUBAME budget.
"""

from __future__ import annotations

import os

import pytest

_CLEARED = (
    "SCITEX_HPC_LEDGER_DIR",
    "SCITEX_HPC_APPROVALS_DIR",
    "SCITEX_HPC_LOCAL_SITE",
    "SCITEX_HPC_ACTOR",
)


@pytest.fixture(autouse=True)
def isolated_state(tmp_path):
    state = tmp_path / "scitex"
    work = tmp_path / "work"
    work.mkdir()
    saved = {k: os.environ.get(k) for k in ("SCITEX_DIR",) + _CLEARED}
    old_cwd = os.getcwd()
    os.environ["SCITEX_DIR"] = str(state)
    for var in _CLEARED:
        os.environ.pop(var, None)
    os.chdir(work)
    try:
        yield state
    finally:
        os.chdir(old_cwd)
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def write_policy(directory, site, text):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{site}.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def make_repo(root):
    (root / ".git").mkdir(parents=True)
    return root


def raised(exc_type, call):
    """Run ``call`` and return the ``exc_type`` it raised (fail if none)."""
    try:
        call()
    except exc_type as exc:
        return exc
    pytest.fail(f"{exc_type.__name__} was not raised")
