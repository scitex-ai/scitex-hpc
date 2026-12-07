"""gate.yaml loading fails closed: anything missing, unknown or loose is an error."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from scitex_hpc.gate import (
    DEFAULT_TUNNEL_PORT,
    GateConfigError,
    load_gate_config,
)


def config_error(path):
    try:
        load_gate_config(path)
    except GateConfigError as exc:
        return str(exc)
    return None


def test_valid_config_loads_realpathed_directories(gate_env):
    # Arrange
    path = gate_env.config
    # Act
    config = load_gate_config(path)
    # Assert
    assert (config.allowed_profiles, config.handle_dir, config.tunnel_port) == (
        ("tsubame",),
        gate_env.handle_dir.resolve(),
        18780,
    )


def test_default_tunnel_port_matches_tsubame_serving_design():
    # Arrange
    expected = 18780
    # Act
    port = DEFAULT_TUNNEL_PORT
    # Assert
    assert port == expected


def test_default_config_path_ignores_the_working_directory(tmp_path):
    # Arrange: a project-scoped .scitex/hpc/gate.yaml in a git checkout as cwd
    project = tmp_path / "project"
    (project / ".git").mkdir(parents=True)
    (project / ".scitex" / "hpc").mkdir(parents=True)
    (project / ".scitex" / "hpc" / "gate.yaml").write_text("{}")
    env = {**os.environ, "SCITEX_DIR": str(tmp_path / "user")}
    env.pop("SCITEX_HPC_GATE_CONFIG", None)
    code = (
        "from scitex_hpc.gate import default_config_path; print(default_config_path())"
    )
    # Act
    out = subprocess.run(
        [sys.executable, "-c", code],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    ).stdout.strip()
    # Assert
    assert out == str(tmp_path / "user" / "hpc" / "gate.yaml")


def test_missing_config_is_an_error(tmp_path):
    # Arrange
    path = tmp_path / "absent.yaml"
    # Act
    error = config_error(path)
    # Assert
    assert "unreadable" in (error or "")


@pytest.mark.parametrize(
    "text",
    [
        "",
        "[]",
        "allowed_profiles: [tsubame\n",
        "allowed_profiles: []\nhandle_dir: /h\nlog_path: /l\n",
        "allowed_profiles: ['bad name']\nhandle_dir: /h\nlog_path: /l\n",
        "allowed_profiles: [tsubame]\nlog_path: /l\n",
        "allowed_profiles: [tsubame]\nhandle_dir: rel\nlog_path: /l\n",
        "allowed_profiles: [tsubame]\nhandle_dir: /h\nlog_path: /l\nallowed_profile: [x]\n",
        "allowed_profiles: [tsubame]\nhandle_dir: /h\nlog_path: /l\ntunnel_port: 0\n",
        "allowed_profiles: [tsubame]\nhandle_dir: /h\nlog_path: /l\ntunnel_port: true\n",
        "allowed_profiles: [tsubame]\nhandle_dir: /h\nlog_path: /l\nallow_stdin_spec: 'yes'\n",
        "allowed_profiles: [tsubame]\nhandle_dir: /h\nlog_path: /l\nspec_dirs: /s\n",
        "allowed_profiles: [tsubame]\nhandle_dir: /h\nlog_path: /l\nmax_tunnel_seconds: -1\n",
    ],
    ids=[
        "empty",
        "not-a-mapping",
        "bad-yaml",
        "no-profiles",
        "bad-profile-name",
        "missing-handle-dir",
        "relative-dir",
        "unknown-key-typo",
        "port-zero",
        "port-bool",
        "stdin-flag-string",
        "spec-dirs-not-list",
        "negative-duration",
    ],
)
def test_invalid_config_is_an_error(tmp_path, text):
    # Arrange
    path = tmp_path / "gate.yaml"
    path.write_text(text)
    os.chmod(path, 0o600)
    # Act
    error = config_error(path)
    # Assert
    assert error is not None


def test_group_writable_config_is_an_error(gate_env):
    # Arrange
    os.chmod(gate_env.config, 0o620)
    # Act
    error = config_error(gate_env.config)
    # Assert
    assert "writable" in (error or "")
