# scitex-hpc

<p align="center">
  <a href="https://scitex.ai">
    <img src="docs/scitex-logo-blue-cropped.png" alt="SciTeX" width="400">
  </a>
</p>

<p align="center"><b>HPC batch dispatch across Slurm and TSUBAME Grid Engine, with persistent Slurm allocations.</b></p>

<p align="center">
  <a href="https://scitex-hpc.readthedocs.io/">Full Documentation</a> · <code>uv pip install scitex-hpc[all]</code>
</p>

<!-- scitex-badges:start -->
<p align="center">
  <a href="https://pypi.org/project/scitex-hpc/"><img src="https://img.shields.io/pypi/v/scitex-hpc.svg" alt="PyPI"></a>
  <a href="https://pypi.org/project/scitex-hpc/"><img src="https://img.shields.io/pypi/pyversions/scitex-hpc.svg" alt="Python"></a>
  <a href="https://github.com/scitex-ai/scitex-hpc/actions/workflows/ci.yml"><img src="https://github.com/scitex-ai/scitex-hpc/actions/workflows/ci.yml/badge.svg" alt="Tests"></a>
  <a href="https://codecov.io/gh/scitex-ai/scitex-hpc"><img src="https://codecov.io/gh/scitex-ai/scitex-hpc/graph/badge.svg" alt="Coverage"></a>
  <a href="https://scitex-hpc.readthedocs.io/en/latest/"><img src="https://readthedocs.org/projects/scitex-hpc/badge/?version=latest" alt="Docs"></a>
  <a href="https://www.gnu.org/licenses/agpl-3.0"><img src="https://img.shields.io/badge/license-AGPL_v3-blue.svg" alt="License: AGPL v3"></a>
</p>
<!-- scitex-badges:end -->

---

## Problem and Solution

| # | Problem | Solution |
|---|---------|----------|
| 1 | **Login nodes silently run compute** — sysadmins kill stray processes, jobs die unannounced | Scheduler submissions place workloads on allocated compute nodes; login-shell SSH resolves the scheduler tools |
| 2 | **Queue wait dominates iteration** for short multi-agent / dev workflows | **`Reservation.book(..., persistent=True)`** — book a node once, `exec()` many short commands inside the same allocation; SIGUSR1 trap auto-resubmits at walltime |
| 3 | **Per-cluster knob soup** (partition, cpus, time, mem) repeated in every job script | Explicit scheduler profiles and portable batch requests, alongside the existing `JobConfig` configuration cascade |

## Installation

```bash
pip install scitex-hpc
```

The scheduler examples below require `scitex_hpc.scheduler`. Older published
packages do not include this interface. To use the current source before its
next release, run this from a checkout of this repository:

```bash
uv pip install -e '.[all]'
```

## Quick Start

The new `scitex_hpc.scheduler` interface provides `ComputeClient`,
`BatchRequest`, explicit `HostProfile` configuration, dry-run plans,
submission, conservative status interpretation, and cancellation for Slurm
and the TSUBAME Grid Engine dialect. Python, CLI, and FastMCP adapters share the same operations.
This is a single-node batch subset, not a claim of live site admission,
interactive Grid Engine leases, MPI, arrays, renewal, or Web API serving.

```python
from scitex_hpc.scheduler import BatchRequest, ComputeClient, HostProfile

client = ComputeClient(HostProfile(host="my-slurm-alias", scheduler="slurm"))
request = BatchRequest(
    argv=("python3", "analysis.py"),
    working_directory="~/proj/my-project",
    cpus=4,
    memory_mib=4096,
    walltime_seconds=60,
)
plan = client.plan(request)  # Pure planning: no SSH or cluster submission.
```

Read the [scheduler portability guide](src/scitex_hpc/_skills/scitex-hpc/19_scheduler-portability.md)
for profile examples, CLI commands, resource-bundle semantics, module setup,
MCP operations, and uncertain submission outcomes. The same guide ships in the
installed skills. Existing Slurm APIs and persistent leases remain available.

## Architecture

```mermaid
flowchart LR
    API[Python / CLI / MCP] --> Client[Batch compute operations]
    Profiles[Configured host profiles] --> Client
    Client --> Slurm[Slurm]
    Client --> Grid[TSUBAME Grid Engine]
    Leases[Existing persistent leases] --> Slurm
    Slurm --> Compute[Allocated compute nodes]
    Grid --> Compute
```

Site settings belong in `~/.scitex/hpc/config.yaml` (relocatable through
`SCITEX_DIR`). Named scheduler profiles reference SSH aliases and verified
site resource mappings; they do not duplicate the Dev hosts registry or store
credentials. Compute runs inside scheduler allocations, not on login nodes.

## 1 Interfaces

<details open>
<summary><strong>Python API ⭐⭐⭐ (primary)</strong></summary>

<br>

```python
from scitex_hpc import JobConfig, srun, sbatch, sync, poll_job, fetch_result

cfg = JobConfig(
    project="scitex-dsp",
    command="pip install -e '.[dev]' -q && python -m pytest tests/ -n 16",
    host="spartan", partition="sapphire",
    cpus=16, time="00:30:00", mem="64G",
)

sync(cfg)                           # 1. push local sources to the cluster
exit_code = srun(cfg)               # 2a. blocking interactive run
job_id = sbatch(cfg)                # 2b. async batch submission
print(poll_job(cfg, job_id))        # {'state': 'COMPLETED', 'exit_code': '0:0', ...}
fetch_result(cfg, job_id)           # downloads the .out file
```

### Reservations (book once, exec many)

```python
from scitex_hpc import JobConfig, Reservation

res = Reservation.book(
    JobConfig(project="dev-pool", host="spartan", partition="cascade",
              cpus=8, mem="32G", time="7-0"),
    persistent=True,                # walltime auto-resubmit via SIGUSR1
)

res.exec("hostname")
res.exec(["python", "-m", "unittest", "discover"])
res.attach(cmd="bash")              # interactive shell on the compute node

# Look up later by friendly name (state in ~/.scitex/hpc/leases/)
res = Reservation.get("dev-pool")
res.release()                       # scancel + clear state
```

</details>

<details>
<summary><strong>CLI ⭐⭐</strong></summary>

<br>

```bash
scitex-hpc lease book dev-pool --host spartan --cpus 8 --mem 32G --time 7-0 --persistent
scitex-hpc lease list
scitex-hpc lease exec dev-pool 'hostname'
scitex-hpc lease attach dev-pool
scitex-hpc lease cancel dev-pool
```

> `reservations` is a **deprecated alias** for `lease` — existing
> `scitex-hpc reservations …` callers keep working (with a one-line
> deprecation notice on stderr), but `lease` is the documented name.

</details>

## Site policies (HPC usage rules as code)

Rules written as instructions are weak, and several agents on one host do not
share what each has used. scitex-hpc ships a cited policy per site
(TSUBAME4, Spartan), checks and records every ssh, poll, submit and retry it
performs in a shared ledger (`~/.scitex/hpc/ledger/`), and refuses with the
rule and its source when a limit would be exceeded.

```bash
scitex-hpc policy show tsubame4          # every rule, value and source section
scitex-hpc policy show-usage tsubame4    # this host's use against the limits
scitex-hpc approve tsubame4 priority --by "<user>" --ref "<evidence>"
```

The same checks run for AI agents as a Claude Code PreToolUse hook
(`scitex-hpc hook show-snippet` prints it):

```json
{"hooks": {"PreToolUse": [{"matcher": "Bash|Write|Edit|MultiEdit|NotebookEdit",
  "hooks": [{"type": "command", "command": "scitex-hpc hook check", "timeout": 15}]}]}}
```

Details: [`21_site-policies.md`](src/scitex_hpc/_skills/scitex-hpc/21_site-policies.md).

### Let it choose the machine

Name your machines once under `pools:`, then send a folder and a command. The machine
with most room is chosen by its real load; output, exit code and result folders come back.

```bash
scitex-hpc compute choose --pool own --cpus 8
scitex-hpc compute execute --pool own --cpus 8 --collect out ./project -- 'python3 analysis.py'
```

Details: [`22_choose-a-machine.md`](src/scitex_hpc/_skills/scitex-hpc/22_choose-a-machine.md).

## Defaults & overrides

Every `JobConfig` field has a `SCITEX_HPC_*` env-var override:

| Field | Default | Env override |
|---|---|---|
| `host` | `spartan` | `SCITEX_HPC_HOST` |
| `partition` | `sapphire` | `SCITEX_HPC_PARTITION` |
| `cpus` | `16` | `SCITEX_HPC_CPUS` |
| `time` | `00:20:00` | `SCITEX_HPC_TIME` |
| `mem` | `128G` | `SCITEX_HPC_MEM` |
| `remote_base` | `~/proj` | `SCITEX_HPC_REMOTE_BASE` |

Resolution priority: explicit `JobConfig` field → env var → built-in default.

Paths, accounts and quota commands of your site have no built-in default. A command
that needs one names the setting and stops:
[`20_env-vars.md`](src/scitex_hpc/_skills/scitex-hpc/20_env-vars.md#values-of-your-site).

## Walltime auto-resubmit (`persistent=True`)

When `persistent=True`, scitex-hpc:

1. Adds `#SBATCH --signal=B:USR1@3600` so SLURM signals the script 1 h before walltime.
2. Wraps the sbatch body with a SIGUSR1 trap that submits the lease's own script (`~/.scitex/hpc/scripts/<lease-id>.sh`) again. If that fails, the reason is kept on the cluster; `lease sync-state` fetches it, and `lease list` shows it as a warning.
3. The friendly name (`dev-pool`) stays stable across resubmits; the SLURM `job_id` changes.

```python
res = Reservation.get("dev-pool")
res.refresh()                       # squeue --user --name=dev-pool
res.exec("...")                     # uses the new job_id
```

SLURM's documented signaling mechanism — no custom daemon. Compatible with HPC policies that ban persistent user-space daemons. SSH ControlMaster pooling on the calling host amortizes per-`exec()` handshake cost.

## Part of SciTeX

`scitex-hpc` is part of [**SciTeX**](https://scitex.ai). Install via
the umbrella with `pip install scitex[hpc]` to use as
`scitex.hpc` (Python) or `scitex hpc ...` (CLI).

>Four Freedoms for Research
>
>0. The freedom to **run** your research anywhere — your machine, your terms.
>1. The freedom to **study** how every step works — from raw data to final manuscript.
>2. The freedom to **redistribute** your workflows, not just your papers.
>3. The freedom to **modify** any module and share improvements with the community.
>
>AGPL-3.0 — because we believe research infrastructure deserves the same freedoms as the software it runs on.

---

<p align="center">
  <a href="https://scitex.ai" target="_blank"><img src="docs/scitex-icon-navy-inverted.png" alt="SciTeX" width="40"/></a>
</p>
