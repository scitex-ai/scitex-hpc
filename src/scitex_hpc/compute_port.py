"""The host port of the ``compute`` Web API: what a host implements to run jobs.

scitex-hpc owns the compute API's shape (:mod:`scitex_hpc._rest`); the HOST
owns execution. A host implements :class:`JobRunner` (isolation, quotas,
credit, scheduling, log storage) and names it in the Django setting
``SCITEX_COMPUTE_RUNNER``. The plugin never runs code itself and never
reaches a machine: with no runner configured every operation answers 503
``compute.unavailable`` (fail closed; there is no fallback runner and no
local execution path).

This module is public and stdlib-only: a host imports it without scitex-sdk
(Django is imported lazily, inside :func:`runner`).

Every method is called for one authorized caller and project. A runner
returns only that caller's jobs in that project: a job of anyone else is
``None`` (the API answers 404, the same as an absent job). Job dicts follow
the schema documented in :mod:`scitex_hpc._rest`.
"""

from __future__ import annotations

from typing import Any, Optional, Protocol, runtime_checkable

#: The port contract version; a host checks it before docking its runner.
PORT_VERSION = "1.0"
#: The Django setting naming the host's runner (dotted path, class or object).
RUNNER_SETTING = "SCITEX_COMPUTE_RUNNER"


class RunnerUnavailable(Exception):
    """No runner is configured, or the host cannot isolate a job now (503).

    ``retryable`` is what the caller is told: True (the default) when a later
    call can work without anybody changing the host (a node or a service that
    comes back), False when it cannot (compute is off, or misconfigured).
    """

    def __init__(self, *args, retryable: bool = True):
        super().__init__(*args)
        self.retryable = bool(retryable)


def _not_on_this_host() -> RunnerUnavailable:
    """No runner here: only the host's operator can change that."""
    return RunnerUnavailable("Compute is not available on this host", retryable=False)


class QuotaExceeded(Exception):
    """The caller's concurrent-job or resource quota is used up (429)."""


class InsufficientCredit(Exception):
    """The caller's prepaid credit does not cover the job (402)."""


class InvalidJob(Exception):
    """The host refuses the job request, e.g. above its caps (400)."""


@runtime_checkable
class JobRunner(Protocol):
    """The host side of the compute API.

    ``caller`` is the :class:`scitex_sdk.app.api_exec.ApiCaller`, ``project``
    the host's :class:`scitex_sdk.host.ProjectAccess` and ``request`` the
    native request. Methods may raise the exceptions of this module.
    """

    def submit(
        self,
        *,
        caller: Any,
        project: Any,
        request: Any,
        code: str,
        cpus: int,
        memory_gb: int,
        time_limit_minutes: int,
        project_access: str,
    ) -> dict: ...

    def get(self, *, caller: Any, project: Any, job_id: str) -> Optional[dict]: ...

    def list(
        self, *, caller: Any, project: Any, offset: int, limit: int
    ) -> tuple[list[dict], bool]: ...

    def cancel(self, *, caller: Any, project: Any, job_id: str) -> Optional[dict]: ...

    def logs(
        self, *, caller: Any, project: Any, job_id: str, max_bytes: int
    ) -> Optional[dict]: ...


def runner() -> JobRunner:
    """The host's runner from ``settings.SCITEX_COMPUTE_RUNNER``.

    A dotted path is imported; a class is instantiated. Unset, unimportable,
    or Django settings not configured raise :class:`RunnerUnavailable`.
    """
    try:
        from django.conf import settings
        from django.utils.module_loading import import_string
    except ImportError as exc:
        raise _not_on_this_host() from exc
    if not settings.configured:
        raise _not_on_this_host()
    value = getattr(settings, RUNNER_SETTING, None)
    if not value:
        raise _not_on_this_host()
    if isinstance(value, str):
        try:
            value = import_string(value)
        except ImportError as exc:
            raise _not_on_this_host() from exc
    return value() if isinstance(value, type) else value


__all__ = [
    "PORT_VERSION",
    "RUNNER_SETTING",
    "InsufficientCredit",
    "InvalidJob",
    "JobRunner",
    "QuotaExceeded",
    "RunnerUnavailable",
    "runner",
]

# EOF
