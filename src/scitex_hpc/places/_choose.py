"""Pick one machine and say why; no connection, no side effect."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ..scheduler._models import positive
from ._observe import Observation
from ._pool import DATA_KINDS, Pool

# Left free beside the command, so that the machine does not run out of memory.
MEMORY_RESERVE_MIB = 4096


@dataclass(frozen=True)
class Need:
    """What the command needs at least."""

    cpus: int = 1
    memory_mib: int = 4096
    gpus: int = 0
    minutes: int = 30
    data: str = "internal"

    def __post_init__(self):
        for field in ("cpus", "memory_mib", "minutes"):
            positive(getattr(self, field), field)
        positive(self.gpus, "gpus", minimum=0)
        if self.data not in DATA_KINDS:
            raise ValueError(f"data must be one of {', '.join(DATA_KINDS)}")


@dataclass(frozen=True)
class Choice:
    """The chosen host (None: nowhere) and one line of reason for every host."""

    host: str | None
    reasons: tuple[tuple[str, str], ...]
    busy: bool = False


def _obstacle(need: Need, seen: Observation) -> str | None:
    """Why this machine can never take the command as it is now, or None."""
    if seen.problem:
        return seen.problem
    if seen.cpus < need.cpus:
        return f"has {seen.cpus} CPUs, {need.cpus} needed"
    if seen.memory_mib < need.memory_mib + MEMORY_RESERVE_MIB:
        return (
            f"has {seen.memory_mib} MiB of memory free, {need.memory_mib} needed "
            f"and {MEMORY_RESERVE_MIB} to spare"
        )
    if seen.gpus_free < need.gpus:
        return f"has {seen.gpus_free} of {seen.gpus} GPUs free, {need.gpus} needed"
    return None


def _room(seen: Observation) -> str:
    if seen.disk_busy:
        return f"disk busy (work stood still {seen.disk_stall:.0f} % of the last minute)"
    return f"{seen.cpus_free:.0f} of {seen.cpus} CPUs free (load {seen.load:.0f})"


def choose(pool: Pool, need: Need, seen: Sequence[Observation]) -> Choice:
    """1. May the data go there? 2. Can it run there? 3. Where is most room?

    A machine whose disk cannot keep up has no room, however many CPUs are free.
    When every suitable machine is busy, the one with the least load per CPU is
    taken, those with a busy disk last, and ``busy`` is set: the command then competes or waits there.
    """
    if need.data not in pool.data:
        why = f"{need.data} data may not go to pool {pool.name}"
        return Choice(None, tuple((item.host, why) for item in seen))
    obstacles = {item.host: _obstacle(need, item) for item in seen}
    able = [item for item in seen if obstacles[item.host] is None]
    if not able:
        return Choice(None, tuple(obstacles.items()))
    roomy = [item for item in able if item.cpus_free >= need.cpus and not item.disk_busy]
    if roomy:
        best = max(roomy, key=lambda item: item.cpus_free)
    else:
        best = min(able, key=lambda item: (item.disk_busy, item.load / item.cpus))
    reasons = tuple(
        (
            item.host,
            obstacles[item.host]
            or _room(item)
            + (", chosen" if item is best else ", left out" if item.disk_busy else ""),
        )
        for item in seen
    )
    return Choice(best.host, reasons, busy=not roomy)
