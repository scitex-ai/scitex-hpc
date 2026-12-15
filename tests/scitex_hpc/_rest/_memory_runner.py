"""A hand-written in-memory host implementation of the compute ``JobRunner`` port.

It plays the hub's role in the tests: it keeps jobs per caller and project,
never runs anything, and raises the port's exceptions when a test asks it
to. ``JOBS`` and ``RAISE`` are module state that the tests' fixture resets.
"""

from __future__ import annotations

import itertools

#: (caller identity, project id) -> list of job dicts, oldest first.
JOBS: dict = {}
#: An exception instance every call raises, or None.
RAISE: list = [None]
#: Extra keys put on each job, to prove the leaf never forwards them.
LEAK = {"host_path": "/srv/secret/job"}
_IDS = itertools.count(1)


def reset() -> None:
    JOBS.clear()
    RAISE[0] = None


class MemoryRunner:
    def _check(self):
        if RAISE[0] is not None:
            raise RAISE[0]

    def _jobs(self, caller, project):
        return JOBS.setdefault((caller.identity, project.id), [])

    def submit(
        self,
        *,
        caller,
        project,
        request,
        code,
        cpus,
        memory_gb,
        time_limit_minutes,
        project_access,
    ):
        self._check()
        job = {
            "id": f"job-{next(_IDS)}",
            "status": "queued",
            "project": project.id,
            "created_at": "2026-12-15T00:00:00Z",
            "started_at": None,
            "finished_at": None,
            "exit_code": None,
            "cpus": cpus,
            "memory_gb": memory_gb,
            "time_limit_minutes": time_limit_minutes,
            "project_access": project_access,
            "network": "none",
            "cpu_seconds": None,
            "wall_seconds": None,
            "code": code,
            **LEAK,
        }
        self._jobs(caller, project).append(job)
        return job

    def get(self, *, caller, project, job_id):
        self._check()
        return next((j for j in self._jobs(caller, project) if j["id"] == job_id), None)

    def list(self, *, caller, project, offset, limit):
        self._check()
        newest = list(reversed(self._jobs(caller, project)))
        return newest[offset : offset + limit], len(newest) > offset + limit

    def cancel(self, *, caller, project, job_id):
        job = self.get(caller=caller, project=project, job_id=job_id)
        if job is not None and job["status"] in ("queued", "running"):
            job["status"] = "cancelled"
        return job

    def logs(self, *, caller, project, job_id, max_bytes):
        job = self.get(caller=caller, project=project, job_id=job_id)
        if job is None:
            return None
        text = f"ran {len(job['code'])} chars\n" * 100
        return {"text": text, "truncated": False, "size": len(text)}


# EOF
