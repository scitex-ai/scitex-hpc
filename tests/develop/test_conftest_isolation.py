"""No test reaches another machine or sees the keys of the person who runs it.

Every name and address here is one that belongs to no machine: `.invalid` (RFC 2606)
and 192.0.2.0/24 (RFC 5737).

The guard is in tests/conftest.py. What it does not see: a network connection that a
child interpreter opens by itself, as the audit test's version check does.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NOWHERE = "192.0.2.1"
KEY_NAMES = ("SSH_AUTH_SOCK", "GITHUB_TOKEN", "EXAMPLE_API_KEY", "AWS_PROFILE")


@pytest.fixture
def noted():
    """Read and clear the calls the guard noted, so that this test may make them."""
    # Looked up by hand: without the guard the test itself must fail, not its setup.
    folder = Path(shutil.which("ssh") or "/none/bin/ssh").parent.parent

    def take():
        calls = folder / "calls"
        text = calls.read_text() if calls.exists() else ""
        if text:
            calls.unlink()
        return text

    return take


@pytest.mark.parametrize("program", ["ssh", "scp", "sftp", "curl", "sbatch", "qsub"])
def test_a_remote_program_is_a_stand_in_that_notes_and_refuses(program, noted):
    # Arrange
    command = ["sh", "-c", f"{program} nowhere.invalid"]
    # Act
    done = subprocess.run(command, capture_output=True, text=True)
    # Assert
    assert (done.returncode, noted()) == (255, f"{program} nowhere.invalid\n")


@pytest.mark.skipif(shutil.which("rsync") is None, reason="no rsync here")
@pytest.mark.parametrize("target", ["nowhere.invalid:x", "rsync://nowhere.invalid/x"])
def test_rsync_to_another_machine_is_refused(target, noted, tmp_path):
    # Arrange
    command = ["rsync", "-a", str(tmp_path), target]
    # Act
    done = subprocess.run(command, capture_output=True)
    # Assert
    assert (done.returncode, noted()) == (255, " ".join(command) + "\n")


@pytest.mark.skipif(shutil.which("rsync") is None, reason="no rsync here")
def test_rsync_on_this_machine_still_copies(tmp_path):
    # Arrange
    (tmp_path / "a").write_text("text")
    # Act
    subprocess.run(["rsync", "-a", str(tmp_path / "a"), str(tmp_path / "b")])
    # Assert
    assert (tmp_path / "b").read_text() == "text"


@pytest.mark.skipif(shutil.which("ssh", path="/usr/bin:/bin") is None, reason="no ssh")
def test_the_real_ssh_is_refused_also_on_a_path_of_the_test(noted):
    # Arrange
    env = {"PATH": "/usr/bin:/bin"}
    # Act: `-V` prints the version; if the guard is missing nothing is contacted
    error = _error_of(subprocess.run, ["ssh", "-V"], env=env, capture_output=True)
    noted()
    # Assert
    assert type(error) is PermissionError


@pytest.mark.parametrize("kind", [socket.SOCK_STREAM, socket.SOCK_DGRAM])
def test_a_connection_to_another_address_is_refused(kind, noted):
    # Arrange
    line = socket.socket(socket.AF_INET, kind)
    line.settimeout(0.2)
    # Act
    with line:
        error = _error_of(line.connect, (NOWHERE, 9))
    # Assert
    assert (type(error), noted()) == (PermissionError, f"socket.connect {NOWHERE}\n")


def test_the_name_of_another_machine_is_not_looked_up(noted):
    # Arrange
    name = "nowhere.invalid"
    # Act
    error = _error_of(socket.create_connection, (name, 9), timeout=0.2)
    noted()
    # Assert
    assert type(error) is PermissionError


def test_a_connection_on_this_machine_is_allowed():
    # Arrange
    with socket.create_server(("127.0.0.1", 0)) as server:
        # Act
        with socket.create_connection(server.getsockname(), timeout=5) as line:
            peer = line.getpeername()[0]
    # Assert
    assert peer == "127.0.0.1"


def test_a_test_that_reaches_out_fails_even_if_it_hides_the_error(tmp_path):
    # Arrange
    folder = tmp_path / "tests"
    folder.mkdir()
    shutil.copy(ROOT / "tests" / "conftest.py", folder)
    (folder / "test_hides.py").write_text(
        "import subprocess\n\n\n"
        "def test_hides():\n    subprocess.run(['ssh', 'nowhere.invalid'])\n"
    )
    # Act
    done = _pytest(folder / "test_hides.py", {}, tmp_path)
    # Assert
    assert "reached for another machine: ssh nowhere.invalid" in done.stdout


def test_no_key_is_visible():
    # Arrange
    folder = Path.home() / ".ssh"
    # Act: names only, pytest prints what it compares
    seen = [n for n in KEY_NAMES if n in os.environ]
    # Assert
    assert (seen, folder.exists()) == ([], False)


def test_the_keys_of_the_caller_are_gone_before_the_tests(tmp_path):
    # Arrange
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh" / "id_example").write_text("made-up")
    keys = {name: "made-up" for name in KEY_NAMES}
    # Act
    one = f"{__file__}::test_no_key_is_visible"
    done = _pytest(one, {**keys, "HOME": str(tmp_path)}, ROOT)
    # Assert
    assert (done.returncode, "1 passed" in done.stdout) == (0, True)


def _error_of(call, *args, **kwargs):
    try:
        call(*args, **kwargs)
    except OSError as error:
        return error
    return None


def _pytest(target, env, cwd):
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(target)],
        capture_output=True,
        text=True,
        env={**os.environ, **env},
        cwd=cwd,
    )
