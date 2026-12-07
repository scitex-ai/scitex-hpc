"""Shared gate fixtures: a real gate.yaml, real directories, a real HPC profile file."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

import pytest

HPC_CONFIG = """\
profiles:
  tsubame:
    host: tsubame-test
    scheduler: grid-engine
    dialect: tsubame
    account: tga-example
    max_walltime_seconds: 3600
    bundle:
      resource_type: cpu_4
      cpus: 4
      memory_mib: 8192
  other:
    host: other-test
    scheduler: slurm
"""

SPEC = {"argv": ["hostname"], "working_directory": "~/runs/demo"}


@dataclass
class GateEnv:
    root: Path
    config: Path
    spec_dir: Path
    handle_dir: Path
    fetch_dir: Path
    log: Path
    hpc_config: Path

    def write_config(self, **overrides) -> Path:
        values = {
            "allowed_profiles": ["tsubame"],
            "spec_dirs": [str(self.spec_dir)],
            "handle_dir": str(self.handle_dir),
            "fetch_dirs": [str(self.fetch_dir)],
            "allow_stdin_spec": True,
            "tunnel_port": 18780,
            "max_tunnel_seconds": 2,
            "tunnel_heartbeat_seconds": 1,
            "log_path": str(self.log),
            "hpc_config": str(self.hpc_config),
        }
        values.update(overrides)
        values = {k: v for k, v in values.items() if v is not None}
        # JSON is valid YAML; keeps the fixture free of a YAML writer.
        self.config.write_text(json.dumps(values, indent=2))
        os.chmod(self.config, 0o600)
        return self.config

    def add_handle(self, name="tsubame-4242", *, host="tsubame-test", meta=True):
        handle = {"host": host, "scheduler": "grid-engine", "native_id": "4242"}
        (self.handle_dir / f"{name}.json").write_text(json.dumps(handle))
        if meta:
            (self.handle_dir / f"{name}.meta.json").write_text(
                json.dumps({"profile": "tsubame", "working_directory": "~/runs/demo"})
            )
        return name

    def log_records(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]


@pytest.fixture
def gate_env(tmp_path) -> GateEnv:
    root = tmp_path / "gate"
    env = GateEnv(
        root=root,
        config=root / "gate.yaml",
        spec_dir=root / "specs",
        handle_dir=root / "handles",
        fetch_dir=root / "results",
        log=root / "log" / "gate.log",
        hpc_config=root / "hpc.yaml",
    )
    for directory in (env.spec_dir, env.handle_dir, env.fetch_dir, env.log.parent):
        directory.mkdir(parents=True)
        # Explicit: the gate refuses group/world-writable allowlisted dirs, and
        # the result must not depend on the umask of the machine running tests.
        directory.chmod(0o700)
    env.hpc_config.write_text(HPC_CONFIG)
    (env.spec_dir / "job.json").write_text(json.dumps(SPEC))
    env.write_config()
    return env
