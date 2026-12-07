"""Gate configuration: one strict YAML file; anything missing or odd refuses all."""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from ..scheduler._models import group_name, identifier, remote_path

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
    "profiles",
)
_PROFILE_KEYS = (
    "code_src",
    "code_dst",
    "code_excludes",
    "code_delete",
    "post_fetch_chgrp",
)
# Remote code_dst and rsync exclude patterns: no whitespace, quotes, ':' or shell syntax.
_REMOTE_DIR = re.compile(r"~?/[A-Za-z0-9._/+-]+")
_EXCLUDE = re.compile(r"[A-Za-z0-9._/*?+-]+")


class GateConfigError(ValueError):
    """The gate configuration is missing or invalid; the gate refuses everything."""


@dataclass(frozen=True)
class ProfilePolicy:
    """Per-profile extras in ``gate.yaml`` ``profiles:``; all optional.

    ``code_src`` (laptop dir, realpath'd) and ``code_dst`` (cluster dir) enable
    ``push-code``; ``post_fetch_chgrp`` makes ``fetch`` run ``chgrp -R`` on the
    job's remote directory after a successful pull.
    """

    code_src: Path | None = None
    code_dst: str | None = None
    code_excludes: tuple[str, ...] = ()
    code_delete: bool = False
    post_fetch_chgrp: str | None = None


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
    profiles: Mapping[str, ProfilePolicy] = field(default_factory=dict)

    def profile_policy(self, profile: str) -> ProfilePolicy:
        return self.profiles.get(profile, ProfilePolicy())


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


def _profile_policy(name: str, value) -> ProfilePolicy:
    where = f"profiles.{name}"
    if not isinstance(value, Mapping):
        raise GateConfigError(f"{where} must be a mapping")
    unknown = sorted(set(value) - set(_PROFILE_KEYS))
    if unknown:
        raise GateConfigError(f"Unknown keys in {where}: {unknown}")
    src, dst = value.get("code_src"), value.get("code_dst")
    if (src is None) != (dst is None):
        raise GateConfigError(f"{where}: code_src and code_dst go together")
    if dst is not None:
        if not isinstance(dst, str) or not _REMOTE_DIR.fullmatch(dst):
            raise GateConfigError(f"{where}.code_dst must be an absolute or ~/ path")
        try:
            remote_path(dst)
        except ValueError as exc:
            raise GateConfigError(f"{where}.code_dst: {exc}") from None
        if dst.rstrip("/") in ("", "~"):
            raise GateConfigError(f"{where}.code_dst must not be / or ~")
    excludes = value.get("code_excludes") or []
    if not isinstance(excludes, list) or not all(
        isinstance(p, str) and _EXCLUDE.fullmatch(p) for p in excludes
    ):
        raise GateConfigError(
            f"{where}.code_excludes must be a list of patterns of [A-Za-z0-9._/*?+-]"
        )
    delete = value.get("code_delete", False)
    if not isinstance(delete, bool):
        raise GateConfigError(f"{where}.code_delete must be true or false")
    group = value.get("post_fetch_chgrp")
    if group is not None:
        try:
            group_name(group, f"{where}.post_fetch_chgrp")
        except ValueError as exc:
            raise GateConfigError(str(exc)) from None
    return ProfilePolicy(
        code_src=None if src is None else _absolute_path(src, f"{where}.code_src"),
        code_dst=dst,
        code_excludes=tuple(excludes),
        code_delete=delete,
        post_fetch_chgrp=group,
    )


def _profile_policies(value, allowed: tuple[str, ...]) -> dict[str, ProfilePolicy]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise GateConfigError("profiles must be a mapping of profile name -> settings")
    stray = sorted(set(value) - set(allowed))
    if stray:
        raise GateConfigError(f"profiles not in allowed_profiles: {stray}")
    return {name: _profile_policy(name, item) for name, item in value.items()}


def check_directory_permissions(config: GateConfig) -> None:
    """Refuse unless every allowlisted directory that exists is the gate user's own.

    Covers handle_dir, spec_dirs, fetch_dirs, each code_src and the log
    directory: owned by the running user and not group- or world-writable
    (e.g. 0700). Directories that do not exist yet are created by the gate
    itself (owned by it) and are not an error here.
    """
    directories = [config.handle_dir, config.log_path.parent]
    directories += [*config.spec_dirs, *config.fetch_dirs]
    directories += [p.code_src for p in config.profiles.values() if p.code_src]
    for directory in directories:
        try:
            info = os.stat(directory)
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise GateConfigError(f"cannot stat {directory} ({exc.strerror})")
        if not stat.S_ISDIR(info.st_mode):
            raise GateConfigError(f"allowlisted path is not a directory: {directory}")
        if info.st_uid != os.geteuid():
            raise GateConfigError(f"directory not owned by the gate user: {directory}")
        if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            raise GateConfigError(
                f"directory is group- or world-writable (use 0700): {directory}"
            )


def load_gate_config(path: str | os.PathLike | None = None) -> GateConfig:
    """Load and validate the gate config; raise ``GateConfigError`` on any doubt.

    Unknown keys are errors (a typo must not silently drop a restriction).
    Allowlisted directories must be owner-only (``check_directory_permissions``).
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
    config = GateConfig(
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
        profiles=_profile_policies(data.get("profiles"), allowed),
    )
    check_directory_permissions(config)
    return config
