"""`scitex-hpc gate` as a real process with SSH_ORIGINAL_COMMAND, as sshd runs it."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

import scitex_hpc


def run_entry_point(config, command, *, stdin=b"", timeout=60):
    """Run the console entry point (`scitex_hpc._cli:main`) via `python -m`."""
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "PYTHONPATH": os.path.dirname(os.path.dirname(scitex_hpc.__file__)),
        "SSH_CONNECTION": "127.0.0.1 50123 127.0.0.1 22",
    }
    if command is not None:
        env["SSH_ORIGINAL_COMMAND"] = command
    return subprocess.run(
        [sys.executable, "-m", "scitex_hpc", "gate", "--config", str(config)],
        input=stdin,
        env=env,
        capture_output=True,
        timeout=timeout,
    )


def test_help_runs_and_exits_zero(gate_env):
    # Arrange
    command = "help"
    # Act
    result = run_entry_point(gate_env.config, command)
    # Assert
    assert (result.returncode, b"submit --profile" in result.stdout) == (0, True)


@pytest.mark.parametrize(
    "command",
    [
        None,  # interactive login: sshd leaves SSH_ORIGINAL_COMMAND unset
        "",
        "bash -i",
        "help; id",
        "status --profile tsubame --job-handle $(id)",
        "status --profile other --job-handle tsubame-4242",
        "submit --profile tsubame --spec ../../etc/passwd",
    ],
    ids=["unset", "empty", "shell", "chain", "subst", "profile", "traversal"],
)
def test_refusals_exit_2_with_a_message(gate_env, command):
    # Arrange
    gate_env.add_handle()
    # Act
    result = run_entry_point(gate_env.config, command)
    # Assert
    assert (result.returncode, b"refused" in result.stderr, result.stdout) == (
        2,
        True,
        b"",
    )


def test_each_invocation_appends_one_json_log_line(gate_env):
    # Arrange
    commands = ["help", "help; id", None]
    # Act
    codes = [run_entry_point(gate_env.config, c).returncode for c in commands]
    records = gate_env.log_records()
    # Assert
    assert (
        codes,
        [(r["decision"], r["exit_code"]) for r in records],
        [r.get("verb") for r in records],
    ) == ([0, 2, 2], [("allow", 0), ("deny", 2), ("deny", 2)], ["help", None, None])


def test_missing_config_refuses_and_writes_no_log(gate_env):
    # Arrange
    absent = gate_env.root / "absent.yaml"
    # Act
    result = run_entry_point(absent, "help")
    # Assert
    assert (result.returncode, result.stdout, gate_env.log.exists()) == (2, b"", False)


def test_tunnel_process_ends_at_the_max_duration(gate_env):
    # Arrange
    gate_env.write_config(max_tunnel_seconds=2, tunnel_heartbeat_seconds=1)
    # Act
    result = run_entry_point(gate_env.config, "tunnel", timeout=60)
    record = gate_env.log_records()[-1]
    # Assert
    assert (
        result.returncode,
        b"heartbeat" in result.stderr,
        record["tunnel"]["end"],
        record["tunnel"]["port"],
    ) == (0, True, "max duration reached", 18780)


def test_stdin_spec_refused_when_disabled_never_reads_the_body(gate_env):
    # Arrange
    gate_env.write_config(allow_stdin_spec=False)
    body = json.dumps({"argv": ["hostname"], "working_directory": "/w"}).encode()
    # Act
    result = run_entry_point(
        gate_env.config, "submit --profile tsubame --spec -", stdin=body
    )
    # Assert
    assert result.returncode == 2
