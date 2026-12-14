"""End to end through a throwaway, unprivileged sshd on 127.0.0.1.

The authorized_keys lines are the documented install line (key "gate") and
the line WITHOUT ``port-forwarding`` (key "noforward"), so these tests show
what sshd itself enforces: no shell, the gate's verdicts, and that
``restrict`` disables forwarding unless ``port-forwarding`` re-enables it,
with ``permitopen`` limiting the target. ``port-forwarding`` also re-enables
remote (-R) listens, which only sshd_config ``AllowTcpForwarding local``
stops; the default fixture runs that documented setting. Skipped when
OpenSSH is absent.
"""

from __future__ import annotations

import getpass
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

import scitex_hpc

SSHD = shutil.which("sshd") or "/usr/sbin/sshd"
SSH = shutil.which("ssh")
KEYGEN = shutil.which("ssh-keygen")

pytestmark = pytest.mark.skipif(
    not (os.path.exists(SSHD) and SSH and KEYGEN),
    reason="OpenSSH server/client not installed",
)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for_port(port: int, deadline: float) -> bool:
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.1)
    return False


def serve_banner(port: int, banner: bytes) -> socket.socket:
    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", port))
    server.listen(8)

    def loop():
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            with conn:
                conn.sendall(banner)

    threading.Thread(target=loop, daemon=True).start()
    return server


@dataclass
class Sshd:
    port: int
    keys: dict
    permitted_port: int
    other_port: int
    log: Path
    root: Path

    def ssh(self, key, *extra, command=None, **kwargs):
        argv = [
            SSH,
            "-F",
            "/dev/null",
            "-i",
            str(self.keys[key]),
            "-p",
            str(self.port),
            "-o",
            "BatchMode=yes",
            "-o",
            "IdentitiesOnly=yes",
            "-o",
            "StrictHostKeyChecking=no",
            "-o",
            "UserKnownHostsFile=/dev/null",
            "-o",
            "ControlMaster=no",
            "-o",
            "ControlPath=none",
            "-o",
            "LogLevel=ERROR",
            *extra,
            f"{getpass.getuser()}@127.0.0.1",
        ]
        if command is not None:
            argv.append(command)
        return argv


def _keygen(path: Path) -> str:
    subprocess.run(
        [KEYGEN, "-q", "-t", "ed25519", "-N", "", "-f", str(path)],
        check=True,
        timeout=30,
    )
    return path.with_suffix(".pub").read_text().strip()


def start_sshd(root: Path, forwarding: str):
    """Start sshd with ``AllowTcpForwarding <forwarding>``; yield an ``Sshd``."""
    for sub in ("handles", "specs", "results"):
        (root / sub).mkdir(mode=0o700)
    root.chmod(0o700)  # the log directory; the gate refuses group-writable dirs
    permitted, other = free_port(), free_port()
    config = root / "gate.yaml"
    config.write_text(
        json.dumps(
            {
                "allowed_profiles": ["tsubame"],
                "handle_dir": str(root / "handles"),
                "spec_dirs": [str(root / "specs")],
                "fetch_dirs": [str(root / "results")],
                "tunnel_port": permitted,
                "max_tunnel_seconds": 30,
                "tunnel_heartbeat_seconds": 1,
                "log_path": str(root / "gate.log"),
            }
        )
    )
    os.chmod(config, 0o600)
    src = os.path.dirname(os.path.dirname(scitex_hpc.__file__))
    command = f"PYTHONPATH={src} {sys.executable} -m scitex_hpc gate --config {config}"
    host_key = root / "host_ed25519"
    _keygen(host_key)
    keys = {"gate": root / "gate_key", "noforward": root / "noforward_key"}
    pub = {name: _keygen(path) for name, path in keys.items()}
    allow = f'from="127.0.0.1,::1",permitopen="127.0.0.1:{permitted}"'
    (root / "authorized_keys").write_text(
        f'restrict,port-forwarding,command="{command}",{allow} {pub["gate"]}\n'
        f'restrict,command="{command}",{allow} {pub["noforward"]}\n'
    )
    port = free_port()
    (root / "sshd_config").write_text(
        "\n".join(
            [
                f"Port {port}",
                "ListenAddress 127.0.0.1",
                f"HostKey {host_key}",
                f"AuthorizedKeysFile {root / 'authorized_keys'}",
                f"PidFile {root / 'sshd.pid'}",
                "StrictModes no",
                "UsePAM no",
                "PasswordAuthentication no",
                "KbdInteractiveAuthentication no",
                "PubkeyAuthentication yes",
                f"AllowTcpForwarding {forwarding}",
                "LogLevel VERBOSE",
                "",
            ]
        )
    )
    sshd_log = open(root / "sshd.log", "wb")
    process = subprocess.Popen(
        [SSHD, "-D", "-e", "-f", str(root / "sshd_config")],
        stdout=subprocess.DEVNULL,
        stderr=sshd_log,
    )
    if not wait_for_port(port, time.monotonic() + 15):
        process.kill()
        sshd_log.close()
        pytest.skip(
            "unprivileged sshd did not start: " + (root / "sshd.log").read_text()[-500:]
        )
    servers = [
        serve_banner(permitted, b"permitted-ok\n"),
        serve_banner(other, b"other-ok\n"),
    ]
    yield Sshd(port, keys, permitted, other, root / "gate.log", root)
    for server in servers:
        server.close()
    process.terminate()
    process.wait(timeout=10)
    sshd_log.close()


@pytest.fixture
def sshd(tmp_path):
    """The documented install: sshd_config ``AllowTcpForwarding local``."""
    yield from start_sshd(tmp_path, "local")


@pytest.fixture
def permissive_sshd(tmp_path):
    """sshd left at ``AllowTcpForwarding yes`` (the OpenSSH default)."""
    yield from start_sshd(tmp_path, "yes")


def run(argv, timeout=60):
    return subprocess.run(
        argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout
    )


def test_help_through_sshd_exits_zero(sshd):
    # Arrange
    argv = sshd.ssh("gate", command="help")
    # Act
    result = run(argv)
    # Assert
    assert (result.returncode, b"submit --profile" in result.stdout) == (0, True)


def test_interactive_login_gets_no_shell(sshd):
    # Arrange
    argv = sshd.ssh("gate")
    # Act
    result = run(argv)
    # Assert
    assert (
        result.returncode,
        b"interactive login is not permitted" in result.stderr,
    ) == (
        2,
        True,
    )


def test_chained_shell_command_is_refused_and_not_run(sshd):
    # Arrange
    marker = sshd.root / "pwned"
    argv = sshd.ssh("gate", command=f"help; touch {marker}; id")
    # Act
    result = run(argv)
    # Assert
    assert (result.returncode, marker.exists(), b"uid=" in result.stdout) == (
        2,
        False,
        False,
    )


def test_pty_request_is_denied_by_restrict(sshd):
    # Arrange
    argv = sshd.ssh("gate", "-tt", command="id")
    # Act
    result = run(argv)
    # Assert
    assert (
        result.returncode != 0,
        b"PTY allocation request failed" in result.stderr,
        b"uid=" in result.stdout,
    ) == (True, True, False)


def read_forward(sshd, key, local_port, target_port):
    """Open `tunnel` with -L local->target; return what arrives over the forward."""
    argv = sshd.ssh(
        key, "-L", f"{local_port}:127.0.0.1:{target_port}", command="tunnel"
    )
    process = subprocess.Popen(
        argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    try:
        if not wait_for_port(local_port, time.monotonic() + 30):
            return b"<no local listener>"
        with socket.create_connection(("127.0.0.1", local_port), timeout=10) as conn:
            conn.settimeout(10)
            try:
                return conn.recv(64)
            except OSError:
                return b""
    finally:
        process.terminate()
        process.wait(timeout=10)


def test_tunnel_forwards_the_permitted_port(sshd):
    # Arrange
    local = free_port()
    # Act
    data = read_forward(sshd, "gate", local, sshd.permitted_port)
    # Assert
    assert data == b"permitted-ok\n"


def test_permitopen_blocks_any_other_port(sshd):
    # Arrange
    local = free_port()
    # Act
    data = read_forward(sshd, "gate", local, sshd.other_port)
    # Assert
    assert data == b""


def test_restrict_without_port_forwarding_blocks_the_tunnel(sshd):
    # Arrange
    local = free_port()
    # Act
    data = read_forward(sshd, "noforward", local, sshd.permitted_port)
    # Assert
    assert data == b""


def test_sshd_invocations_are_in_the_audit_log(sshd):
    # Arrange
    run(sshd.ssh("gate", command="help"))
    # Act
    records = [json.loads(line) for line in sshd.log.read_text().splitlines()]
    # Assert
    assert records[-1]["ssh_connection"].startswith("127.0.0.1 ")


def remote_listener_opens(sshd, key, extra_opts=()):
    """Ask for ``-R`` on the gate host; True if sshd started listening there."""
    remote = free_port()
    argv = sshd.ssh(
        key,
        "-o",
        "ExitOnForwardFailure=yes",
        *extra_opts,
        "-R",
        f"127.0.0.1:{remote}:127.0.0.1:{sshd.permitted_port}",
        command="tunnel",
    )
    process = subprocess.Popen(
        argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    try:
        return wait_for_port(remote, time.monotonic() + 8)
    finally:
        process.terminate()
        process.wait(timeout=10)


def test_local_only_sshd_refuses_a_remote_listen_with_the_gate_key(sshd):
    # Arrange
    key = "gate"
    # Act
    opened = remote_listener_opens(sshd, key)
    # Assert
    assert opened is False


def test_gate_key_line_alone_does_not_stop_a_remote_listen(permissive_sshd):
    # Arrange: why the docs describe AllowTcpForwarding local as optional host hardening:
    # port-forwarding re-enables -R as well, and authorized_keys has no
    # permitlisten="none" (OpenSSH rejects the whole key line).
    key = "gate"
    # Act
    opened = remote_listener_opens(permissive_sshd, key)
    # Assert
    assert opened is True


def test_local_only_sshd_still_carries_the_permitted_tunnel(sshd):
    # Arrange
    local = free_port()
    # Act
    data = read_forward(sshd, "gate", local, sshd.permitted_port)
    # Assert
    assert data == b"permitted-ok\n"
