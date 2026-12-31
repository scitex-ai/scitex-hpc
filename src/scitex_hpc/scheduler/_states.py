"""Conservative scheduler state interpretation; absent evidence stays unknown."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

from ._models import JobState, JobStatus

_SLURM = {
    "PENDING": JobState.QUEUED,
    "CONFIGURING": JobState.QUEUED,
    "RUNNING": JobState.RUNNING,
    "COMPLETING": JobState.RUNNING,
    "COMPLETED": JobState.SUCCEEDED,
    "FAILED": JobState.FAILED,
    "TIMEOUT": JobState.FAILED,
    "OUT_OF_MEMORY": JobState.FAILED,
    "NODE_FAIL": JobState.FAILED,
    "BOOT_FAIL": JobState.FAILED,
    "CANCELLED": JobState.CANCELLED,
}


# Accounting prints site-local time without its zone, and clocks differ. A day covers both;
# job numbers do not come round again that fast.
_CLOCK_MARGIN = timedelta(days=1)
_TIME_FORMATS = (
    "%Y-%m-%dT%H:%M:%S",
    "%m/%d/%Y %H:%M:%S.%f",
    "%m/%d/%Y %H:%M:%S",
    "%a %b %d %H:%M:%S %Y",
)


def _site_time(text: str) -> datetime | None:
    for form in _TIME_FORMATS:
        try:
            return datetime.strptime(text.strip(), form)
        except ValueError:
            continue
    return None


def _of_this_submission(records: list, submitted_at: str | None) -> list:
    """Keep the records of one submission; ``records`` are ``(time text, record)``.

    Schedulers reuse job numbers. With ``submitted_at`` known, only records within
    the clock margin could belong to that submission. Keep the first such time. Without it
    the newest submission counts. Several records with the same submit time stay
    together, and so stay ambiguous. A record without a readable submit time is
    kept, as nothing shows that it is another job's.
    """
    dated = [(_site_time(text), record) for text, record in records]
    if submitted_at is not None:
        submitted = datetime.fromisoformat(submitted_at).astimezone(timezone.utc)
        local_comparison = submitted.replace(tzinfo=None)
        oldest = local_comparison - _CLOCK_MARGIN
        newest = local_comparison + _CLOCK_MARGIN
        dated = [
            (at, record) for at, record in dated if at is None or oldest <= at <= newest
        ]
    if dated and all(at is not None for at, _ in dated):
        own = (max if submitted_at is None else min)(at for at, _ in dated)
        dated = [(at, record) for at, record in dated if at == own]
    return [record for _, record in dated]


def slurm_queue(text: str, job_id: str) -> JobStatus | None:
    for line in text.splitlines():
        fields = line.split("|", 2)
        if len(fields) == 3 and fields[0].strip() == job_id:
            native = fields[1].strip()
            # Queue presence alone cannot certify terminal success.
            state = _SLURM.get(native, JobState.UNKNOWN)
            if state == JobState.SUCCEEDED:
                state = JobState.UNKNOWN
            return JobStatus(state, native, reason=fields[2].strip())
    return None


def slurm_accounting(
    text: str, job_id: str, submitted_at: str | None = None
) -> JobStatus:
    matching = []
    for line in text.splitlines():
        fields = line.strip().split("|")
        if fields[0] == job_id:
            matching.append((fields[3] if len(fields) > 3 else "", fields))
    matching = _of_this_submission(matching, submitted_at)
    if not matching:
        return JobStatus(
            JobState.UNKNOWN,
            reason="No matching accounting record; completion is not established",
        )
    if len(matching) != 1:
        return JobStatus(
            JobState.UNKNOWN, reason="Multiple matching accounting records are ambiguous"
        )
    fields = matching[0]
    if len(fields) < 3:
        return JobStatus(JobState.UNKNOWN, reason="Accounting record is incomplete")
    native = fields[1].strip()
    if not native:
        return JobStatus(JobState.UNKNOWN, reason="Accounting state evidence is missing")
    state = _SLURM.get(native.split()[0].rstrip("+"), JobState.UNKNOWN)
    try:
        exit_code, signal = (int(n) for n in fields[2].split(":"))
        if exit_code < 0 or signal < 0:
            raise ValueError
    except (ValueError, TypeError):
        return JobStatus(
            JobState.UNKNOWN,
            native,
            reason="Accounting exit evidence is missing or invalid",
        )
    if state == JobState.SUCCEEDED and (exit_code or signal):
        state = JobState.FAILED
    return JobStatus(state, native, exit_code, f"signal={signal}")


def grid_engine_queue(text: str, job_id: str) -> JobStatus | None:
    if len(text.encode("utf-8")) > 2 * 1024 * 1024:
        raise ValueError("Scheduler XML exceeds the bounded status response size")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError("Invalid Grid Engine queue XML") from exc
    for job in root.iter("job_list"):
        if (job.findtext("JB_job_number") or "").strip() != job_id:
            continue
        native = (job.findtext("state") or "").strip()
        if native in ("r", "t", "Rr", "Rt"):
            state = JobState.RUNNING
        elif native in ("qw", "hqw", "hRqw"):
            state = JobState.QUEUED
        else:
            state = JobState.UNKNOWN
        return JobStatus(state, native)
    return None


def grid_engine_queue_text(text: str, job_id: str) -> JobStatus | None:
    """Plain ``qstat`` table, for sites whose qstat refuses ``-xml`` (TSUBAME 4.0).

    Rows are ``job-ID prior name user state submit/start-date time queue ...``;
    header and separator lines never start with a job number.
    """
    if len(text.encode("utf-8")) > 2 * 1024 * 1024:
        raise ValueError("Scheduler output exceeds the bounded status response size")
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 5 or fields[0] != job_id:
            continue
        native = fields[4]
        if native in ("r", "t", "Rr", "Rt"):
            state = JobState.RUNNING
        elif native in ("qw", "hqw", "hRqw"):
            state = JobState.QUEUED
        else:
            state = JobState.UNKNOWN
        return JobStatus(state, native)
    return None


def grid_engine_accounting(
    text: str, job_id: str, submitted_at: str | None = None
) -> JobStatus:
    records = re.split(r"(?m)^=+\s*$", text)
    matching = []
    for record in records:
        fields = {}
        for line in record.splitlines():
            pair = line.split(None, 1)
            if len(pair) == 2:
                fields[pair[0]] = pair[1].strip()
        if fields.get("jobnumber") == job_id:
            matching.append((fields.get("qsub_time", ""), fields))
    matching = _of_this_submission(matching, submitted_at)
    if not matching:
        return JobStatus(
            JobState.UNKNOWN,
            reason="No matching accounting record; completion is not established",
        )
    # A first record cannot identify the outcome of multiple attempts or tasks.
    if len(matching) != 1:
        return JobStatus(
            JobState.UNKNOWN, reason="Multiple matching accounting records are ambiguous"
        )
    fields = matching[0]
    # Neither array nor parallel-task evidence certifies one portable batch job.
    if fields.get("taskid", "undefined") not in ("undefined", "0", "NONE"):
        return JobStatus(JobState.UNKNOWN, reason="Array accounting is unsupported")
    if fields.get("pe_taskid", "NONE") != "NONE":
        return JobStatus(
            JobState.UNKNOWN, reason="Parallel task accounting is unsupported"
        )
    try:
        failed = int(fields["failed"].split()[0])
        exit_code = int(fields["exit_status"])
        if min(failed, exit_code) < 0:
            raise ValueError
    except (KeyError, ValueError, IndexError):
        return JobStatus(
            JobState.UNKNOWN,
            reason="Accounting exit evidence is missing or invalid",
        )
    # qdel leaves a "deleted_by user@host" field (Altair/Univa Grid Engine; "NONE" otherwise). A
    # deleted job usually also shows failed=100 and exit 137 (SIGKILL), which alone reads as a crash.
    deleted_by = fields.get("deleted_by", "NONE")
    if deleted_by not in ("NONE", "", "-"):
        return JobStatus(
            JobState.CANCELLED,
            f"failed={failed}",
            exit_code,
            reason=f"deleted_by={deleted_by}",
        )
    state = JobState.FAILED if failed or exit_code else JobState.SUCCEEDED
    return JobStatus(state, f"failed={failed}", exit_code)
