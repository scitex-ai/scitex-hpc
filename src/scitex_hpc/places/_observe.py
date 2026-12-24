"""What each machine really carries now, asked from the machine itself.

Slurm's own load value is minutes old, and Slurm does not know about work that
was started without it. Nor does the load show a disk that cannot keep up: a
machine can have free CPUs while everything on it waits for the disk.
"""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from scitex_ssh import exec_remote

from ..site_policy._enforce import guarded_runner

# A GPU counts as free when less than this is in use on it.
GPU_FREE_BELOW_MIB = 500
# Above this share of the last minute, in percent, in which all work stood still for
# the disk (`full avg60` of /proc/pressure/io), a machine counts as busy.
DISK_BUSY_ABOVE = 25.0
# A machine that needs longer than this for the question is no place for work.
ANSWER_WITHIN_S = 5
# A broken GPU driver counts as no GPU; the machine can still take CPU work.
QUESTION = (
    "nproc; cut -d' ' -f1 /proc/loadavg; "
    "awk '/^MemAvailable:/ {print int($2/1024)}' /proc/meminfo; "
    # "-" where the kernel does not measure it
    "cat /proc/pressure/io 2>/dev/null | "
    "awk '/^full/ {sub(/.*avg60=/, \"\"); print $1; s=1} END {if (!s) print \"-\"}'; "
    "if command -v nvidia-smi >/dev/null; then "
    "nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | grep -E '^[0-9]+$'; fi; true"
)


@dataclass(frozen=True)
class Observation:
    """One machine at one moment; ``problem`` is set when it gave no usable answer."""

    host: str
    cpus: int = 0
    load: float = 0.0
    memory_mib: int = 0
    gpus: int = 0
    gpus_free: int = 0
    disk_stall: float | None = None
    problem: str | None = None

    @property
    def cpus_free(self) -> float:
        return max(0.0, self.cpus - self.load)

    @property
    def disk_busy(self) -> bool:
        return self.disk_stall is not None and self.disk_stall > DISK_BUSY_ABOVE


def _ask(host: str, command: str):
    return exec_remote(
        host,
        command,
        ssh_opts=("-o", "BatchMode=yes", "-o", f"ConnectTimeout={ANSWER_WITHIN_S - 1}"),
        timeout=ANSWER_WITHIN_S,
    )


def read_answer(host: str, text: str) -> Observation:
    lines = text.split()
    try:
        used = [int(value) for value in lines[4:]]
        return Observation(
            host=host,
            cpus=int(lines[0]),
            load=float(lines[1]),
            memory_mib=int(lines[2]),
            disk_stall=None if lines[3] == "-" else float(lines[3]),
            gpus=len(used),
            gpus_free=sum(value < GPU_FREE_BELOW_MIB for value in used),
        )
    except (IndexError, ValueError):
        return Observation(host=host, problem="gave an answer that cannot be read")


def observe(hosts: Sequence[str], *, runner=None) -> tuple[Observation, ...]:
    """Ask all hosts at the same time; a silent host is reported, never dropped."""
    ask = guarded_runner(runner if runner is not None else _ask)

    def one(host: str) -> Observation:
        try:
            result = ask(host, QUESTION)
        except Exception as exc:
            return Observation(host=host, problem=f"did not answer ({type(exc).__name__})")
        if result.returncode:
            return Observation(host=host, problem=f"did not answer (ssh {result.returncode})")
        return read_answer(host, result.stdout or "")

    with ThreadPoolExecutor(max_workers=len(hosts)) as threads:
        return tuple(threads.map(one, hosts))
