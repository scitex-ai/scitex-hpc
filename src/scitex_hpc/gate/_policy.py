"""Parse SSH_ORIGINAL_COMMAND into one allowed verb, then authorize it.

The command string is data. It is split with ``shlex`` and matched against a
fixed table; it is never handed to a shell, ``eval`` or ``os.system``.
"""

from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path

from ._config import GateConfig

MAX_COMMAND_CHARS = 4096
MAX_TOKEN_CHARS = 1024
MAX_TOKENS = 12
STDIN = "-"

# After shlex removes quoting, every token must be made of these characters.
# Shell syntax (; & | $ ` ( ) < > * ? quotes whitespace) cannot survive, and
# neither can "--opt=value" spellings: options and values are separate tokens.
_TOKEN = re.compile(r"[A-Za-z0-9._/+-]+")

# verb -> (required options, optional options)
VERBS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "submit": (("--profile", "--spec"), ()),
    "status": (("--profile", "--job-handle"), ()),
    "fetch": (("--profile", "--job-handle"), ("--dest",)),
    "cancel": (("--profile", "--job-handle"), ()),
    "push-code": (("--profile",), ()),
    "tunnel": ((), ()),
    "help": ((), ()),
}


class GateRefusal(Exception):
    """The request is not permitted. ``reason`` is safe to show and to log."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class GateRequest:
    """A syntactically valid request: one known verb and its options."""

    verb: str
    options: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class AuthorizedRequest:
    """A request whose profile and paths passed the gate policy."""

    verb: str
    profile: str | None = None
    spec_path: Path | None = None  # None with stdin_spec=True means read stdin
    stdin_spec: bool = False
    handle_path: Path | None = None
    dest: Path | None = None


def parse_command(raw: str | None) -> GateRequest:
    """Split and shape-check the client's command; raise ``GateRefusal``."""
    if raw is None or not raw.strip():
        raise GateRefusal(
            "empty command: interactive login is not permitted with this key"
        )
    if len(raw) > MAX_COMMAND_CHARS:
        raise GateRefusal(f"command longer than {MAX_COMMAND_CHARS} characters")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise GateRefusal("command contains control characters (newline, NUL, ...)")
    try:
        tokens = shlex.split(raw, comments=False, posix=True)
    except ValueError as exc:
        raise GateRefusal(f"command cannot be tokenized: {exc}") from None
    if not tokens:
        raise GateRefusal("empty command after tokenizing")
    if len(tokens) > MAX_TOKENS:
        raise GateRefusal(f"more than {MAX_TOKENS} arguments")
    for token in tokens:
        if len(token) > MAX_TOKEN_CHARS:
            raise GateRefusal(f"argument longer than {MAX_TOKEN_CHARS} characters")
        if not _TOKEN.fullmatch(token):
            raise GateRefusal(
                "argument contains characters outside [A-Za-z0-9._/+-]: "
                + repr(token[:64])
            )
    verb, rest = tokens[0], tokens[1:]
    if verb not in VERBS:
        raise GateRefusal(
            f"verb {verb[:64]!r} is not allowed; allowed: {', '.join(VERBS)}"
        )
    required, optional = VERBS[verb]
    options: dict[str, str] = {}
    index = 0
    while index < len(rest):
        name = rest[index]
        if name not in required and name not in optional:
            raise GateRefusal(f"{verb}: unexpected argument {name[:64]!r}")
        if name in options:
            raise GateRefusal(f"{verb}: {name} given twice")
        if index + 1 >= len(rest):
            raise GateRefusal(f"{verb}: {name} needs a value")
        value = rest[index + 1]
        if value.startswith("--"):
            raise GateRefusal(f"{verb}: {name} needs a value, got option {value!r}")
        options[name] = value
        index += 2
    missing = [name for name in required if name not in options]
    if missing:
        raise GateRefusal(f"{verb}: missing {', '.join(missing)}")
    return GateRequest(verb, options)


def resolve_under(
    token: str, roots: tuple[Path, ...], *, base: Path, what: str
) -> Path:
    """Resolve ``token`` (relative to ``base`` or absolute) inside one of ``roots``.

    Refuses ``..`` outright (even when it would land back inside), then
    compares the realpath (symlinks resolved) against the realpath'd roots, so
    a symlink that escapes is refused as well.
    """
    if not roots:
        raise GateRefusal(f"no allowlisted directory is configured for {what}")
    if not token or "\0" in token:
        raise GateRefusal(f"{what}: empty path or NUL byte")
    if ".." in Path(token).parts:
        raise GateRefusal(f"{what}: '..' is not allowed in paths")
    candidate = Path(token) if os.path.isabs(token) else base / token
    real = Path(os.path.realpath(candidate))
    for root in roots:
        if real == root or root in real.parents:
            return real
    raise GateRefusal(f"{what}: path resolves outside the allowlisted directories")


def _handle_path(token: str, config: GateConfig) -> Path:
    name = token if token.endswith(".json") else token + ".json"
    path = resolve_under(
        name, (config.handle_dir,), base=config.handle_dir, what="--job-handle"
    )
    if path == config.handle_dir or not path.is_file():
        raise GateRefusal("--job-handle: no such job handle")
    return path


def authorize(request: GateRequest, config: GateConfig) -> AuthorizedRequest:
    """Apply profile and directory allowlists; raise ``GateRefusal``."""
    verb, opts = request.verb, request.options
    if verb in ("tunnel", "help"):
        return AuthorizedRequest(verb)
    profile = opts["--profile"]
    if profile not in config.allowed_profiles:
        raise GateRefusal(f"profile {profile!r} is not in the gate allowlist")
    if verb == "push-code":
        policy = config.profile_policy(profile)
        if policy.code_src is None or policy.code_dst is None:
            raise GateRefusal(
                f"push-code is disabled for {profile!r}: no code_src/code_dst in gate.yaml"
            )
        if not policy.code_src.is_dir():
            raise GateRefusal("push-code: code_src is not a directory")
        return AuthorizedRequest(verb, profile)
    if verb == "submit":
        spec = opts["--spec"]
        if spec == STDIN:
            if not config.allow_stdin_spec:
                raise GateRefusal("--spec -: stdin job specs are disabled in gate.yaml")
            return AuthorizedRequest(verb, profile, stdin_spec=True)
        base = config.spec_dirs[0] if config.spec_dirs else Path("/")
        path = resolve_under(spec, config.spec_dirs, base=base, what="--spec")
        if not path.is_file():
            raise GateRefusal("--spec: no such spec file")
        return AuthorizedRequest(verb, profile, spec_path=path)
    handle = _handle_path(opts["--job-handle"], config)
    if verb != "fetch":
        return AuthorizedRequest(verb, profile, handle_path=handle)
    if not config.fetch_dirs:
        raise GateRefusal("fetch is disabled: no fetch_dirs in gate.yaml")
    base = config.fetch_dirs[0]
    dest_token = opts.get("--dest") or handle.stem
    dest = resolve_under(dest_token, config.fetch_dirs, base=base, what="--dest")
    if dest in config.fetch_dirs:
        raise GateRefusal("--dest: name a subdirectory, not the fetch root itself")
    if dest.exists() and not dest.is_dir():
        raise GateRefusal("--dest: exists and is not a directory")
    return AuthorizedRequest(verb, profile, handle_path=handle, dest=dest)
