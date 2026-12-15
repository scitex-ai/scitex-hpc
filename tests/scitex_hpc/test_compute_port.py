"""The public compute port imports without scitex-sdk or Django."""

from __future__ import annotations

import subprocess
import sys


def _run(script: str) -> str:
    out = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=60
    )
    return out.stdout.strip()


def test_importing_the_port_loads_neither_scitex_sdk_nor_django():
    # Arrange
    script = (
        "import sys\n"
        "import scitex_hpc.compute_port\n"
        "print(sorted(m for m in sys.modules"
        " if m.split('.')[0] in ('scitex_sdk', 'django')))\n"
    )
    # Act
    loaded = _run(script)
    # Assert
    assert loaded == "[]"


def test_the_port_exports_its_contract():
    # Arrange
    from scitex_hpc import compute_port

    # Act
    names = set(compute_port.__all__)
    # Assert
    assert {
        "PORT_VERSION",
        "JobRunner",
        "RunnerUnavailable",
        "QuotaExceeded",
        "InsufficientCredit",
        "InvalidJob",
        "runner",
    } <= names


def test_the_port_version_is_1_0():
    # Arrange
    from scitex_hpc import compute_port

    # Act
    version = compute_port.PORT_VERSION
    # Assert
    assert version == "1.0"


def test_unconfigured_django_settings_is_runner_unavailable():
    # Arrange
    script = (
        "from scitex_hpc.compute_port import RunnerUnavailable, runner\n"
        "try:\n"
        "    runner()\n"
        "except RunnerUnavailable:\n"
        "    print('unavailable')\n"
    )
    # Act
    result = _run(script)
    # Assert
    assert result == "unavailable"


# EOF
