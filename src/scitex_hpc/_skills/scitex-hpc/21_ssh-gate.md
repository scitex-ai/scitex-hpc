---
description: |
  [TOPIC] SSH forced-command gate
  [DETAILS] `scitex-hpc gate` as an authorized_keys forced command: lets an
  agent's SSH key submit, query, fetch and cancel TSUBAME jobs and hold one
  port forward on the credential host, never a shell. Covers the verbs, how
  clients call them, gate.yaml, the audit log, exit codes and the limits.
tags: [scitex-hpc-ssh-gate, ssh, forced-command, security]
---

# SSH forced-command gate

The host that holds the TSUBAME SSH credentials (the gate host) installs an
agent's public key with `command="scitex-hpc gate --config ..."`. Every SSH
session made with that key then runs the gate. The gate reads the requested
command from `SSH_ORIGINAL_COMMAND` and splits it with `shlex`. It never
passes the string to a shell.

## Calling it (agent side)

```bash
ssh gate help
ssh gate submit --profile tsubame --spec - < job.json   # BatchRequest JSON on stdin
ssh gate status --profile tsubame --job-handle tsubame-123456
ssh gate fetch  --profile tsubame --job-handle tsubame-123456 --dest run-1
ssh gate cancel --profile tsubame --job-handle tsubame-123456
ssh -L 18780:127.0.0.1:18780 gate tunnel
```

- `submit` prints `{"job_handle": "<profile>-<job id>", ...}`. Pass that name
  as `--job-handle` afterwards. Handles live on the gate host, not with you.
- `--spec S` without `-` names a file under the gate host's `spec_dirs`.
- `fetch` copies the job's working directory, recorded at submit, into
  `--dest` under the gate host's `fetch_dirs`. It is a transfer only: verify
  the content yourself.
- `tunnel` holds the session for the one forward sshd permits (default port
  18780), up to `max_tunnel_seconds`, with a heartbeat on stderr.
- Exit codes: 0 means done, 1 means the action failed, 2 means the gate
  refused the request. Do not retry a refusal. Read the stderr reason.
- Values contain only `[A-Za-z0-9._/+-]`. Shell syntax, `--opt=value`,
  `..` in paths, and paths outside the allowlisted directories are refused.

## Installing it (gate-host side)

Read "Installing the gate (forced command)" in the package docs
(`docs/sphinx/gate.md`). It has the exact `authorized_keys` line
(`restrict,port-forwarding,command=...,from="127.0.0.1,::1",permitopen=...`),
an example `gate.yaml`, and the threat model. In short:

- If `gate.yaml` is missing or invalid, every request is refused (fail closed).
- Every invocation adds one JSON line to a 0600 audit log. The log never holds
  spec contents or credentials.
- The gate limits what the key can do. Who can reach the gate host is the
  Cloudflare Access policy's job.

Python API: `scitex_hpc.gate.run_gate`, `parse_command`, `authorize`,
`load_gate_config`.
