---
description: |
  [TOPIC] Choose a machine
  [DETAILS] Let scitex-hpc pick the machine: `compute choose` shows it with reasons, `compute execute` copies a folder there, runs a command through Slurm and brings output and result folders back.
  A heavy test or analysis should run where there is room, and the machines share a Slurm but no disk.
  Name the machines once under `pools:` in the HPC configuration, then `scitex-hpc compute execute --pool NAME --cpus 8 --collect out FOLDER -- 'COMMAND'`.
tags: [scitex-hpc-choose-a-machine]
---

# Let scitex-hpc choose the machine

```yaml
# ~/.scitex/hpc/config.yaml
pools:
  own:
    hosts: [machine-a, machine-b]   # SSH aliases = Slurm node names
    data: [public, internal]        # the default; add clinical only where it may go
```

```bash
scitex-hpc compute choose --pool own --cpus 8        # which one, and why; runs nothing
scitex-hpc compute execute --pool own --cpus 8 --collect out ./project -- 'python3 analysis.py'
```

How it chooses, in this order:

1. May the data go there (`--data`, default `internal`)?
2. Can the machine run it: CPUs, free memory (4 GiB more than asked), free GPUs, does it answer within 5 seconds?
3. Most free CPUs, by the machine's own load. Slurm's value is minutes old and does
   not count work started without Slurm. When all are busy, the least busy one.
   A machine whose disk was the brake in more than 25 % of the last minute is left out
   ("disk busy"), even with free CPUs; it is taken only when no other can run the command.

Worth knowing:

- The exit code is the command's. Output comes back while it runs.
- `--collect` folders come back also when the command failed.
- `--priority urgent|normal|night` (default `normal`) says who goes first when commands wait for
  the same machine. A running command is never stopped. Slurm needs a large `PriorityWeight` for
  this, e.g. `PriorityWeightPartition=10000`; without it the command says so and nobody goes first.
- Not copied: environments, caches, `.env*` (but `.env.example` is), `secrets/`, `*.key`, `*.pem`. Build the
  environment inside the command, e.g. with `uv`.
- The copy on the other machine is removed afterwards.
- Files changed outside the `--collect` folders stay there and are lost.
