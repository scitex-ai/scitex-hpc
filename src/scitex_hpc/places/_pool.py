"""Pools of machines, named in the existing HPC configuration file."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml
from scitex_config._ecosystem import local_state

from ..scheduler._models import identifier

DATA_KINDS = ("public", "internal", "clinical")


@dataclass(frozen=True)
class Pool:
    """Machines that share one Slurm but need not share a disk.

    ``hosts`` are SSH aliases that are also the Slurm node names. ``data`` lists
    the kinds of data that may be placed on them; ``clinical`` is never implied.
    """

    name: str
    hosts: tuple[str, ...]
    data: tuple[str, ...] = ("public", "internal")
    partition: str | None = None

    def __post_init__(self):
        identifier(self.name, "pool name")
        if not isinstance(self.hosts, tuple) or not self.hosts:
            raise ValueError("A pool needs at least one host")
        for host in self.hosts:
            identifier(host, "host SSH alias")
        if len(set(self.hosts)) != len(self.hosts):
            raise ValueError("A pool lists each host once")
        unknown = set(self.data) - set(DATA_KINDS)
        if not self.data or unknown:
            raise ValueError(f"data must be some of {', '.join(DATA_KINDS)}")
        if self.partition is not None:
            identifier(self.partition, "partition")


def load_pool(name: str, *, path: str | Path | None = None) -> Pool:
    """Load pools.NAME; explicit path > SCITEX_HPC_CONFIG > user HPC config."""
    identifier(name, "pool name")
    source = Path(
        path
        or os.environ.get("SCITEX_HPC_CONFIG")
        or local_state.path("hpc", "config.yaml")
    )
    data = yaml.safe_load(source.read_text(encoding="utf-8"))
    pools = data.get("pools") if isinstance(data, Mapping) else None
    if not isinstance(pools, Mapping) or not isinstance(pools.get(name), Mapping):
        raise ValueError(f"No pool named {name!r} in {source}")
    values = dict(pools[name])
    for field in ("hosts", "data"):
        if field in values:
            if not isinstance(values[field], list):
                raise ValueError(f"{field} must be a list")
            values[field] = tuple(values[field])
    return Pool(name=name, **values)
