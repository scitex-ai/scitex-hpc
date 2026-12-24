---
description: |
  [TOPIC] Python API
  [DETAILS] What `scitex_hpc` exports, by purpose, with what each function returns and how it
  reports a failure. Details of the larger parts are in their own pages.
tags: [scitex-hpc-python-api]
---

# Python API

Every Slurm function takes a `JobConfig(project, command="", host=None, partition=None, cpus=None,
time=None, mem=None, ...)`. A field left at `None` is looked up in the environment, then in the
configuration ([20_env-vars.md](20_env-vars.md)).

## Slurm, one job

| Call | Returns | On failure |
|---|---|---|
| `sync(config, local_path=None, delete=False, dry_run=False)` | `True` when copied | `False` |
| `srun(config)` | the exit code of the command | that exit code; `ValueError` without a command |
| `sbatch(config)` | the job number as text | `None`; `ValueError` without a command |
| `poll_job(config, job_id)` | `{"state", "exit_code", "elapsed"}` | `{}` when `sacct` knows nothing; state `UNKNOWN` when its rows disagree |
| `job_stats(config, job_id)` | resources used, per job and array task | |
| `fetch_result(config, job_id, local_dir=".pytest-hpc-output")` | `True` when the output file came back | `False` |
| `job_liveness(host, job_id=None, name=None, node=None)` | a `LivenessResult`: `ALIVE`, `DEAD` or `UNKNOWN` with evidence | a failed query is `UNKNOWN`, never `DEAD` |

## Other parts

| Names | Page |
|---|---|
| `Reservation` (`book`, `exec`, `attach`, `release`, `list`, `from_jobid`) | [11_reservations-api.md](11_reservations-api.md) |
| `scheduler`, `compute_plan`, `compute_submit`, `compute_status`, `compute_cancel` (Slurm and Grid Engine) | [19_scheduler-portability.md](19_scheduler-portability.md) |
| `scitex_hpc.places` (`choose`, `run`) | [22_choose-a-machine.md](22_choose-a-machine.md) |
| `site_policy` | [21_site-policies.md](21_site-policies.md) |
| `detect_module_system()`, `module_load("name/version")`, `load_apptainer()` | environment modules on the machine where Python runs: which system, load and return the changed variables, path of `apptainer` |
| `HPC_DEFAULTS` | the built-in values ([20_env-vars.md](20_env-vars.md)) |
| `validate_customer_policy` and the `*Evidence`, `*Requirements`, `TresValue` models | checks collected Slurm evidence against required limits; asks and changes nothing in Slurm |
