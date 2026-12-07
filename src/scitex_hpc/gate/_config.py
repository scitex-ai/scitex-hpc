"""Gate configuration: one strict YAML file; anything missing or odd refuses all."""

from __future__ import annotations

import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml

from ..scheduler._models import identifier

ENV_CONFIG = "SCITEX_HPC_GATE_CONFIG"
DEFAULT_TUNNEL_PORT = 18780
DEFAULT_MAX_TUNNEL_SECONDS = 3600
DEFAULT_HEARTBEAT_SECONDS = 30
_MAX_CONFIG_BYTES = 64 * 1024

_REQUIRED = ("allowed_profiles", "handle_dir", "log_path")
_OPTIONAL = (
    "spec_dirs",
    "fetch_dirs",
    "allow_stdin_spec",
    "tunnel_port",
    "max_tunnel_seconds",
    "tunnel_heartbeat_seconds",
    "hpc_config",
)


class GateConfigError(ValueError):
    """The gate configuration is missing or invalid; the gate refuses everything."""


@dataclass(frozen=True)
class GateConfig:
    """Validated gate policy. Every directory is absolute and already realpath'd."""

    allowed_profiles: tuple[str, ...]
    handle_dir: Path
    log_path: Path
    spec_dirs: tuple[Path, ...] = ()
    fetch_dirs: tuple[Path, ...] = ()
    allow_stdin_spec: bool = False
    tunnel_port: int = DEFAULT_TUNNEL_PORT
    max_tunnel_seconds: int = DEFAULT_MAX_TUNNEL_SECONDS
    tunnel_heartbeat_seconds: int = DEFAULT_HEARTBEAT_SECONDS
    hpc_config: Path | None = None


def default_config_path() -> Path:
    """``$SCITEX_DIR/hpc/gate.yaml`` (``~/.scitex/hpc/gate.yaml``).

    Deliberately NOT project-scope aware: a forced command must not change
    policy depending on which git checkout happens to be the working directory.
    """
    root = os.environ.get("SCITEX_DIR") or str(Path.home() / ".scitex")
    return Path(root).expanduser() / "hpc" / "gate.yaml"


def resolve_config_path(explicit: str | os.PathLike | None = None) -> Path:
    """``--config`` > ``$SCITEX_HPC_GATE_CONFIG`` > ``default_config_path()``."""
    if explicit:
        return Path(explicit)
    env = os.environ.get(ENV_CONFIG)
    return Path(env) if env else default_config_path()


def _absolute_path(value, key: str, *, resolve: bool = True) -> Path:
    """Expand ``~``; require an absolute path; realpath it unless ``resolve=False``."""
    if not isinstance(value, str) or not value or "\0" in value:
        raise GateConfigError(f"{key} must be a nonempty path string")
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise GateConfigError(f"{key} must be absolute (or start with ~/): {value!r}")
    return Path(os.path.realpath(path)) if resolve else path


def _absolute_paths(value, key: str) -> tuple[Path, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise GateConfigError(f"{key} must be a list of directories")
    return tuple(_absolute_path(item, key) for item in value)


def _integer(value, key: str, low: int, high: int) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not low <= value <= high
    ):
        raise GateConfigError(f"{key} must be an integer in [{low}, {high}]")
    return value


def _check_file_ownership(path: Path) -> None:
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise GateConfigError(f"Gate config is not a regular file: {path}")
    if info.st_uid != os.geteuid():
        raise GateConfigError(f"Gate config must be owned by the gate user: {path}")
    if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise GateConfigError(
            f"Gate config must not be group- or world-writable: {path}"
        )


def load_gate_config(path: str | os.PathLike | None = None) -> GateConfig:
    """Load and validate the gate config; raise ``GateConfigError`` on any doubt.

    Unknown keys are errors (a typo must not silently drop a restriction).
    """
    source = resolve_config_path(path)
    try:
        _check_file_ownership(source)
        raw = source.read_bytes()
    except OSError as exc:
        raise GateConfigError(f"Gate config unreadable: {source} ({exc.strerror})")
    if len(raw) > _MAX_CONFIG_BYTES:
        raise GateConfigError("Gate config is implausibly large")
    try:
        data = yaml.safe_load(raw.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise GateConfigError(f"Gate config is not valid YAML: {exc}") from None
    if not isinstance(data, Mapping):
        raise GateConfigError("Gate config must be a YAML mapping")
    unknown = sorted(set(data) - set(_REQUIRED) - set(_OPTIONAL))
    if unknown:
        raise GateConfigError(f"Unknown gate config keys: {unknown}")
    missing = [key for key in _REQUIRED if data.get(key) is None]
    if missing:
        raise GateConfigError(f"Missing gate config keys: {missing}")

    profiles = data["allowed_profiles"]
    if not isinstance(profiles, list) or not profiles:
        raise GateConfigError("allowed_profiles must be a nonempty list")
    try:
        allowed = tuple(identifier(name, "allowed profile") for name in profiles)
    except ValueError as exc:
        raise GateConfigError(str(exc)) from None

    stdin_spec = data.get("allow_stdin_spec", False)
    if not isinstance(stdin_spec, bool):
        raise GateConfigError("allow_stdin_spec must be true or false")
    hpc_config = data.get("hpc_config")
    return GateConfig(
        allowed_profiles=allowed,
        handle_dir=_absolute_path(data["handle_dir"], "handle_dir"),
        # Not realpath'd: the log is opened with O_NOFOLLOW, so a symlink planted
        # at log_path is refused instead of being followed to its target.
        log_path=_absolute_path(data["log_path"], "log_path", resolve=False),
        spec_dirs=_absolute_paths(data.get("spec_dirs"), "spec_dirs"),
        fetch_dirs=_absolute_paths(data.get("fetch_dirs"), "fetch_dirs"),
        allow_stdin_spec=stdin_spec,
        tunnel_port=_integer(
            data.get("tunnel_port", DEFAULT_TUNNEL_PORT), "tunnel_port", 1, 65535
        ),
        max_tunnel_seconds=_integer(
            data.get("max_tunnel_seconds", DEFAULT_MAX_TUNNEL_SECONDS),
            "max_tunnel_seconds",
            1,
            7 * 24 * 3600,
        ),
        tunnel_heartbeat_seconds=_integer(
            data.get("tunnel_heartbeat_seconds", DEFAULT_HEARTBEAT_SECONDS),
            "tunnel_heartbeat_seconds",
            1,
            3600,
        ),
        hpc_config=None
        if hpc_config is None
        else _absolute_path(hpc_config, "hpc_config"),
    )
