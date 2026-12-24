---
description: |
  [TOPIC] HPC site usage policies, enforced mechanically
  [DETAILS] Cited per-site YAML (TSUBAME4, Spartan), a host-wide flock ledger, the checks scitex-hpc runs before every ssh/poll/submit/retry, user approvals for priority options, and the `scitex-hpc hook check` agent PreToolUse gate.
tags: [scitex-hpc-site-policies]
---

# Site policies

Rules written as instructions are weak: an agent may never read them, and
several agents on one host do not share what each one has used. scitex-hpc
therefore enforces HPC site rules as code, from one place.

| Part | What it does |
|---|---|
| Registry | `site_policy/policies/<site>.yaml`: every rule with its value, source URL and section. `value: null` = unknown, shown but never enforced. |
| Ledger | `~/.scitex/hpc/ledger/<site>.jsonl`, one per site, flock-guarded. Check and record are one atomic step across all processes and agents of the user on the host. |
| In-package guard | Every `exec_remote`, scp, rsync and `ComputeClient` call is checked first. A refusal raises `PolicyViolation`, and nothing is sent. |
| Approvals | `~/.scitex/hpc/approvals/<site>.jsonl`. A priority option is allowed only with an unexpired record of who approved it and the evidence. |
| Agent hook | `scitex-hpc hook check`: a PreToolUse gate that applies the same checks to the shell commands an agent is about to run. |

## Encoded rules

TSUBAME4.0 (handbook ch. 8, AI agent policy, last modified 2026-12-11):

| Rule | Value | Section |
|---|---|---|
| `ssh_new_connections_per_hour` | 30 (ssh, scp, sftp, rsync together; ControlMaster reuse is not new) | 8.10 |
| `poll_min_interval_s` | 60 (qstat/qrstat, per purpose) | 8.9 |
| `max_retries_per_operation` | 3 | 8.5 |
| `submit_max_per_window` | 99 per 300 s ("100 or more in 5 min" is prohibited) | 8.7 |
| `submit_min_interval_s` | 2 | 8.7 |
| `submit_max_queued` | 2000 (enforced when the caller passes the queue count) | 8.7 |
| `scheduler_ops_serial` | true (scitex-hpc holds a per-site scheduler lock) | 8.6 |
| `login_node_forbidden` | ai_agent, resident_or_auto_restart, parallel_build, ide_server, cron | 8.10, FAQ |
| `login_node_max_*` | 600 s, 10 GiB, 100 processes, 500 processes and threads | see `policy show` |
| `approval_required.priority` | `-p` other than -5, `-q prior`, `-ar` | 8.7 |
| `third_party_use` | forbidden | FAQ "prohibited acts" |

The limits of a site are for the ACCOUNT, but a ledger counts only its own host. When several
machines use one account, give each a part: 12 in the override file of each of two hosts
instead of 30 (see Overrides).

Spartan: only what the KB states. Most limits are unknown (no SSH, poll,
retry or submit-rate numbers are published). Stated: third parties may not
connect to compute nodes, persistent control channels for external agents
are forbidden, no TCP servers or ssh-out on login nodes, per-partition queue
limits, and `--qos=covid19` only for COVID-19 projects. `scitex-hpc policy
show spartan` lists each item with its source.

## Overrides

`~/.scitex/hpc/policies/<site>.yaml` (user) and
`<repo>/.scitex/hpc/policies/<site>.yaml` (project, wins). They merge into
the shipped file and may only TIGHTEN: a lower maximum, a longer interval, or
more forbidden entries. Relaxing a shipped value needs `allow_relax: true`
in the USER file, and a project file can never relax, because a repository is
where an agent could write one. A file for an unknown name defines a new site.

```yaml
# ~/.scitex/hpc/policies/tsubame4.yaml - leave headroom for a person's own logins
rules:
  ssh_new_connections_per_hour: 25
```

## CLI

```bash
scitex-hpc policy list
scitex-hpc policy show tsubame4
scitex-hpc policy show-usage tsubame4 [--field ssh_new_connections_last_hour]
scitex-hpc policy acquire tsubame4 --kind ssh --purpose tunnel   # exit 0 allowed+recorded, 1 refused
scitex-hpc policy show-ledger tsubame4 --tail 20
scitex-hpc approve tsubame4 priority --by "<user>" --ref "<mail id / message link>" [--hours 24]
scitex-hpc policy approvals list|revoke tsubame4 [--yes]
scitex-hpc hook check            # PreToolUse JSON on stdin
scitex-hpc hook show-snippet          # settings.json snippet
```

## Python

```python
from scitex_hpc import site_policy as sp

sp.load_policy("tsubame4").value("poll_min_interval_s")       # 60
d = sp.acquire(sp.Intent("tsubame4", new_connections=1, purpose="tunnel"))
d.allowed, d.message(), d.retry_after_s
sp.guard_connection("tsubame", remote_command="qstat")         # raises PolicyViolation
sp.exec_remote(host, command)                                  # checked scitex_ssh.exec_remote
sp.record_retry("tsubame4", "fetch-results")                   # Decision; the 4th retry is denied
```

## Agent hook (Claude Code)

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash|Write|Edit|MultiEdit|NotebookEdit",
        "hooks": [{"type": "command", "command": "scitex-hpc hook check", "timeout": 15}]
      }
    ]
  }
}
```

Decisions:

- **Silent (allow):** the command touches no registered site, or it is within
  the limits. In that case the hook records what will run and prints nothing,
  so it never grants a permission the agent would not otherwise have.
- **deny:** the command would exceed a limit, poll too soon, retry a fourth
  time, use a priority option without an approval, or launch an agent,
  detached program, IDE server, cron job or parallel build on a login node.
  An agent running ON a login node is denied everything. The reason names
  the rule, its source and when the limit frees up.
- **ask:** the command cannot be analysed, a policy file is broken, the
  ledger is busy, the agent runs `scitex-hpc approve`, or it edits the
  ledger, approvals or policy files.

Fail-safe: a pass-through command costs about 0.1 s and imports neither
click, pydantic nor scitex-ssh. Internal errors on an HPC command answer
`ask`, never allow. If the `scitex-hpc` binary itself is missing, Claude Code
treats the hook as non-blocking; for a strict setup use
`"command": "scitex-hpc hook check || exit 2"`.

Other agents: `scitex-hpc hook check --format plain --command "<cmd>"`
exits 0 allow, 2 deny, 3 ask. `--format json` prints `{decision, reason}`.

Not seen by the hook: options set inside a job script (`#$ -p -4`), and hosts
reached through a wrapper that hides the ssh call. The in-package guard
covers scitex-hpc's own calls either way.

## Migrating a shell guard (e.g. a serve-chain `tsubame_conn_guard.sh`)

Replace the hand-kept TSV counter with the shared ledger, so the guard, the
agents and scitex-hpc all count the same connections:

```bash
# was: tsubame_conn_guard.sh <purpose>   (exit 0 allowed+recorded, 1 refused)
scitex-hpc policy acquire tsubame4 --kind ssh --purpose "<purpose>"
# was: tsubame_conn_guard.sh --count
scitex-hpc policy show-usage tsubame4 --field ssh_new_connections_last_hour
# was: LIMIT=${TSUBAME_CONN_LIMIT:-25}
#   -> ~/.scitex/hpc/policies/tsubame4.yaml: rules: {ssh_new_connections_per_hour: 25}
```

The ledger lives under `$SCITEX_DIR` (default `~/.scitex`). Run the guard and
the agents as the same user on the same host so they share it.
