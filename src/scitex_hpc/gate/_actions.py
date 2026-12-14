"""The allowed gate actions. Each calls scitex-hpc Python code with typed values."""

from __future__ import annotations

import json
import os
import signal
import time
from dataclasses import asdict
from pathlib import Path

from ..scheduler import ComputeClient, JobHandle, load_profile
from ..scheduler._models import batch_request_from_json, remote_path
from ._config import GateConfig
from ._policy import VERBS, AuthorizedRequest, GateRefusal

MAX_SPEC_BYTES = 64 * 1024
MAX_HANDLE_BYTES = 16 * 1024
META_SUFFIX = ".meta.json"


def default_hpc_config(config: GateConfig) -> Path:
    """gate.yaml ``hpc_config`` > ``$SCITEX_DIR/hpc/config.yaml`` (not cwd-dependent)."""
    if config.hpc_config is not None:
        return config.hpc_config
    root = os.environ.get("SCITEX_DIR") or str(Path.home() / ".scitex")
    return Path(root).expanduser() / "hpc" / "config.yaml"


def default_client_factory(profile: str, config: GateConfig) -> ComputeClient:
    return ComputeClient(load_profile(profile, path=default_hpc_config(config)))


def _read_limited(path: Path, limit: int, what: str) -> str:
    with open(path, "rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise GateRefusal(f"{what} is larger than {limit} bytes")
    return data.decode("utf-8")


def _load_handle(path: Path) -> JobHandle:
    data = json.loads(_read_limited(path, MAX_HANDLE_BYTES, "job handle"))
    if not isinstance(data, dict):
        raise ValueError("Job handle must be a JSON object returned by submit")
    return JobHandle(**data)


def _meta_path(handle_path: Path) -> Path:
    return handle_path.with_name(handle_path.stem + META_SUFFIX)


def _load_meta(handle_path: Path) -> dict | None:
    meta = _meta_path(handle_path)
    if not meta.is_file():
        return None
    data = json.loads(_read_limited(meta, MAX_HANDLE_BYTES, "handle metadata"))
    return data if isinstance(data, dict) else None


def _check_profile(request: AuthorizedRequest, meta: dict | None) -> None:
    if meta is not None and meta.get("profile") != request.profile:
        raise GateRefusal("--job-handle was submitted under a different profile")


def _write_new(path: Path, payload: dict) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
        handle.write("\n")


def _store_handle(config: GateConfig, profile: str, job: JobHandle, spec) -> str:
    """Save the handle (plain JobHandle JSON, usable by ``compute status``) + meta."""
    config.handle_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = f"{profile}-{job.native_id}"
    if (config.handle_dir / f"{name}.json").exists():
        name = f"{name}-{time.time_ns()}"
    _write_new(config.handle_dir / f"{name}.json", asdict(job))
    _write_new(
        config.handle_dir / f"{name}{META_SUFFIX}",
        {
            "profile": profile,
            "working_directory": spec.working_directory,
            "submitted_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        },
    )
    return name


def submit(request, config, *, stdin, stdout, client_factory, record) -> int:
    if request.stdin_spec:
        data = stdin.read(MAX_SPEC_BYTES + 1)
        if isinstance(data, str):
            data = data.encode("utf-8")
        if len(data) > MAX_SPEC_BYTES:
            raise GateRefusal(f"stdin spec is larger than {MAX_SPEC_BYTES} bytes")
        record["spec"] = {"source": "stdin", "bytes": len(data)}
        text = data.decode("utf-8")
    else:
        record["spec"] = {"source": str(request.spec_path)}
        text = _read_limited(request.spec_path, MAX_SPEC_BYTES, "spec file")
    try:
        spec = batch_request_from_json(text)
    except (ValueError, TypeError) as exc:
        raise GateRefusal(f"job spec rejected by the BatchRequest schema: {exc}")
    client = client_factory(request.profile, config)
    job = client.submit(spec)
    record["native_id"] = job.native_id
    try:
        name = _store_handle(config, request.profile, job, spec)
    except OSError as exc:
        # The job IS submitted: never hide its identity behind a storage error.
        stdout.write(json.dumps({"job_handle": None, "job": asdict(job)}) + "\n")
        raise RuntimeError(
            f"job {job.native_id} was submitted but its handle could not be "
            f"stored ({exc.strerror}); do not resubmit"
        ) from exc
    record["job_handle"] = name
    stdout.write(
        json.dumps(
            {
                "job_handle": name,
                "job": asdict(job),
                "working_directory": spec.working_directory,
            },
            indent=2,
        )
        + "\n"
    )
    return 0


def status(request, config, *, stdout, client_factory, record) -> int:
    job = _load_handle(request.handle_path)
    _check_profile(request, _load_meta(request.handle_path))
    result = client_factory(request.profile, config).status(job)
    record["state"] = result.state.value
    stdout.write(json.dumps(asdict(result), indent=2) + "\n")
    return 0


def cancel(request, config, *, stdout, client_factory, record) -> int:
    job = _load_handle(request.handle_path)
    _check_profile(request, _load_meta(request.handle_path))
    client_factory(request.profile, config).cancel(job)
    stdout.write(
        json.dumps(
            {
                "job": asdict(job),
                "cancellation_acknowledged": True,
                "terminal_state": "not_observed",
            }
        )
        + "\n"
    )
    return 0


def fetch(request, config, *, stdout, client_factory, syncer, record) -> int:
    """Pull the job's working directory (recorded at submit) into ``--dest``."""
    job = _load_handle(request.handle_path)
    meta = _load_meta(request.handle_path)
    if meta is None:
        raise GateRefusal("fetch serves only jobs submitted through this gate")
    _check_profile(request, meta)
    working_directory = meta.get("working_directory")
    try:
        remote_path(working_directory)
    except ValueError as exc:
        raise GateRefusal(f"recorded working directory is unusable: {exc}")
    if any(ch.isspace() for ch in working_directory):
        raise GateRefusal("recorded working directory contains whitespace")
    client = client_factory(request.profile, config)
    if job.host != client.profile.host or job.scheduler != client.profile.scheduler:
        raise GateRefusal("--job-handle belongs to another host or scheduler")
    request.dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    record["dest"] = str(request.dest)
    result = syncer(
        job.host,
        str(request.dest) + "/",
        working_directory.rstrip("/") + "/",
        direction="pull",
        # Symlinks that point outside the transferred tree are skipped, so a
        # job cannot plant a link to the gate host's files in --dest.
        extra_opts=("--safe-links",),
    )
    if getattr(result, "returncode", 1):
        raise RuntimeError("Result transfer did not complete; nothing is verified")
    group = config.profile_policy(request.profile).post_fetch_chgrp
    if group:
        # The results are already local; a chgrp failure is still exit 1, so
        # the caller knows the remote files may count against the wrong quota.
        record["chgrp"] = {"group": group, "done": False}
        client.change_group(working_directory, group)
        record["chgrp"]["done"] = True
    stdout.write(
        json.dumps(
            {
                "job": asdict(job),
                "remote_dir": working_directory,
                "dest": str(request.dest),
                "chgrp": group,
            }
        )
        + "\n"
    )
    return 0


def push_code(request, config, *, stdout, client_factory, syncer, record) -> int:
    """rsync the profile's configured ``code_src`` to ``code_dst`` on its host.

    Both ends come from gate.yaml; the client names only the profile.
    """
    policy = config.profile_policy(request.profile)
    client = client_factory(request.profile, config)
    # rsync resolves a relative remote path against the login home directory.
    dst = policy.code_dst
    remote = (dst[2:] if dst.startswith("~/") else dst).rstrip("/") + "/"
    record["push_code"] = {
        "src": str(policy.code_src),
        "dst": dst,
        "delete": policy.code_delete,
        "excludes": list(policy.code_excludes),
    }
    result = syncer(
        client.profile.host,
        str(policy.code_src) + "/",
        remote,
        direction="push",
        exclude=policy.code_excludes,
        delete=policy.code_delete,
        # Skip symlinks that point outside code_src, so a link planted in the
        # laptop copy cannot carry a reference to the laptop's other files.
        extra_opts=("--safe-links",),
    )
    if getattr(result, "returncode", 1):
        raise RuntimeError(
            "Code transfer did not complete; the cluster copy may be partial"
        )
    stdout.write(
        json.dumps(
            {
                "profile": request.profile,
                "host": client.profile.host,
                "code_dst": dst,
                "delete": policy.code_delete,
            }
        )
        + "\n"
    )
    return 0


def tunnel(config, *, stderr, record, clock=time.monotonic, sleep=time.sleep) -> int:
    """Hold the session open for the sshd-permitted forward; bounded and noisy.

    The forward itself is sshd's (``port-forwarding`` + ``permitopen``); this
    only keeps the connection alive, up to ``max_tunnel_seconds``, writing a
    heartbeat to stderr. A failed heartbeat write means the client is gone.
    """
    stop: dict[str, str] = {}

    def on_signal(signum, _frame):
        stop["reason"] = f"signal {signal.Signals(signum).name}"

    watched = (signal.SIGHUP, signal.SIGTERM, signal.SIGINT)
    previous = {sig: signal.signal(sig, on_signal) for sig in watched}
    start = clock()
    next_beat = start
    port, limit = config.tunnel_port, config.max_tunnel_seconds

    def say(text: str) -> bool:
        try:
            stderr.write(f"scitex-hpc gate: {text}\n")
            stderr.flush()
            return True
        except (BrokenPipeError, OSError, ValueError):
            return False

    try:
        say(f"tunnel open: forward 127.0.0.1:{port}; closes after {limit}s")
        while True:
            now = clock()
            elapsed = now - start
            if "reason" in stop:
                reason = stop["reason"]
                break
            if elapsed >= limit:
                reason = "max duration reached"
                say(f"tunnel closing: {reason} ({limit}s)")
                break
            if now >= next_beat:
                if not say(f"heartbeat elapsed={int(elapsed)}s port={port}"):
                    reason = "client disconnected"
                    break
                next_beat = now + config.tunnel_heartbeat_seconds
            sleep(min(0.5, max(0.01, limit - elapsed)))
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    record["tunnel"] = {
        "port": port,
        "seconds": round(clock() - start, 1),
        "end": reason,
    }
    return 0


def help_text(config: GateConfig) -> str:
    usage = {
        "submit": "submit --profile P --spec S   (S under spec_dirs, or '-' = JSON on stdin)",
        "status": "status --profile P --job-handle H",
        "fetch": "fetch --profile P --job-handle H [--dest D]   (D under fetch_dirs)",
        "cancel": "cancel --profile P --job-handle H",
        "push-code": "push-code --profile P   (rsync the profile's code_src to code_dst)",
        "tunnel": f"tunnel   (hold the 127.0.0.1:{config.tunnel_port} forward open, <= {config.max_tunnel_seconds}s)",
        "help": "help",
    }
    lines = [
        "scitex-hpc gate: this key runs only these TSUBAME job actions:",
        *(f"  {usage[verb]}" for verb in VERBS),
        f"profiles: {', '.join(config.allowed_profiles)}",
        "H is a handle name printed by submit (e.g. <profile>-<job id>).",
        "Exit codes: 0 done, 1 action failed, 2 refused by the gate.",
    ]
    return "\n".join(lines) + "\n"
