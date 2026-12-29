# Changelog

All notable changes to `scitex-hpc` are recorded here. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versioning
follows [SemVer](https://semver.org/).

## [Unreleased]

### Added

- `compute pipe` and `places.pipe`: send bytes through one command on a machine of a pool and get
  only its result back. No file is written there; an incomplete answer is an error. Slurm does not
  encrypt the bytes between machines by default.

### Changed

- **Set these before you update.** Paths, accounts and quota commands of one site are no longer
  built in. Each comes from `~/.scitex/hpc/config.yaml` or an environment variable, which wins;
  without it the command names both and stops with exit code 2:
  `ci.base` / `SCITEX_HPC_CI_BASE`, `ci.account` / `SCITEX_HPC_CI_ACCOUNT`,
  `quota.paths` / `SCITEX_HPC_QUOTA_PATHS`, `login_guard.quota_hint` / `SCITEX_HPC_QUOTA_HINT`.
- The scripts stop as well without their variable: `CI_ROOT`, `DUP_WATCH_LOG`, `CI_POOLED_ROOT`,
  `LOCK_CENSUS_PARENTS`, `SGLANG_BASE` (`sglang-qwen38-canary.sh` read `BASE` before).
- `ci-pooled-supervisor.sh` names no account: give it to `sbatch`. Resubmissions keep it.
- The CI wrapper `exec-in-sif.sh` uses the folder in `SCITEX_CI_SHARED_ROOT`; without it,
  node-local temp as before off the site, and it says so.
- `scitex_hpc._quota.DEFAULT_PATHS` and `SPARTAN_QUOTA_HINT_CMD` are gone.

### Fixed

- The failure alarm unit starts the alarm program from the home of the user it runs for.
- `ci-runner-dup-watch.sh` quotes the newest job output, not that of one old job.
- A quota hint with a quote or a percent sign no longer breaks the login guard.
- `compute status` no longer takes the accounting record of an earlier job that had the same,
  reused number. Job handles now keep the submit time (`submitted_at`); older records are left
  out. A handle saved before still loads; for it the newest of several submissions counts.
- A lease booked with `--persistent` renews itself also when its hold body strips `PATH` or
  changes `HOME`: `sbatch` and the paths are resolved before the body runs, and the script saved
  for the lease is submitted, not the spool copy `$0`.
- A renewal that fails is no longer silent. The reason is kept on the cluster; `lease sync-state`
  fetches it, `lease list` warns, and `--json` has it as `renewal_failed`. Leases booked before
  this version keep the old script until they are booked again.

## [0.14.0] - 2026-12-25

### Added

- `compute plan` shows what a TSUBAME 4.0 job will cost before it is submitted: `charge` holds
  the points if the job uses all booked time (`most`) and if it ends at once (`least`), from
  the site's published formula, including the factor for a raised priority. A resource type
  or priority without a published factor gives a warning instead of a number.
- `compute execute --priority urgent|normal|night` orders commands that wait for the same
  machine; without it a command is `normal`. A running command is never stopped for another.
  Where Slurm's `PriorityWeight` settings are too small to keep the levels apart, the command
  says so and runs in the order it came.

## [0.13.1] - 2026-12-25

### Fixed

- `compute choose` / `compute execute` took a machine with free CPUs although all work on it
  waited for the disk. Such a machine is now left out and the reason says "disk busy"; so is
  one that has less than 4 GiB to spare beside the command, or needs over 5 seconds to answer.
- `compute execute` ended with an error although the command had succeeded when removing the
  copy took longer than 20 seconds. It now has ten minutes, and a copy that stays is named.

## [0.13.0] - 2026-12-24

### Added

- `compute choose` and `compute execute`: pick the machine with most room in a named pool
  (`pools:` in the HPC configuration), by its own load, memory and free GPUs and by the
  kind of data allowed there; copy a folder, run a command through Slurm, bring output,
  exit code and `--collect` folders back, remove the copy. Python: `scitex_hpc.places`.

### Fixed

- `compute.unavailable` says truthfully whether a retry can work. It was always
  `retryable: true`, so a program kept asking a host where compute is off. Now
  it is `false` without a runner and when the runner's answer breaks the port
  contract, and a host decides with `RunnerUnavailable(..., retryable=False)`
  (default: `true`, as before).

### Documentation

- Skill pages compared with the code: Quick Start and Python API are written (they were
  empty templates), the command overview names every group, five environment variables are
  added, and the place of the lease files, moved commands and login node limits are correct.

## [0.12.0] - 2026-12-24

### Added

- `ComputeClient.logs()` / `scitex-hpc compute logs`: tail of a job's scheduler
  stdout/stderr, with byte sizes and a `truncated` flag; an unwritten stream is
  `None`. `ComputeClient.fetch()` / `scitex-hpc compute fetch`: pull a remote
  result directory with rsync. Submit handles now carry the plan's
  `stdout_path`/`stderr_path` (optional fields, so older handles still load).
  The transfer obeys the site policy: it uses the shared connection if one
  answers, is recorded in the ledger, and is refused past the hourly limit.

### Fixed

- **Grid Engine: a failed job could be reported as succeeded.** `qacct` can return
  several records for one job number (restarts, parallel tasks), and only the
  first was read. Status now needs exactly one record of a batch job; anything
  else is `unknown` with the reason.
- **Slurm: a failed job could be reported as succeeded.** `sacct` can return
  several rows for one job, and only the first complete one was read. Status now
  needs exactly one row; several rows, a blank state or an incomplete row are
  `unknown` with the reason. A blank state no longer raises an error.
- **`poll_job` could report a failed job array as completed.** Only the first
  `sacct` row was read. Rows that disagree now give the state `UNKNOWN`;
  `job_stats` still lists every array task.

### Removed

- `model_serve/serve-model.sh`, `serve-pair.sh`, `models.d/*.conf`, the names
  `SERVE_SCRIPT`, `MODELS_DIR` and `PACKAGE_DIR` of `scitex_hpc.model_serve`,
  and `scripts/qwen_tunnel.sh`: replaced by `scitex-genai serve`. The last
  release that contains them is **0.11.1** (commit `73d84af`).

## [0.11.1] - 2026-12-23

### Fixed

- **New logins are counted as new logins.** With a shared ssh connection open,
  the ledger recorded a command as `ssh_reuse`, while `scitex_ssh.exec_remote`
  and `copy_from` opened a login of their own (they set `ControlPath=none`).
  The count against a site's hourly limit was too low. Commands and fetched
  files now really go over the shared connection of a registered site, and the
  ledger records what happened.
- A shared connection is used only if it answers. A master whose network line
  is gone still says "running" to `ssh -O check`; such a one is left alone, and
  the command logs in by itself and is counted.

## [0.11.0] - 2026-12-17

### Added

- **Site policies, enforced mechanically** (`scitex_hpc.site_policy`). A
  declarative policy per HPC site ships with the package
  (`site_policy/policies/tsubame4.yaml`, `spartan.yaml`); every rule cites its
  source URL and section, and a rule the official documents do not state is
  `value: null` (shown, never enforced). User (`~/.scitex/hpc/policies/`) and
  project (`<repo>/.scitex/hpc/policies/`) overrides may only tighten a shipped
  limit; relaxing needs `allow_relax: true` in the user file.
  - TSUBAME4 (handbook ch. 8, AI agent policy): 30 new SSH connections per hour,
    one status poll per minute, at most 3 retries, 99 submissions per 5 min,
    2 s between qsub, 2000 queued, serial scheduler operations, no agents,
    resident programs, IDE servers, cron or parallel builds on login nodes,
    `-p -4/-3`, `-q prior` and `-ar` only with the user's approval.
  - Spartan: only what the KB states; SSH, poll, retry and submit-rate limits
    are marked unknown.
- A host-wide **ledger** (`~/.scitex/hpc/ledger/<site>.jsonl`, flock-guarded):
  every ssh, scp, rsync, poll, submit and retry that scitex-hpc performs is
  checked and recorded first, in one atomic step shared by all processes and
  agents of the user. A refusal raises `PolicyViolation` and nothing is sent.
  `ComputeClient` holds a per-site scheduler lock when the site requires serial
  scheduler operations, and waits out the short minimum submit interval.
- **Approvals**: `scitex-hpc approve <site> priority --by WHO --ref EVIDENCE`
  records the user's approval for priority options (expires, default 24 h).
- **Agent hook**: `scitex-hpc hook check` is a Claude Code PreToolUse gate (and
  `--format plain` exit codes for other agents). It finds ssh/scp/sftp/rsync to
  registered sites and the scheduler commands run there, checks the policy and
  ledger, and denies or asks with the rule and its source. Unrelated commands
  pass silently in about 0.1 s; internal errors on HPC commands ask, never allow.
  `scitex-hpc hook show-snippet` prints the settings.json snippet.
- CLI `scitex-hpc policy list|show|show-usage|acquire|show-ledger|approvals`, MCP
  tools `site_policy_*`, and the skill leaf `21_site-policies.md`.

### Changed

- `scitex_hpc` resolves its top-level exports lazily, and `scitex-hpc hook check`
  dispatches before the click tree is imported, so the hook stays fast.
- `python -m scitex_hpc` now exits with the command's return code (it returned
  0 for every command).

## [0.10.2] - 2026-12-17

### Fixed

- Grid Engine: a job removed with `qdel` is reported as **cancelled**, not failed.
  qacct records `deleted_by user@host` for such a job together with `failed 100`
  and `exit_status 137` (Altair Grid Engine, TSUBAME 4.0), so
  `grid_engine_accounting` used to answer failed. A `deleted_by` other than `NONE`
  now maps to cancelled; the native failed code, exit code and who deleted the
  job are kept (`reason=deleted_by=...`) (#150).

## [0.10.1] - 2026-12-16

### Changed

- `compute.jobs.logs` is now `compute.jobs.tail` (`POST /api/v1/compute/jobs/{job_id}/tail`,
  MCP `compute_jobs_tail`): `tail` is in the canonical action catalogue (API-V006),
  `logs` is not. Same parameters and answer; the host port is unchanged.

## [0.10.0] - 2026-12-16

### Added

- The `compute` Web API and MCP tools (`scitex_hpc._rest`, entry point
  `scitex.apis: compute`; install `scitex-hpc[all]`): project-scoped
  `compute.jobs.create` (202 + Job; Python `code` up to 65536 UTF-8 bytes,
  `cpus`, `memory_gb`, `time_limit_minutes`, `project_access` `ro`/`rw`),
  `get`, `list` (newest first), `cancel` and `logs` (read-only tail of
  stdout/stderr). Errors are `compute.*` problems.
- `scitex_hpc.compute_port` (stdlib-only, `PORT_VERSION = "1.0"`): the
  `JobRunner` protocol a host implements and names in the Django setting
  `SCITEX_COMPUTE_RUNNER`. The plugin never executes code; with no runner
  configured every operation answers 503 `compute.unavailable`.

## [0.9.3] - 2026-12-07

### Fixed

- Grid Engine submissions are accepted by sites that reject `qsub -C ''`
  (TSUBAME 4.0: "Script length does not match declared length"). Embedded
  directives are still disabled: each submission passes a fresh, unpredictable
  `-C` prefix, and the plan is refused if any line of the generated job script
  contains it, so workload text can never become a scheduler option (#136).
- `status()` works on TSUBAME 4.0, whose `qstat` refuses `-xml`: the plain
  `qstat` table is read instead (running, queued; other states are reported as
  unknown and the accounting record decides) (#136).

### Fixed

- `install-shell-completion` no longer appends an `eval` line to `~/.bashrc` / `~/.zshrc`
  (scitex-dev#1127). It writes a drop-in file the shell's completion framework scans
  (`${BASH_COMPLETION_USER_DIR:-${XDG_DATA_HOME:-~/.local/share}/bash-completion}/completions/scitex-hpc`,
  zsh `site-functions/_scitex-hpc`, fish `completions/scitex-hpc.fish`), generates the script
  in-process instead of running `scitex-hpc` from `PATH`, is idempotent and atomic, and refuses
  to write into a git work tree. A leftover rc line from an older install is reported, never edited.

### Changed
- Configure subprocess coverage declaratively via coverage.py `patch = ["subprocess"]`; `tests/conftest.py` no longer writes `.pth` shims into site-packages or overwrites `COVERAGE_PROCESS_START` / `COVERAGE_FILE`.

## [0.9.1] - 2026-11-26

First published release since 0.8.1 (v0.8.3 and v0.9.0 were tagged but their
release runs failed or were cancelled on the pinned Spartan runner).

### Fixed
- Ship the owner CLI-audit dictionary (`scitex_hpc/_cli_audit_dict.yaml`, #127)
  so `scitex hpc` passes audit-cli §1d when mounted under the scitex umbrella.
- Release workflow: the canonical hosted caller (ubuntu-latest, CI gate inside
  the org promote reusable, pypa trusted publishing) replaces the Spartan-pinned
  SIF pipeline, whose jobs failed at checkout.

### Fixed
- Canonical HPC runner registration now includes the organization-wide
  `scitex-org-cpu` eligibility label in addition to the existing
  `spartan-cpu` and `scitex-ci` labels. Newly registered runners can therefore
  accept org CPU workflows instead of remaining online and idle while those
  jobs queue elsewhere.

### Removed
- **BREAKING — the `mcp` extra is gone.** Install MCP support with
  `pip install 'scitex-hpc[all]'`. PS-225 restricts extra *names* to
  `{all, dev, docs}`, and `fastmcp` is neither tooling nor documentation, so
  `all` is the only permitted home for it. It stays an *optional* dependency —
  it is imported lazily and a SLURM user who never runs an MCP server should
  not carry it — which is why it is not folded into core.

  **Installing the old extra does NOT fail. It exits 0.** Measured against this
  package with an undeclared extra name (name redacted here, because a literal
  one in prose is itself flagged as a broken install remedy by PS-215 §3):

  ```
  rc=0
  WARNING: scitex-hpc 0.9.0 does not provide the extra '<undeclared>'
  ```

  pip warns, installs the base package, and silently omits the extra. So the old
  command now *looks* like it worked and leaves `fastmcp` missing. Packaging
  offers no alias for a removed extra, so there is no warn-forward phase
  available — the only place a migration signal can live is our own output, and
  every message that mentions installation now says `[all]` and states plainly
  that the old form installs nothing.

  The cost, stated because it is a deliberate trade and not an oversight: there
  is no longer any way to get MCP support without also installing `dev`
  (pytest, ruff) and `docs` (six sphinx packages).

### Added
- Shared single-node batch operations for Slurm and TSUBAME Grid Engine through
  explicit host profiles, Python, CLI and MCP. Live site admission and interactive
  Grid Engine allocations require separate qualification.
- **`scitex-hpc liveness check-heartbeat`** — the same instrument shape for the
  *other* class of thing we run: a bare loop on a node, holding a lockfile
  and appending to a log on a fixed cadence. `liveness check` cannot see
  these at all, because they live inside somebody else's allocation.
  Answers ALIVE / **STALLED** / **STOPPED** / UNKNOWN with its evidence.

  Two distinctions carry the design. **STALLED** (a holder exists but the
  cadence was missed) is never folded into ALIVE — a process that is
  present and not doing its job is the failure that a moving log disguises.
  And **STOPPED must be earned from a node-local observation**: `/proc` is
  node-local and `flock` is not guaranteed cluster-coherent on shared
  storage, so a probe run from the login node can acquire a lock a compute
  node genuinely holds. A false STOPPED authorises starting a replacement,
  and two copies read-modify-writing shared state is worse than none —
  both logs keep moving, so it presents as healthy. Any negative holder
  reading taken from the wrong node is therefore UNKNOWN, never STOPPED.

  A tick that is simply *not due yet* is ALIVE, not UNKNOWN: "no tick yet,
  within interval" is a healthy reading and collapsing it into either pole
  is the bug. Ages are computed from the remote clock against the
  component's own UTC stamps, so no local timezone enters the arithmetic.
- **`scitex-hpc liveness`** — a SLURM job-liveness instrument that answers
  ALIVE / DEAD / **UNKNOWN** with the evidence it used. `UNKNOWN` is a
  first-class answer, not an error: a probe that timed out or found no
  witness must not be reported as either "running" or "gone", because
  collapsing it into a pole is how a dead allocation gets treated as
  healthy (and vice versa).
- **`lease sync-state NAME --dry-run`** — perform the same `squeue` query
  the real run performs and print the lease record it *would* have
  written, without saving. Fields that would change are starred, so what
  catches the eye is the edge rather than the middle:

  ```
  DRY RUN — would sync lease state for spartan-foo, not saved:
    * job_id: '42' -> '200'
    * node: '' -> 'node175'
      walltime_end: None -> None
  ```
- `lease adopt NAME --job-id <id> --host <host> [--persistent]` (also via
  the deprecated `reservations adopt` alias) — register an EXISTING
  running SLURM job as a lease WITHOUT submitting any sbatch. Writes the
  same lease state `book` writes (wraps `Reservation.from_jobid`), so
  post-adopt `lease get` / `lease refresh` work and `refresh`
  re-discovers the job_id by name. Honors "never request a new node":
  brings an ad-hoc / externally-submitted hold-job under lease management
  for the solver to refresh-track. `--persistent` only MARKS the lease
  persistent — it cannot retro-fit a SIGUSR1 walltime auto-resubmit trap
  onto an already-running job (that trap is installed only by `book
  --persistent` at sbatch time); at walltime the job ends and the solver
  re-books one fresh node.
- `reservations book --nodelist NODE` — pin a hold-job to a specific
  compute node (useful for landing on a node the operator already
  needs ssh access to via `pam_slurm_adopt`, or one with a specific
  hardware feature).
- `reservations book --account` / `--qos` — surface SLURM account /
  QOS as first-class flags. Routed through the standard
  `JobConfig.resolve()` cascade so `~/.scitex/hpc/config.yaml`
  defaults propagate.
- `mcp start | doctor | install` — convention §3 MCP CLI compliance.
- `install-shell-completion` / `print-shell-completion` — §1a CLI
  surface.

### Changed
- **Three CLI verbs moved to their canonical spellings.** Every old
  spelling still works and prints a one-line notice to stderr naming its
  replacement — nothing is removed in this release:

  | old | new |
  |---|---|
  | `lease refresh` | `lease sync-state` |
  | `lease cancel` | `lease close` |
  | `lease release` | `lease close` |
  | `quota check` | `quota validate` |

  `lease release` was already a hidden alias but **never warned**; it does
  now. `sync-state` names its object deliberately: in this package `sync`
  already means "rsync files to the cluster" (`scitex_hpc.sync`), and this
  verb moves no bytes — it reconciles the local lease record from
  `squeue`. The Python API names (`Reservation.refresh()`, `.release()`)
  are **unchanged**; this moved CLI verbs only.
- **Renamed the `reservations` CLI command group to `lease`** (shorter,
  now the primary/documented name). Subcommands are
  `book` / `adopt` / `list` / `get` / `exec` / `sync-state` / `attach` /
  `close`.
  `reservations` is kept as a **deprecated alias** that forwards to the
  exact same command objects (no duplicated logic) and prints a one-line
  deprecation notice to stderr — so existing `scitex-hpc reservations …`
  callers keep working with identical behavior and exit codes. Migrate
  to `scitex-hpc lease …` at your convenience.
- `reservations book --host` is no longer `required=True` at the
  Click layer. The package's `JobConfig.resolve("host")` cascade
  (env `SCITEX_HPC_HOST` → `~/.scitex/hpc/config.yaml`) now fills
  the value when omitted, matching the rest of the SciTeX
  convention. Operators with a single cluster never type `--host`
  again. The Python API still raises a clear `ValueError` when the
  cascade comes up empty.
