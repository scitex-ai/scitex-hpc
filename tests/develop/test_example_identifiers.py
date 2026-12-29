"""Texts and samples use invented accounts, projects, paths and job numbers.

Checked by shape only: this file holds no real name. A file that needs a value
of a real site to work is named in ``SITE_FILES`` with the shapes it may hold.
"""

from __future__ import annotations

import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_TOPS = ("src", "docs", "examples", "scripts", "tests", ".github")
_SUFFIXES = {"", ".conf", ".html", ".js", ".md", ".py", ".rst", ".service"}
_SUFFIXES |= {".sh", ".timer", ".toml", ".txt", ".yaml", ".yml"}

# Each pattern captures the value; ``_INVENTED`` says which values are fine.
SHAPES = {
    "id": r"(?i)\b(?:[ug]id=\d+|(?:user|group)id=)\(?([a-z][\w-]*)\(?",
    "home": r"/home/(?:\d+/)?([A-Za-z][\w-]*)/",
    "project": r"(?:/\w+)+/projects/([A-Za-z][\w-]*)/?",
    "account": r"(?i)(?:\baccount\b\W{1,3}(?:default=\W)?|-j )([a-z]+\d{3,})\b",
    "job": r"(?i)job(?:[-_ ]?id)?\W{1,3}(?!20[12]\d[01])([1-9]\d{7})\b",
    "host": r"\b([\w-]+(?:\.[\w-]+)+\.(?:ac\.jp|edu\.au|edu))\b",
}
_INVENTED = re.compile(r"(?i)example|12345\d{3}$|(?:u|user|agent|runner)$")

SITE_FILES = {
    # Site policies, and the tests that match a host name to a policy.
    "src/scitex_hpc/site_policy/policies/spartan.yaml": {"host"},
    "src/scitex_hpc/site_policy/policies/tsubame4.yaml": {"host"},
    "src/scitex_hpc/_skills/scitex-hpc/19_scheduler-portability.md": {"host"},
    "tests/scitex_hpc/site_policy/test__hook.py": {"host"},
    "tests/scitex_hpc/site_policy/test__registry.py": {"host"},
    # Built-in defaults of commands and of the scripts that run on the site.
    ".github/ci/exec-in-sif.sh": {"project"},
    "scripts/ci-pooled-supervisor.sh": {"account", "project"},
    "scripts/ci-runner-dup-watch.sh": {"project"},
    "scripts/ci-runner-health.sh": {"project"},
    "src/scitex_hpc/_cli/_ci_runners_common.py": {"project"},
    "src/scitex_hpc/_cli/_ci_runners_supervisor.py": {"account"},
    "src/scitex_hpc/_quota.py": {"project"},
    "src/scitex_hpc/lock_census/index-lock-census.sh": {"project"},
    "src/scitex_hpc/login_guard/_profile.py": {"account"},
    "src/scitex_hpc/login_guard/login-guard.sh": {"account"},
    "src/scitex_hpc/model_serve/experiments/qwen38-tp1-canary.sh": {"project"},
    "src/scitex_hpc/model_serve/experiments/sglang-qwen38-canary.sh": {"project"},
    "src/scitex_hpc/systemd_alarm/scitex-unit-failed@.service": {"home"},
}


def _texts():
    paths = list(_ROOT.glob("*.md"))
    for top in _TOPS:
        paths += (_ROOT / top).rglob("*")
    for path in paths:
        if path.suffix in _SUFFIXES and path.is_file() and "_static" not in path.parts:
            yield path.relative_to(_ROOT).as_posix(), path.read_text(errors="ignore")


def test_texts_hold_only_invented_identifiers():
    # Arrange
    texts = list(_texts())
    # Act
    found = [
        f"{name}:{text.count(chr(10), 0, match.start()) + 1}: {shape}"
        for name, text in texts
        for shape, pattern in SHAPES.items()
        if shape not in SITE_FILES.get(name, ())
        for match in re.finditer(pattern, text)
        if not _INVENTED.match(match[1])
    ]
    # Assert
    assert found == []
