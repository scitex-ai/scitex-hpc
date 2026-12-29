"""Batch compute facade over existing SSH transport and two scheduler CLIs."""

from __future__ import annotations

import re
import shlex
import uuid
from datetime import datetime, timezone

from scitex_ssh import exec_remote, sync_dir

from ..site_policy._enforce import guarded_runner, guarded_syncer
from ..site_policy._evaluate import PolicyViolation
from ._models import (
    BatchRequest,
    HostProfile,
    JobHandle,
    JobLogs,
    JobState,
    JobStatus,
    remote_path,
)
from ._plan import SubmissionPlan, login_command, path_argument, plan_job
from ._states import (
    grid_engine_accounting,
    grid_engine_queue,
    grid_engine_queue_text,
    slurm_accounting,
    slurm_queue,
)


class SubmissionError(RuntimeError):
    """A submission was refused or its outcome is unknown; never auto-retry."""

    def __init__(self, message: str, *, outcome: str, name: str):
        super().__init__(f"{message} (outcome={outcome}, job_name={name})")
        self.outcome, self.name = outcome, name


class ComputeClient:
    """Single-node batch lifecycle with explicit host/scheduler selection.

    Does not modify legacy Slurm reservations, stage files, read credentials,
    auto-resubmit, or claim site admission. The runner injection uses the
    existing scitex-ssh exec_remote signature and is useful for offline tests.

    Every call goes through the site policy (``scitex_hpc.site_policy``): a
    host that belongs to a registered site is checked against its limits and
    recorded in the shared ledger first, and a refusal raises
    ``PolicyViolation`` -- the command was NOT sent.
    """

    def __init__(self, profile: HostProfile, *, runner=None, syncer=None):
        self.profile = profile
        raw = runner if runner is not None else exec_remote
        self._runner = guarded_runner(raw)
        # The accounting query after an empty queue answer is the same status
        # check, not a second poll.
        self._followup = guarded_runner(raw, count_polls=False)
        self._syncer = guarded_syncer(syncer if syncer is not None else sync_dir)

    def capabilities(self) -> dict:
        return {
            "scheduler": self.profile.scheduler,
            "dialect": self.profile.dialect,
            "batch": True,
            "status": True,
            "cancel": True,
            "plan": True,
            "interactive": False,
            "arrays": False,
            "mpi": False,
            "allocation_reuse": False,
            "renewal": False,
            "log_retrieval": True,
            "result_retrieval": True,
            "site_admission": "not_probed",
        }

    def plan(self, spec: BatchRequest, *, name: str | None = None) -> SubmissionPlan:
        return plan_job(
            self.profile, spec, name=name or "scitex-" + uuid.uuid4().hex[:20]
        )

    def submit(self, spec: BatchRequest, *, name: str | None = None) -> JobHandle:
        plan = self.plan(spec, name=name)
        submitted_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        try:
            result = self._runner(plan.host, plan.command)
        except PolicyViolation:
            raise  # refused before anything was sent: not an unknown outcome
        except Exception as exc:
            raise SubmissionError(
                "Submission transport failed; reconcile the job name before retrying",
                outcome="unknown",
                name=plan.name,
            ) from exc
        if result.returncode:
            outcome = (
                "unknown"
                if result.returncode < 0 or result.returncode >= 128
                else "rejected"
            )
            raise SubmissionError(
                "Submission did not return success; inspect the scheduler before retrying",
                outcome=outcome,
                name=plan.name,
            )
        lines = (result.stdout or "").strip().splitlines()
        response = lines[-1].strip() if lines else ""
        pattern = (
            r"([1-9][0-9]*)(?:;([A-Za-z0-9][A-Za-z0-9_.-]{0,127}))?"
            if plan.scheduler == "slurm"
            else r"([1-9][0-9]*)"
        )
        match = re.fullmatch(pattern, response)
        if not match:
            raise SubmissionError(
                "Submission may have succeeded but returned no supported job ID; do not blindly retry",
                outcome="unknown",
                name=plan.name,
            )
        cluster = match.group(2) if plan.scheduler == "slurm" else None
        return JobHandle(
            plan.host,
            plan.scheduler,
            match.group(1),
            cluster,
            stdout_path=plan.stdout_path,
            stderr_path=plan.stderr_path,
            submitted_at=submitted_at,
        )

    def _check_handle(self, job: JobHandle) -> None:
        if job.host != self.profile.host or job.scheduler != self.profile.scheduler:
            raise ValueError("Job handle belongs to another host or scheduler")

    def status(self, job: JobHandle) -> JobStatus:
        self._check_handle(job)
        if job.scheduler == "slurm":
            queue = [
                "squeue",
                "--noheader",
                "--jobs",
                job.native_id,
                "--format=%i|%T|%R",
            ]
            accounting = [
                "sacct",
                "--noheader",
                "--parsable2",
                "--jobs",
                job.native_id,
                "--format=JobIDRaw,State,ExitCode,Submit",
            ]
            read_queue, read_accounting = slurm_queue, slurm_accounting
            if job.cluster:
                queue.append(f"--clusters={job.cluster}")
                accounting.append(f"--clusters={job.cluster}")
        else:
            accounting = ["qacct", "-j", job.native_id]
            if self.profile.dialect == "tsubame":
                # TSUBAME 4.0's qstat answers "xml format does not support" (2026-12-06).
                queue = ["qstat"]
                read_queue = grid_engine_queue_text
            else:
                queue = ["qstat", "-xml"]
                read_queue = grid_engine_queue
            read_accounting = grid_engine_accounting
        try:
            result = self._runner(job.host, login_command(shlex.join(queue)))
            if result.returncode:
                return JobStatus(JobState.UNKNOWN, reason="Queue query failed")
            observed = read_queue(result.stdout or "", job.native_id)
            if observed is not None:
                return observed
            result = self._followup(job.host, login_command(shlex.join(accounting)))
            if result.returncode:
                return JobStatus(
                    JobState.UNKNOWN,
                    reason="Accounting query failed or is not yet available",
                )
            return read_accounting(
                result.stdout or "", job.native_id, job.submitted_at
            )
        except PolicyViolation:
            raise  # the poll was refused, not failed: the caller must slow down
        except Exception:
            return JobStatus(
                JobState.UNKNOWN, reason="Status transport or parsing failed"
            )

    def cancel(self, job: JobHandle) -> None:
        """Request cancellation; return does not certify terminal job state."""
        self._check_handle(job)
        executable = "scancel" if job.scheduler == "slurm" else "qdel"
        args = [executable, job.native_id]
        if job.cluster:
            args.append(f"--clusters={job.cluster}")
        result = self._runner(job.host, login_command(shlex.join(args)))
        if result.returncode:
            raise RuntimeError(
                "Cancellation was not acknowledged; query job status before retrying"
            )

    def logs(self, job: JobHandle, *, max_bytes: int = 65536) -> JobLogs:
        """Read the tail of the job's stdout/stderr; a not-yet-written file is None."""
        return _logs(self, job, max_bytes)

    def fetch(self, job: JobHandle, remote_dir: str, local_dir: str):
        """Pull a remote result directory to ``local_dir`` (rsync, no delete).

        Transfer only: the caller verifies content (e.g. a manifest of SHA-256).
        """
        return _fetch(self, job, remote_dir, local_dir)


def job_log_path(job: JobHandle, template: str | None) -> str | None:
    """Resolve a plan log-path template to this job's concrete remote path."""
    if template is None:
        return None
    placeholder = "%j" if job.scheduler == "slurm" else "$JOB_ID"
    path = template.replace(placeholder, job.native_id)
    if "$" in path or "%" in path:
        raise ValueError("Log path keeps an unresolved scheduler placeholder")
    return path


def _logs(client, job: JobHandle, max_bytes: int) -> JobLogs:
    client._check_handle(job)
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 1:
        raise ValueError("max_bytes must be a positive integer")
    paths = [job_log_path(job, job.stdout_path), job_log_path(job, job.stderr_path)]
    if paths == [None, None]:
        raise ValueError(
            "Job handle carries no log paths; it was saved before scitex-hpc 0.12.0"
        )
    texts, sizes = [], []
    for path in paths:
        if path is None:
            texts.append(None)
            sizes.append(None)
            continue
        quoted = path_argument(path)
        # Size first, then the tail; a missing file (job still queued) is None.
        command = (
            f"test -f {quoted} || exit 3; stat -c %s -- {quoted}; "
            f"tail -c {max_bytes} -- {quoted}"
        )
        result = client._runner(job.host, login_command(command))
        if result.returncode == 3:
            texts.append(None)
            sizes.append(None)
            continue
        if result.returncode:
            raise RuntimeError("Log read failed; the job may still be writing")
        size_line, _, body = (result.stdout or "").partition("\n")
        sizes.append(int(size_line.strip()))
        texts.append(body)
    return JobLogs(
        stdout=texts[0],
        stderr=texts[1],
        stdout_bytes=sizes[0],
        stderr_bytes=sizes[1],
        max_bytes=max_bytes,
        stdout_path=paths[0],
        stderr_path=paths[1],
    )


def _fetch(client, job: JobHandle, remote_dir: str, local_dir: str):
    client._check_handle(job)
    remote_path(remote_dir, "remote_dir")
    if any(c.isspace() for c in remote_dir):
        raise ValueError("remote_dir must not contain whitespace (rsync remote spec)")
    # Trailing slash: copy the directory's contents into local_dir.
    source = remote_dir.rstrip("/") + "/"
    result = client._syncer(job.host, local_dir, source, direction="pull")
    if getattr(result, "returncode", 1):
        raise RuntimeError("Result transfer did not complete; nothing is verified")
    return result
