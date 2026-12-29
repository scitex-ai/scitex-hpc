# scripts/

Standalone host-side helper scripts for the Spartan integration (not part of the
`scitex_hpc` Python package).

## `ci-pooled-supervisor.sh`

The sbatch script holding the permanent allocation that hosts the pooled,
org-level GitHub Actions runners — including `spartan-pooled-cpu-01`, which
carries the `scitex-ci` label the shared CI template targets.

- **Submit it with the account and the folder of the runners.** The script holds
  neither and stops when one is missing:

  ```bash
  CI_POOLED_ROOT=/shared/projects/example-project/ci-pooled \
    sbatch --account=example-project scripts/ci-pooled-supervisor.sh
  ```

  `SBATCH_ACCOUNT` works instead of `--account`. With neither, Slurm may take your
  default account, which the script cannot tell from a chosen one. Each
  resubmission names the account of the running job again.
- **This file is the SOURCE OF TRUTH. Submit it from here.** It previously
  existed *only* as SLURM per-job spool copies: `_resubmit` runs
  `sbatch "$0"`, and inside a batch job `$0` is
  `/var/spool/slurm/job<N>/slurm_script`. Each hop resubmitted the copy SLURM
  made for it, so the script propagated hop to hop and lived nowhere else on
  disk. One `scancel` and it would have been unrecoverable — with no CI
  available to validate a rewrite. Recovered 2026-07-19
  (md5 `a4074b1a416340a5f6ca9b4b17ea685c`, byte-identical to the running copy).
- **Never patch the spool copy.** Editing it *would* propagate via
  `sbatch "$0"`, which is exactly why it is the wrong instinct — it perpetuates
  the no-durable-source condition. Patch here, then cut the chain over once.
- **Walltime is 24h deliberately, not by oversight.** A 64c/128GB request
  backfills within seconds at 24h and is genuinely Priority-blocked at 14 days
  on `sapphire` under current congestion. Permanence comes from the resubmit,
  not the walltime. Re-verify empirically before changing it.
- **Adding runners needs no edit to this file.** `_scan_and_spawn` globs
  `$CI/actions-runner-*/` and rescans every `RESCAN_INTERVAL` (300s), so a new
  runner directory is adopted within five minutes, with no restart.
- **Monitoring must not key on SLURM job State.** A healthy hop exits
  `FAILED / ExitCode 138:0` (`128+SIGUSR1`), so a State-keyed alarm fires on
  every *success*. Key on the outcome instead — online runners carrying the
  `scitex-ci` label, level-triggered on zero.

### Cutting over

As of 2026-07-21 the pooled runner is **grafted** into the repo-level
supervisor's tree — `ci/actions-runner-spartan-pooled-cpu-01` is a symlink into
`ci-pooled/`, adopted by allocation 12345010 (node155) after its pooled chain
failed to backfill and left the fleet with no `scitex-ci` runner. That graft is
what is serving today.

**Do not submit this script while the graft is live.** Two supervisors on two
nodes would each spawn a keepalive for the same runner registration, producing
`SessionConflictException` and the `_temp` race that stalls jobs into
zero-step timeouts. The in-script `_listener_running` guard does **not** protect
against this: `pgrep` reads only the local node's process table, so it is blind
to a listener held by another allocation.

Order that is safe:

1. Remove the graft symlink from `ci/` and stop its keepalive loop.
2. Submit this script; wait for its listener to come online.
3. Confirm exactly one listener holds the registration
   (`gh api orgs/scitex-ai/actions/runners`).

Step 1 opens a gap, so do it when the fleet is quiet — or accept the gap
knowingly, which is now bounded rather than open-ended because the incumbent
serves its full walltime.

**There is no urgency.** The graft rides an allocation with days of runway.
The natural trigger for cutting over is that allocation approaching its own
walltime boundary, not a calendar date.

Background and the four resubmit-chain failure modes:
`src/scitex_hpc/_skills/scitex-hpc/14_permanent-allocation-doctrine.md`.

## `ci-runner-health.sh`, `ci-runner-dup-watch.sh`

Both need `CI_ROOT` (the folder of the runners); the second also needs
`DUP_WATCH_LOG` (its log, on storage that a login node can read). Without them they
stop with exit code 2.
