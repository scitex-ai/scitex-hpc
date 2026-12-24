"""Three levels of urgency for commands that wait in the same Slurm queue."""

from __future__ import annotations

import re
import subprocess

# sbatch/srun --nice: a user can only step back, never ahead. "urgent" therefore
# stands where any job without --nice stands, and the other levels wait behind it.
LEVELS = {"urgent": 0, "normal": 1000, "night": 5000}
DEFAULT_LEVEL = "normal"


def _slurm_config() -> str:
    return subprocess.run(
        ["scontrol", "show", "config"], capture_output=True, text=True, timeout=20
    ).stdout


def priority_problem(read=_slurm_config) -> str | None:
    """Why this Slurm cannot tell the levels apart, in one line; None if it can.

    Slurm subtracts ``--nice`` from a job's priority, but not below 1. Where every
    PriorityWeight is 0 all jobs have priority 1 and ``--nice`` changes nothing.
    """
    try:
        config = read()
    except (OSError, subprocess.SubprocessError):
        config = ""
    kind = re.search(r"^PriorityType\s*=\s*(\S+)", config, re.M)
    if kind is None:
        return "Whether Slurm keeps the levels apart is not known: its settings could not be read."
    if kind[1] != "priority/multifactor":
        return None
    weights = [int(n) for n in re.findall(r"^PriorityWeight\w+\s*=\s*(\d+)", config, re.M)]
    if sum(weights) > max(LEVELS.values()):
        return None
    return (
        "Slurm does not keep the levels apart here: its PriorityWeight settings add up to "
        f"{sum(weights)}, more than {max(LEVELS.values())} is needed. Jobs run in the order they came."
    )
