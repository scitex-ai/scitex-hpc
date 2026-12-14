---
description: |
  [TOPIC] SSH forced-command gate
  [DETAILS] `scitex-hpc gate` as an authorized_keys forced command: lets an
  agent's SSH key submit, query, fetch and cancel TSUBAME jobs, push job code,
  and hold one port forward on the credential host, never a shell. Covers the
  verbs, the three-key setup, how clients call them, gate.yaml, the audit log,
  exit codes and the limits.
tags: [scitex-hpc-ssh-gate, ssh, forced-command, security]
---

# SSH forced-command gate

The host that holds the TSUBAME SSH credentials (the gate host) installs an
agent's public key with `command="scitex-hpc gate --config ..."`. Every SSH
session made with that key then runs the gate. The gate reads the requested
command from `SSH_ORIGINAL_COMMAND` and splits it with `shlex`. It never
passes the string to a shell.

## Calling it (agent side)

Two keys, each with its own `Host` alias and `IdentitiesOnly yes` in
`~/.ssh/config`, so ssh never falls back to `id_mesh`:

```text
Host scitex-gate
    HostName <gate-hostname>
    IdentityFile ~/.ssh/id_scitex_gate
    IdentitiesOnly yes
    ProxyCommand cloudflared access ssh --hostname %h
Host scitex-code-sync
    HostName <gate-hostname>
    IdentityFile ~/.ssh/id_scitex_code_sync
    IdentitiesOnly yes
    ProxyCommand cloudflared access ssh --hostname %h
```

```bash
rsync -a ./ scitex-code-sync:                 # rrsync key: into the laptop copy of the code
ssh scitex-gate push-code --profile tsubame   # laptop copy -> TSUBAME (paths fixed in gate.yaml)
ssh scitex-gate help
ssh scitex-gate submit --profile tsubame --spec job.json   # under spec_dirs; '-' (stdin) only if enabled
ssh scitex-gate status --profile tsubame --job-handle tsubame-123456
ssh scitex-gate fetch  --profile tsubame --job-handle tsubame-123456 --dest run-1
ssh scitex-gate cancel --profile tsubame --job-handle tsubame-123456
ssh -L 18780:127.0.0.1:18780 scitex-gate tunnel
```

- `submit` prints `{"job_handle": "<profile>-<job id>", ...}`. Pass that name
  as `--job-handle` afterwards. Handles live on the gate host, not with you.
- `--spec S` without `-` names a file under the gate host's `spec_dirs`.
- `fetch` copies the job's working directory, recorded at submit, into
  `--dest` under the gate host's `fetch_dirs`. It is a transfer only: verify
  the content yourself. If the profile sets `post_fetch_chgrp`, the gate then
  runs `chgrp -R <group>` on that remote directory (TSUBAME's project group
  has a 0 GB quota).
- `push-code` takes only `--profile`. Source, destination, excludes and
  `--delete` all come from the profile's `code_src` / `code_dst` /
  `code_excludes` / `code_delete` in gate.yaml.
- `tunnel` holds the session for the one forward sshd permits (default port
  18780), up to `max_tunnel_seconds`, with a heartbeat on stderr.
- Exit codes: 0 means done, 1 means the action failed, 2 means the gate
  refused the request. Do not retry a refusal. Read the stderr reason.
- Values contain only `[A-Za-z0-9._/+-]`. Shell syntax, `--opt=value`,
  `..` in paths, and paths outside the allowlisted directories are refused.

## Installing it (gate-host side)

Read "Installing the gate (forced command)" in the package docs
(`docs/sphinx/gate.md`). It has all three `authorized_keys` lines, the
install checklist, an example `gate.yaml`, and the threat model. In short:

- Gate key: `restrict,port-forwarding,command="/home/USER/.venv/bin/scitex-hpc gate --config /home/USER/.scitex/hpc/gate.yaml",from="127.0.0.1,::1",permitopen="127.0.0.1:18780"`,
  no `permitlisten`. `id_mesh` and the code-sync key use `restrict,command="rrsync <dir>"`
  (rrsync ships with rsync, e.g. `/usr/bin/rrsync`) and never get `permitopen`:
  `ssh -N -L` opens a permitted forward without running the forced command.
- `port-forwarding` re-enables `-R` too. Blocking remote listeners needs
  `AllowTcpForwarding local` in sshd_config; it is host-wide, so it is optional
  and the host owner's call (scitex-laptop-01 keeps remote forwarding by the
  operator's choice). Port 18780 must serve only the gate/relay service.
- If `gate.yaml` is missing or invalid, or an allowlisted directory is
  group/world-writable or not owned by the gate user, every request is
  refused (fail closed). `allow_stdin_spec` is off by default.
- Every invocation adds one JSON line to a 0600 audit log. The log never holds
  spec contents or credentials.
- The gate limits what the key can do. Who can reach the gate host is the
  Cloudflare Access policy's job.

Python API: `scitex_hpc.gate.run_gate`, `parse_command`, `authorize`,
`load_gate_config`.
