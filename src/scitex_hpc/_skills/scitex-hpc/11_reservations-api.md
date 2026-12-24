---
description: |
  [TOPIC] Reservations API
  [DETAILS] Reservation primitive — book a SLURM allocation once, run many short commands inside via srun --jobid --overlap. Cuts queue wait from minutes to one ssh round-trip per command.
tags: [scitex-hpc-reservations-api, scitex-hpc, scitex-package]
---

# Reservations API

`Reservation` lets you book a node once, then exec many short commands
inside the live allocation via `srun --jobid --overlap` — cutting queue
wait from minutes to one ssh round-trip per command.

## Python

```python
from scitex_hpc import JobConfig, Reservation

# Once: book a 7-day allocation
res = Reservation.book(
    JobConfig(host="spartan", partition="cascade",
              cpus=8, mem="32G", time="7-0", project="dev-pool"),
    persistent=True,        # walltime auto-resubmit via SIGUSR1 trap
    tmux_server="sac",      # bootstrap a long-lived tmux server
)

# Many times: run commands inside the allocation — no queue wait
res.exec("hostname").stdout                 # → "spartan-bm022.hpc..."; also .returncode, .stderr
res.exec(["python", "-m", "pytest", "-n", "8"])
res.attach(cmd="bash")                      # interactive shell on compute node

# Look up later (state lives in ~/.scitex/hpc/runtime/leases/)
res = Reservation.get("dev-pool")
res.refresh()                               # picks up new job_id after walltime-resubmit
res.release()                               # scancel + clear state
```

## CLI equivalent

`lease` is the primary command name; `reservations` remains as a
deprecated alias (same subcommands, prints a one-line stderr notice).

```bash
scitex-hpc lease book dev-pool --host spartan --cpus 8 --mem 32G \
    --time 7-0 --tmux-server sac --persistent
scitex-hpc lease book gpu-l40s --partition gpu-l40s --gpus 1 \
    --cpus 16 --mem 256G --time 7-0 --account punim2354 --persistent
scitex-hpc lease list
scitex-hpc lease exec dev-pool 'hostname'
scitex-hpc lease attach dev-pool
scitex-hpc lease close dev-pool          # canonical teardown verb
```

## `book` never auto-scancels

If `Reservation.book(...)` polls past `--poll-timeout` while the SLURM
job is still PENDING, it **saves the lease and returns** with `node =
None`; the SLURM job stays queued. Run `Reservation.get(name).refresh()`
(or `scitex-hpc lease sync-state NAME`) later to pick up the node
once SLURM schedules it. Tear down only via `release()` / `lease close`.

The Python method names (`Reservation.refresh()`, `.release()`) are
unchanged — this migration moved the CLI verbs only.

This is intentional — reservations are long-lived blockers, and an
auto-cancel on poll timeout would silently undo the operator's queue
position on a busy partition (and footguns retrying agents).

## When to use what

- **Just submit a job and read the result** → `sbatch` + `poll_job` + `fetch_result`
- **Run interactively** → `srun`
- **Iterate against a held allocation** → `Reservation.book(persistent=True).exec(...)` repeatedly
- **Multi-agent fleet on one node** → `Reservation.book(persistent=True, tmux_server="sac")` + scitex-agent-container's `runtime: slurm-tenant`
