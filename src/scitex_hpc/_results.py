"""Poll job status + fetch result files."""

from __future__ import annotations

from ._config import JobConfig
from .site_policy._enforce import copy_from, exec_remote  # policy-checked scitex_ssh


def poll_job(config: JobConfig, job_id: str) -> dict:
    """Return ``sacct`` status for ``job_id``.

    Result keys: ``state`` (e.g. ``RUNNING`` / ``COMPLETED`` / ``FAILED``),
    ``exit_code`` (None when not yet finished), ``elapsed`` (HH:MM:SS).
    Empty dict if sacct doesn't know the job (queued for too long, or
    invalid ID).

    ``sacct`` can answer with several rows (array tasks, a resized job). If
    they disagree, ``state`` is ``UNKNOWN`` and ``exit_code`` None; use
    :func:`scitex_hpc.job_stats` for one record per array task.
    """
    host = config.resolve("host")
    cmd = f"sacct -j {job_id} -X --format=State,ExitCode,Elapsed --parsable2 -n"
    result = exec_remote(host, f"bash -lc '{cmd}'")
    return _parse_poll(result.stdout or "")


def _parse_poll(stdout: str) -> dict:
    """One status from ``State|ExitCode|Elapsed`` rows; the first row never decides alone."""
    rows = [
        [field.strip() for field in line.split("|")]
        for line in stdout.splitlines()
        if line.strip()
    ]
    if not rows:
        return {}
    if any(len(row) < 3 for row in rows) or len({tuple(row[:2]) for row in rows}) > 1:
        return {"state": "UNKNOWN", "exit_code": None, "elapsed": ""}
    state, exit_code, elapsed = rows[0][:3]
    return {"state": state, "exit_code": exit_code or None, "elapsed": elapsed}


def fetch_result(
    config: JobConfig,
    job_id: str,
    *,
    local_dir: str = ".pytest-hpc-output",
) -> bool:
    """scp the sbatch job's stdout file back to ``local_dir``.

    The remote file is at
    ``{remote_base}/{project}/.pytest-hpc-output/<job_name>-<job_id>.out``.

    Returns True if scp exited 0.
    """
    host = config.resolve("host")
    remote_base = config.resolve("remote_base")
    name = config.job_name or f"scitex-{config.project}"
    remote_src = (
        f"{remote_base}/{config.project}/.pytest-hpc-output/{name}-{job_id}.out"
    )

    import os

    os.makedirs(local_dir, exist_ok=True)
    return copy_from(host, remote_src, local_dir, purpose="fetch_result").success
