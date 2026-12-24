"""Handlers of the ``compute`` Web API (see :mod:`scitex_hpc._rest`).

Each handler validates what the leaf owns (the job request), hands the call
to the host's :class:`~scitex_hpc.compute_port.JobRunner`, maps the runner's
refusals to ``compute.*`` problems, and answers the documented Job schema
only: a runner's extra keys never reach the caller.
"""

from __future__ import annotations

from contextlib import contextmanager

try:
    from scitex_sdk.app.api_exec import ApiJob, ApiPage, ApiProblem
except ImportError as exc:
    raise ImportError(
        'The compute Web API needs: pip install "scitex-hpc[all]"'
    ) from exc

from scitex_hpc import compute_port as _port

MAX_CODE_BYTES = 65536
DEFAULT_LOG_BYTES = 65536
MAX_LOG_BYTES = 1048576
DEFAULTS = {"cpus": 1, "memory_gb": 1, "time_limit_minutes": 5}

#: A job's own status -> the contract's job state (API-J001).
STATE_OF = {
    "queued": "queued",
    "running": "running",
    "succeeded": "succeeded",
    "failed": "failed",
    "timeout": "failed",
    "cancelled": "canceled",
}
JOB_KEYS = (
    "id",
    "status",
    "project",
    "created_at",
    "started_at",
    "finished_at",
    "exit_code",
    "cpus",
    "memory_gb",
    "time_limit_minutes",
    "project_access",
    "network",
    "cpu_seconds",
    "wall_seconds",
)


def _unavailable(detail: str, *, retryable: bool) -> ApiProblem:
    return ApiProblem(503, "compute.unavailable", detail, retryable=retryable)


def _invalid_answer(what: str) -> ApiProblem:
    """The host's runner broke the port contract: the same call breaks again."""
    return _unavailable(f"The compute runner answered {what}", retryable=False)


def _invalid(detail: str) -> ApiProblem:
    return ApiProblem(400, "compute.invalid_job", detail)


def _not_found() -> ApiProblem:
    return ApiProblem(404, "compute.job_not_found", "No such job in this project")


@contextmanager
def _runner_calls():
    """The host runner's refusals as ``compute.*`` problems."""
    try:
        yield
    except _port.RunnerUnavailable as exc:
        raise _unavailable(
            str(exc) or "Compute is not available", retryable=exc.retryable
        ) from None
    except _port.QuotaExceeded as exc:
        raise ApiProblem(
            429,
            "compute.quota_exceeded",
            str(exc) or "The compute quota is used up",
            retryable=True,
        ) from None
    except _port.InsufficientCredit as exc:
        raise ApiProblem(
            402,
            "compute.insufficient_credit",
            str(exc) or "The credit balance does not cover the job",
        ) from None
    except _port.InvalidJob as exc:
        raise _invalid(str(exc) or "The job request is invalid") from None


def _job(raw) -> dict:
    """The documented Job of a runner's answer; a malformed answer is a 503.

    Fail closed: a job that does not report ``network: none`` is never shown
    as if it were isolated.
    """
    if not isinstance(raw, dict) or raw.get("status") not in STATE_OF:
        raise _invalid_answer("an invalid job")
    if raw.get("network") != "none" or not raw.get("id"):
        raise _invalid_answer("an invalid job")
    job = {key: raw.get(key) for key in JOB_KEYS}
    job["id"] = str(job["id"])
    return {"id": job["id"], "state": STATE_OF[job["status"]], **job}


def _code(call) -> str:
    code = call.params["code"]
    if not code.strip():
        raise _invalid("code is empty")
    if "\x00" in code:
        raise _invalid("code must not contain NUL characters")
    try:
        size = len(code.encode("utf-8"))
    except UnicodeEncodeError:
        raise _invalid("code must be valid UTF-8 text") from None
    if size > MAX_CODE_BYTES:
        raise _invalid(f"code is {size} bytes; the limit is {MAX_CODE_BYTES}")
    return code


def create_job(call) -> ApiJob:
    code = _code(call)
    limits = {name: call.params.get(name, value) for name, value in DEFAULTS.items()}
    for name, value in limits.items():
        if value < 1:
            raise _invalid(f"{name} must be at least 1")
    access = call.params.get("project_access", "ro")
    if access == "rw" and not call.project.can_write:
        raise ApiProblem(
            403,
            "compute.write_access_required",
            'project_access "rw" needs write access to the project',
        )
    with _runner_calls():
        raw = _port.runner().submit(
            caller=call.caller,
            project=call.project,
            request=call.request,
            code=code,
            project_access=access,
            **limits,
        )
    return ApiJob(job=_job(raw))


def get_job(call) -> dict:
    with _runner_calls():
        raw = _port.runner().get(
            caller=call.caller, project=call.project, job_id=call.id
        )
    if raw is None:
        raise _not_found()
    return _job(raw)


def list_jobs(call) -> ApiPage:
    with _runner_calls():
        items, has_more = _port.runner().list(
            caller=call.caller,
            project=call.project,
            offset=call.offset,
            limit=call.limit,
        )
    return ApiPage(items=[_job(raw) for raw in items], has_more=bool(has_more))


def cancel_job(call) -> dict:
    with _runner_calls():
        raw = _port.runner().cancel(
            caller=call.caller, project=call.project, job_id=call.id
        )
    if raw is None:
        raise _not_found()
    return _job(raw)


def read_job_logs(call) -> dict:
    max_bytes = call.params.get("max_bytes", DEFAULT_LOG_BYTES)
    if not 1 <= max_bytes <= MAX_LOG_BYTES:
        raise ApiProblem(
            400,
            "api.invalid_parameter",
            f"max_bytes must be between 1 and {MAX_LOG_BYTES}",
            errors=[{"field": "max_bytes", "code": "range", "message": "out of range"}],
        )
    with _runner_calls():
        raw = _port.runner().logs(
            caller=call.caller,
            project=call.project,
            job_id=call.id,
            max_bytes=max_bytes,
        )
    if raw is None:
        raise _not_found()
    if not isinstance(raw, dict) or not isinstance(raw.get("text"), str):
        raise _invalid_answer("invalid logs")
    text, truncated = raw["text"], bool(raw.get("truncated"))
    encoded = text.encode("utf-8", errors="replace")
    if len(encoded) > max_bytes:
        # Never more than asked for, whatever the runner sent.
        text = encoded[-max_bytes:].decode("utf-8", errors="ignore")
        truncated = True
    return {
        "text": text,
        "truncated": truncated,
        "size": int(raw.get("size") or 0),
    }


# EOF
