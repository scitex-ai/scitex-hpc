---
description: |
  [TOPIC] Quick Start
  [DETAILS] Smallest useful examples - run a folder on the freest of your machines, or send a
  project to a Slurm host, run a command there and read its exit code.
tags: [scitex-hpc-quick-start]
---

# Quick Start

## On the freest of your own machines

```bash
scitex-hpc compute execute --pool own --cpus 8 --collect out ./project -- 'python3 analysis.py'
```

Needs a pool in `~/.scitex/hpc/config.yaml`; see [22_choose-a-machine.md](22_choose-a-machine.md).

## On a Slurm host

```python
from scitex_hpc import JobConfig, srun, sync

job = JobConfig(project="my-project", command="python3 analysis.py", host="my-cluster", cpus=8)
sync(job)              # copies the current folder to <host>:~/proj/my-project/
exit_code = srun(job)  # waits; the command runs on a compute node
```

`host`, `partition` and the other fields can stand once in the configuration instead
([20_env-vars.md](20_env-vars.md)).

## Without waiting

```python
from scitex_hpc import fetch_result, poll_job, sbatch

job_id = sbatch(job)              # None when the submission failed
poll_job(job, job_id)             # {"state": ..., "exit_code": ..., "elapsed": ...}
fetch_result(job, job_id)         # the job's output file, into .pytest-hpc-output/
```

Not a Slurm site (Grid Engine)? Use [19_scheduler-portability.md](19_scheduler-portability.md).
