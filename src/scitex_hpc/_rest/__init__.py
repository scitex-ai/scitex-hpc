"""Compute jobs on a SciTeX host: the Web API and MCP tools, declared once.

Published under the ``scitex.apis`` entry point as ``compute``; any SciTeX
host serves it at ``/api/v1/compute/`` through ``scitex_sdk.app.api_serve``
and lists the same operations as MCP tools ``compute_jobs_<verb>``. The
plugin declares the API and validates requests; the HOST runs the jobs
through the port in :mod:`scitex_hpc.compute_port` (setting
``SCITEX_COMPUTE_RUNNER``). The plugin never executes code and never reaches
a machine; with no runner configured every operation answers 503
``compute.unavailable``.

===================  ==================================================  ===================  ========
operation            REST                                                scope                cost
===================  ==================================================  ===================  ========
compute_jobs_list    GET  /api/v1/compute/jobs?project=                  compute:jobs:read    light
compute_jobs_get     GET  /api/v1/compute/jobs/{job_id}?project=         compute:jobs:read    light
compute_jobs_create  POST /api/v1/compute/jobs                           compute:jobs:write   standard
compute_jobs_cancel  POST /api/v1/compute/jobs/{job_id}/cancel           compute:jobs:write   light
compute_jobs_tail    POST /api/v1/compute/jobs/{job_id}/tail             compute:jobs:read    light
===================  ==================================================  ===================  ========

``create`` runs Python source (``code``, at most 65536 UTF-8 bytes, no NUL)
in an isolated sandbox with no network, and answers 202 ``{"job": Job}``.
With ``project_access="ro"`` (the default) the project is mounted read-only;
``"rw"`` lets the job write outputs into the project, read back through the
host's file API. ``list`` answers the caller's jobs in the project, newest
first. ``tail`` answers the end of the combined stdout/stderr log.

Job (one schema for every operation)::

    {
      "id": str,
      "state": "queued|running|succeeded|failed|canceled",   # API-J001
      "status": "queued|running|succeeded|failed|cancelled|timeout",
      "project": str,                     # owner/slug
      "created_at": str,                  # ISO 8601
      "started_at": str | null,
      "finished_at": str | null,
      "exit_code": int | null,
      "cpus": int,
      "memory_gb": int,
      "time_limit_minutes": int,
      "project_access": "ro|rw",
      "network": "none",
      "cpu_seconds": float | null,
      "wall_seconds": float | null,
    }

``status`` is the job's own outcome; ``state`` is the contract's
provider-neutral job state (a ``timeout`` is ``failed``, ``cancelled`` is
``canceled``). A job of another caller is indistinguishable from an absent
one (404 ``compute.job_not_found``).
"""

from __future__ import annotations

try:
    from scitex_sdk.app.api_ops import ApiOperation, build_plugin
    from scitex_sdk.app.api_plugin import ApiError, ApiField, ApiSchema
except ImportError as exc:
    raise ImportError(
        'The compute Web API needs: pip install "scitex-hpc[all]"'
    ) from exc

UNAVAILABLE = ApiError(
    "compute.unavailable",
    503,
    "Compute is not available on this host; retryable says whether a later "
    "call can work (false: it is off or misconfigured here)",
    retryable=True,
)
INVALID = ApiError("compute.invalid_job", 400, "The job request is invalid")
NO_JOB = ApiError("compute.job_not_found", 404, "No such job in this project")
QUOTA = ApiError(
    "compute.quota_exceeded", 429, "The compute quota is used up", retryable=True
)
CREDIT = ApiError(
    "compute.insufficient_credit", 402, "The credit balance does not cover the job"
)
READ_ONLY = ApiError(
    "compute.write_access_required",
    403,
    'project_access "rw" needs write access to the project',
)

JOB = ApiSchema(
    "Job",
    (
        ApiField("id", "string", True, "Job id"),
        ApiField(
            "state",
            "string",
            True,
            "Contract job state",
            enum=("queued", "running", "succeeded", "failed", "canceled"),
        ),
        ApiField(
            "status",
            "string",
            True,
            "The job's own outcome",
            enum=("queued", "running", "succeeded", "failed", "cancelled", "timeout"),
        ),
        ApiField("project", "string", True, "Project id as owner/slug"),
        ApiField("created_at", "string", True, "When the job was accepted"),
        ApiField("started_at", "string", False, "When it started, or null"),
        ApiField("finished_at", "string", False, "When it ended, or null"),
        ApiField("exit_code", "integer", False, "Process exit code, or null"),
        ApiField("cpus", "integer", True, "CPU cores"),
        ApiField("memory_gb", "integer", True, "Memory limit in GB"),
        ApiField("time_limit_minutes", "integer", True, "Wall-time limit"),
        ApiField(
            "project_access",
            "string",
            True,
            "Project mount mode",
            enum=("ro", "rw"),
        ),
        ApiField("network", "string", True, "Network access", enum=("none",)),
        ApiField("cpu_seconds", "number", False, "CPU time used, or null"),
        ApiField("wall_seconds", "number", False, "Wall time used, or null"),
    ),
)

OPERATIONS = (
    ApiOperation(
        "compute",
        "jobs",
        "list",
        "scitex_hpc._rest._handlers:list_jobs",
        summary="The caller's compute jobs in the project, newest first",
        project_scoped=True,
        paginated=True,
        default_limit=20,
        max_limit=100,
        errors=(UNAVAILABLE,),
    ),
    ApiOperation(
        "compute",
        "jobs",
        "get",
        "scitex_hpc._rest._handlers:get_job",
        summary="One compute job with its status, limits and usage",
        project_scoped=True,
        errors=(NO_JOB, UNAVAILABLE),
    ),
    ApiOperation(
        "compute",
        "jobs",
        "create",
        "scitex_hpc._rest._handlers:create_job",
        summary=(
            "Run Python code in an isolated sandbox with no network; the "
            "project is mounted read-only unless project_access is rw"
        ),
        params=(
            ApiField(
                "code",
                "string",
                True,
                "Python source to run (at most 65536 UTF-8 bytes, no NUL)",
            ),
            ApiField("cpus", "integer", False, "CPU cores (default 1)"),
            ApiField("memory_gb", "integer", False, "Memory limit in GB (default 1)"),
            ApiField(
                "time_limit_minutes",
                "integer",
                False,
                "Wall-time limit in minutes (default 5)",
            ),
            ApiField(
                "project_access",
                "string",
                False,
                "ro (default): read the project; rw: also write outputs into it",
                enum=("ro", "rw"),
            ),
        ),
        response=JOB,
        project_scoped=True,
        compute_cost="standard",
        errors=(INVALID, READ_ONLY, QUOTA, CREDIT, UNAVAILABLE),
    ),
    ApiOperation(
        "compute",
        "jobs",
        "cancel",
        "scitex_hpc._rest._handlers:cancel_job",
        summary="Cancel a queued or running job; a finished job is unchanged",
        item=True,
        project_scoped=True,
        errors=(NO_JOB, UNAVAILABLE),
    ),
    ApiOperation(
        "compute",
        "jobs",
        "tail",
        "scitex_hpc._rest._handlers:read_job_logs",
        summary="The tail of the job's combined stdout and stderr",
        params=(
            ApiField(
                "max_bytes",
                "integer",
                False,
                "At most this many bytes of the tail (default 65536, max 1048576)",
            ),
        ),
        item=True,
        read_only=True,
        project_scoped=True,
        errors=(NO_JOB, UNAVAILABLE),
    ),
)

PLUGIN = build_plugin("compute", "SciTeX Compute API", "1", OPERATIONS)

__all__ = ["JOB", "OPERATIONS", "PLUGIN"]

# EOF
