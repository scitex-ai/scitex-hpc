---
description: |
  [TOPIC] CLI Reference
  [DETAILS] scitex-hpc CLI subcommand catalog — `lease` book/list/get/exec/refresh/attach/cancel (the `reservations` group is a deprecated alias); `mcp` start/doctor/list-tools/install; `dev skills` list/get/install; `install-shell-completion` / `print-shell-completion` for tab completion; introspection via `list-python-apis` and `mcp list-tools -v|-vv|-vvv`. Universal flags (-V/-h/--help-recursive/--json) and per-verb pass-throughs (--dry-run / -y / --gpus). Read this when wiring scitex-hpc into a workflow or scripting around the CLI.
tags: [scitex-hpc-cli-reference, scitex-hpc, scitex-package]
---

# scitex-hpc CLI Reference

Generated CLI surface — `scitex-hpc --help-recursive` is always authoritative;
this leaf is a curated overview.

## Top-level shape

```text
scitex-hpc [OPTIONS] COMMAND [ARGS]...
```

Options of `scitex-hpc` itself (every subcommand has `--help`; many, not all, take their own `--json`):

| Flag | Meaning |
|---|---|
| `-V`, `--version` | Print version and exit |
| `-h`, `--help` | Show help |
| `--help-recursive` | Recursive help dump (every subcommand) |
| `--json` | Emit structured JSON output (propagates to subcommands) |

## All groups

| Group or command | Purpose | Page |
|---|---|---|
| `compute choose`, `compute execute` | run a folder on the freest machine of a pool | [22](22_choose-a-machine.md) |
| `compute plan/submit/status/cancel/logs/fetch` | batch jobs on Slurm or Grid Engine | [19](19_scheduler-portability.md) |
| `lease …` | hold an allocation and run many commands in it | below |
| `policy …`, `approve`, `hook …` | rules of a computing site | [21](21_site-policies.md) |
| `walltime show PARTITION` | longest walltime you really get: partition, QOS and account together | `--help` |
| `quota validate` | warns when the file count nears the quota (`--threshold`, default 90 %); needs `quota.paths` | [20](20_env-vars.md), `--help` |
| `liveness check` | is a Slurm job alive, dead or unknown, with evidence | `--help` |
| `liveness check-heartbeat --log FILE` | is a program still writing its log | `--help` |
| `ci-runners …` | the CI runners held in an allocation (`discover`, `show-*`, `watch`, supervisors); needs `ci.base` | [14](14_permanent-allocation-doctrine.md), [20](20_env-vars.md), `--help` |
| `audit-deploys` | are the editable installs of an environment behind their upstream (exit 20) or is their source gone (21) | `--help` |
| `sentinel …` | guard on a site's login node; `install` changes `~/.bashrc` there and is a dry run without `--yes`; needs `login_guard.quota_hint` | [20](20_env-vars.md), `--help` |
| `tunnel-supervisor …` | script that keeps a tunnel open: `show` prints it, `install` writes it; starting it is up to you | `--help` |
| `dev skills …`, `mcp …`, `list-python-apis`, `*-shell-completion` | the package itself | below |

## Leases (the headline workflow)

Book a SLURM allocation once, `exec` many commands inside it. Every
lease is a long-lived blocker job (`tail -f /dev/null` by default)
so the lease and queue position survive across operator workflows.

> **Deprecated alias:** `reservations` forwards to `lease` (same
> subcommands) and prints a one-line deprecation notice to stderr.
> Use `lease` in new scripts; existing `scitex-hpc reservations …`
> callers keep working unchanged.

| Verb | Purpose |
|---|---|
| `lease book NAME` | Submit a hold-job and (optionally) wait for RUNNING |
| `lease adopt NAME --job-id <id> --host <host>` | Register an EXISTING running SLURM job as a lease (NO sbatch); writes the same lease state as `book`. `--persistent` only marks it (cannot retro-add the SIGUSR1 resubmit trap to a running job) |
| `lease list` | List active leases (lease-file view) |
| `lease get NAME` | One lease as JSON |
| `lease exec NAME 'CMD'` | Run `CMD` inside the allocation (returns stdout/stderr/exit) |
| `lease sync-state NAME` | Reconcile the local lease record from `squeue --name=...` (after walltime resubmit, or after a `book` poll-timeout). Moves no files — `scitex_hpc.sync` is the file transfer |
| `lease attach NAME` | Open an interactive shell on the compute node |
| `lease verify NAME` | Compare the size in the lease's name with what Slurm granted; exit 30 when they differ |
| `lease close NAME` | `scancel` + clear lease state |

Deprecated spellings still accepted for one minor-version cycle, each
warning once on stderr: `lease refresh` → `sync-state`, `lease cancel` and
`lease release` → `close`, `quota check` → `quota validate`.

### `book` flags

```text
NAME                          (positional) lease label
--host TEXT                   SSH host. Falls back to $SCITEX_HPC_HOST → ~/.scitex/hpc/config.yaml
--partition TEXT              SLURM partition
--cpus INTEGER                CPUs per task
--time TEXT                   Walltime (7-0, 1:00:00, …)
--mem TEXT                    Memory (e.g. 32G)
--nodelist NODE               Pin to a specific node
--account TEXT                SLURM account / project (e.g. PROJECT)
--qos TEXT                    QOS tier (e.g. publiccpu)
--gpus SPEC                   GPU request, pass-through to --gpus=<SPEC>
                              Examples: 1, a100:2, h100:4
--persistent                  walltime auto-resubmit via SIGUSR1
--hold-body TEXT              Custom sbatch script body (default: tail -f /dev/null)
--tmux-server SOCKET          Bootstrap a long-lived tmux server as PID 1
--poll-timeout FLOAT          How long to poll for RUNNING (default 300s)
--poll-interval FLOAT         Poll cadence
--dry-run                     Print plan without sbatch'ing
-y, --yes                     Skip confirmation prompt
--json                        Emit JSON output
```

### Important behavior — `book` never auto-scancels

If `--poll-timeout` expires while the SLURM job is still PENDING, `book`
**saves the lease and returns** with `node = null`. The SLURM job stays
queued. Later, run `scitex-hpc lease sync-state NAME` to fill in
`node` once SLURM schedules it. Tear down only via `lease close`.

Rationale: leases are intentionally idle blockers so an operator
can `exec` workloads on demand. An auto-scancel on poll timeout would
silently undo the operator's queue position on a busy partition — and
makes the CLI dangerous for agents that retry.

## Introspection

| Command | Purpose |
|---|---|
| `list-python-apis [-v\|-vv\|-vvv] [--json]` | Public Python API symbols |
| `mcp list-tools [-v\|-vv\|-vvv] [--json]` | MCP tools registered on this package |
| `mcp doctor` | Health-check the MCP server + fastmcp |

## MCP server commands (§3 four mandatory subcommands)

| Command | Purpose |
|---|---|
| `mcp start [--dry-run]` | Start the FastMCP server (stdio) |
| `mcp doctor` | Check fastmcp + server importability |
| `mcp list-tools [-v\|-vv\|-vvv] [--json]` | List registered tools |
| `mcp install [--json]` | Print install + claude-desktop config snippet |

## Skills (`dev skills`; the old spelling `skills` still works and warns)

| Command | Purpose |
|---|---|
| `dev skills list [--json]` | List bundled skill files |
| `dev skills get NAME [--json]` | Print a skill's contents |
| `dev skills install [--claude-symlink] [--no-link] [--dry-run] [-y]` | Install to `~/.scitex/dev/skills/scitex-hpc/`; with `--claude-symlink`, also expose at `~/.claude/skills/scitex/` |

## Tab completion

Click-driven completion isn't auto-active. Run once; it writes a drop-in
file the shell's completion framework scans and **never edits a shell rc
file** (`~/.bashrc` / `~/.zshrc` are often symlinks into a tracked dotfiles
checkout):

```bash
scitex-hpc install-shell-completion --shell bash   # → ~/.local/share/bash-completion/completions/scitex-hpc
scitex-hpc install-shell-completion --shell zsh    # → ~/.local/share/zsh/site-functions/_scitex-hpc
scitex-hpc install-shell-completion --shell fish   # → ~/.config/fish/completions/scitex-hpc.fish
```

bash-completion (>= 2) loads the bash file on the first `<TAB>` in a new
shell; fish loads its file automatically; zsh needs the directory on `fpath`
before `compinit`. `$BASH_COMPLETION_USER_DIR`, `$XDG_DATA_HOME` and
`$XDG_CONFIG_HOME` are honoured. The command is idempotent and refuses to
write into a git work tree. Older versions appended
`eval "$(_SCITEX_HPC_COMPLETE=bash_source scitex-hpc)"  # scitex-hpc tab completion`
to the rc file; that line is no longer needed and can be deleted.

`scitex-hpc print-shell-completion --shell SHELL` emits the script to
stdout if you'd rather wire it in by hand.

## See also

- `general/03_interface_02_cli/` — universal CLI conventions, banned leaves, audit rules.
- [11_reservations-api.md](11_reservations-api.md) — programmatic Python API for leases.
- [20_env-vars.md](20_env-vars.md) — `SCITEX_HPC_*` environment overrides for the resource flags of `lease book`.
