---
description: |
  [TOPIC] Environment Variables
  [DETAILS] `SCITEX_HPC_*` overrides recognised by `JobConfig.resolve()`. Every JobConfig field participates in the cascade `direct → SCITEX_HPC_<UPPER> → ~/.scitex/{hpc,dev}/config.yaml → built-in default`. Drop your cluster's host/partition/account into the env or yaml once and forget. Read this when scripting against scitex-hpc from an environment where flags are inconvenient (CI, agent runners).
tags: [scitex-hpc-env-vars, scitex-hpc, scitex-package]
---

# scitex-hpc environment variables

`JobConfig.resolve(<key>)` walks four sources for every field:

1. Direct value passed to `JobConfig(...)` or the matching `--<flag>` on the CLI
2. `SCITEX_HPC_<UPPER>` environment variable
3. `~/.scitex/hpc/config.yaml` (flat) or `~/.scitex/dev/config.yaml` (nested under `hpc.defaults.<key>`)
4. Built-in cluster-agnostic fallback (see `HPC_DEFAULTS` in `_config.py`)

## Recognised variables

| Variable | Built-in default | Maps to JobConfig field / CLI flag |
|---|---|---|
| `SCITEX_HPC_HOST` | `""` | `host` / `--host` |
| `SCITEX_HPC_PARTITION` | `""` | `partition` / `--partition` |
| `SCITEX_HPC_CPUS` | `4` | `cpus` / `--cpus` |
| `SCITEX_HPC_TIME` | `00:20:00` | `time` / `--time` |
| `SCITEX_HPC_MEM` | `8G` | `mem` / `--mem` |
| `SCITEX_HPC_REMOTE_BASE` | `~/proj` | `remote_base` |
| `SCITEX_HPC_PYTHON_BIN` | `python3` | `python_bin` |
| `SCITEX_HPC_NODELIST` | `""` | `nodelist` / `--nodelist` |
| `SCITEX_HPC_ACCOUNT` | `""` | `account` / `--account` |
| `SCITEX_HPC_QOS` | `""` | `qos` / `--qos` |
| `SCITEX_HPC_GPUS` | `""` | `gpus` / `--gpus` (pass-through to SLURM `--gpus=<SPEC>`) |

Other knobs not in the field cascade:

| Variable | Default | Purpose |
|---|---|---|
| `SCITEX_HPC_LEASE_DIR` | `~/.scitex/hpc/runtime/leases` | Where reservation lease JSON files live |
| `SCITEX_HPC_CONFIG` | unset | Explicit user-config path (overrides the `~/.scitex/...` lookup) |
| `SCITEX_HPC_LEDGER_DIR` | `$SCITEX_DIR/hpc/ledger` | Where connections and queries are counted ([21_site-policies.md](21_site-policies.md)) |
| `SCITEX_HPC_APPROVALS_DIR` | `approvals` beside the ledger folder | Where recorded approvals are read |
| `SCITEX_HPC_LOCAL_SITE` | unset | Says that this machine is a login node of that site; otherwise the host name decides |
| `SCITEX_HPC_ACTOR` | agent id, else `user@host` | Who is written into the ledger |
| `SCITEX_HPC_AGENT` | unset | Any value: the caller is an AI agent, so the rules for agents apply |

## Values of your site

These have no default. The environment variable wins over the key in
`~/.scitex/hpc/config.yaml` (or the file `SCITEX_HPC_CONFIG` names). When both are
missing the command names both and stops with exit code 2; it never guesses.

| Config key | Variable | Needed by |
|---|---|---|
| `ci.base` | `SCITEX_HPC_CI_BASE` | `ci-runners discover`, `watch`, `show-monitor`, `book-supervisor`, `exec-supervisor`, unless `--ci-base` is given |
| `ci.account` | `SCITEX_HPC_CI_ACCOUNT` | `ci-runners book-supervisor`, unless `--account` is given |
| `quota.paths` (list) | `SCITEX_HPC_QUOTA_PATHS` (separated by `:`) | `quota validate`, unless `--path` is given |
| `login_guard.quota_hint` | `SCITEX_HPC_QUOTA_HINT` | `sentinel show`, `sentinel install`: the quota command the guard suggests |

```yaml
ci:
  base: /shared/projects/example-project/ci
  account: example-project
quota:
  paths: [/shared/projects/example-project]
login_guard:
  quota_hint: show-quota example-project
```

Commands that a timer starts see no variable of your shell: use the file for them.

The scripts read the environment only, and stop when a variable is missing:

| Script | Variables |
|---|---|
| `scripts/ci-runner-health.sh` | `CI_ROOT` |
| `scripts/ci-runner-dup-watch.sh` | `CI_ROOT`, `DUP_WATCH_LOG` |
| `scripts/ci-pooled-supervisor.sh` | `CI_POOLED_ROOT`, and the account given to `sbatch` |
| `lock_census/index-lock-census.sh` | `LOCK_CENSUS_PARENTS` (separated by spaces) |
| `model_serve/experiments/*-canary.sh` | `SGLANG_BASE` |

## Example: forget the per-cluster knobs

`~/.scitex/hpc/config.yaml`:

```yaml
host: spartan
partition: sapphire
cpus: 32
mem: 128G
time: 7-0
account: PROJECT
qos: publiccpu
```

After this, every `scitex_hpc.{srun,sbatch}` and `scitex-hpc lease
book` call inherits these — you only need to pass `--gpus` (or anything
else workload-specific) on the command line.

See `general/01_ecosystem_04_environment-variables.md` and
`general/01_ecosystem_06_local-state-directories.md` for the
cross-package conventions on env-var naming and state-dir layout.
