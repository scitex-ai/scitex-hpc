"""``run_gate``: config -> audit log -> parse -> authorize -> act -> one log line."""

from __future__ import annotations

import os
import sys
import time
from datetime import datetime, timezone

from . import _actions
from ._config import GateConfigError, load_gate_config, resolve_config_path
from ._log import open_audit_log, write_audit_record
from ._policy import GateRefusal, authorize, parse_command

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_REFUSED = 2

_RAW_EXCERPT = 200


def _say(stream, text: str) -> None:
    try:
        stream.write(f"scitex-hpc gate: {text}\n")
        stream.flush()
    except (OSError, ValueError):
        pass


def run_gate(
    raw_command: str | None,
    *,
    config_path=None,
    environ=None,
    stdin=None,
    stdout=None,
    stderr=None,
    client_factory=None,
    syncer=None,
) -> int:
    """Run one forced-command invocation and return its exit code.

    ``raw_command`` is ``SSH_ORIGINAL_COMMAND``. Exit 0: done; 1: an allowed
    action failed; 2: refused (bad config, no audit log, or policy).
    ``client_factory`` / ``syncer`` select the transport (default: real SSH via
    the configured profile and ``scitex_ssh.sync_dir``).
    """
    environ = os.environ if environ is None else environ
    stdin = sys.stdin.buffer if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    stderr = sys.stderr if stderr is None else stderr
    client_factory = client_factory or _actions.default_client_factory
    if syncer is None:
        from scitex_ssh import sync_dir as syncer

    started = time.monotonic()
    record: dict = {
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "pid": os.getpid(),
        "ssh_connection": (environ.get("SSH_CONNECTION") or "")[:200],
    }

    try:
        config = load_gate_config(config_path)
    except GateConfigError as exc:
        # No trustworthy log path without a config: say so on stderr and refuse.
        _say(stderr, f"refused: gate is not configured ({exc})")
        _say(stderr, f"config path: {resolve_config_path(config_path)}")
        return EXIT_REFUSED
    try:
        log_fd = open_audit_log(config.log_path)
    except OSError as exc:
        _say(stderr, f"refused: audit log unavailable ({exc.strerror})")
        return EXIT_REFUSED

    code = EXIT_REFUSED
    try:
        try:
            request = parse_command(raw_command)
            record["verb"] = request.verb
            record["args"] = request.options
            authorized = authorize(request, config)
        except GateRefusal as exc:
            if "verb" not in record:
                record["raw_excerpt"] = (raw_command or "")[:_RAW_EXCERPT]
            record.update(decision="deny", reason=exc.reason)
            _say(stderr, f"refused: {exc.reason}")
            code = EXIT_REFUSED
            return code
        record["decision"] = "allow"
        try:
            code = _dispatch(
                authorized,
                config,
                stdin=stdin,
                stdout=stdout,
                stderr=stderr,
                client_factory=client_factory,
                syncer=syncer,
                record=record,
            )
        except GateRefusal as exc:
            record.update(decision="deny", reason=exc.reason)
            _say(stderr, f"refused: {exc.reason}")
            code = EXIT_REFUSED
        except Exception as exc:  # the action failed; report, never retry
            message = str(exc).splitlines()[0][:300] if str(exc) else ""
            record["error"] = f"{type(exc).__name__}: {message}"
            _say(stderr, f"{request.verb} failed: {type(exc).__name__}: {message}")
            code = EXIT_FAILED
        return code
    finally:
        record["exit_code"] = code
        record["duration_s"] = round(time.monotonic() - started, 3)
        try:
            write_audit_record(log_fd, record)
        finally:
            os.close(log_fd)


def _dispatch(
    request, config, *, stdin, stdout, stderr, client_factory, syncer, record
):
    verb = request.verb
    if verb == "help":
        stdout.write(_actions.help_text(config))
        return EXIT_OK
    if verb == "tunnel":
        return _actions.tunnel(config, stderr=stderr, record=record)
    if verb == "submit":
        return _actions.submit(
            request,
            config,
            stdin=stdin,
            stdout=stdout,
            client_factory=client_factory,
            record=record,
        )
    if verb == "status":
        return _actions.status(
            request, config, stdout=stdout, client_factory=client_factory, record=record
        )
    if verb == "cancel":
        return _actions.cancel(
            request, config, stdout=stdout, client_factory=client_factory, record=record
        )
    if verb == "fetch":
        return _actions.fetch(
            request,
            config,
            stdout=stdout,
            client_factory=client_factory,
            syncer=syncer,
            record=record,
        )
    if verb == "push-code":
        return _actions.push_code(
            request,
            config,
            stdout=stdout,
            client_factory=client_factory,
            syncer=syncer,
            record=record,
        )
    raise GateRefusal(f"verb {verb!r} has no handler")
