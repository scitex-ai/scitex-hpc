# Installing the gate (forced command)

`scitex-hpc gate` lets an SSH key run a fixed set of TSUBAME job actions on
the gate host (the laptop that holds the TSUBAME SSH credentials). It never
gives that key a shell. sshd runs the gate for every connection that uses the
key and puts the client's requested command in `SSH_ORIGINAL_COMMAND`. The
gate splits that string with `shlex`, accepts one verb from a fixed table,
checks the profile and every path against `gate.yaml`, and calls scitex-hpc
Python code with typed values. The string never reaches a shell: there is no
`shell=True`, `os.system` or `eval` in the gate.

## Allowed verbs

| Client runs `ssh <gate-host> ...` | What the gate does |
|---|---|
| `submit --profile P --spec S` | Submits the `BatchRequest` JSON in `S`, which must resolve under a `spec_dirs` entry. Stores the handle in `handle_dir` and prints its name (`<profile>-<job id>`). |
| `submit --profile P --spec -` | The same, with the JSON read from stdin (at most 64 KiB) and validated against the `BatchRequest` schema. Off by default; needs `allow_stdin_spec: true`. |
| `status --profile P --job-handle H` | Queries the scheduler for the stored handle `H`. Prints the normalized state as JSON. |
| `fetch --profile P --job-handle H [--dest D]` | rsyncs the job's working directory (recorded at submit) into `D` under a `fetch_dirs` entry. The default `D` is `<first fetch_dir>/<H>`. It skips symlinks that point outside the tree and never deletes anything. If the profile sets `post_fetch_chgrp: G`, a successful pull is followed by `chgrp -R G` on the job's remote directory. |
| `cancel --profile P --job-handle H` | Requests cancellation of that one job. |
| `push-code --profile P` | rsyncs the profile's `code_src` (a gate-host directory) to its `code_dst` on the cluster, over the profile's SSH route. Both paths come from `gate.yaml`; the client passes none. Applies `code_excludes`, skips symlinks that point outside `code_src`, and adds `--delete` only when `code_delete: true`. Refused when the profile has no `code_src`/`code_dst`. |
| `tunnel` | Keeps the session open for the one forward that sshd permits (`tunnel_port`), with a heartbeat on stderr. It returns when the client goes away or after `max_tunnel_seconds`. |
| `help` | Lists the verbs and the allowed profiles. |

Exit codes: `0` means done. `1` means an allowed action failed (for example,
the scheduler refused it, a transfer did not complete, or the post-fetch
`chgrp` failed after the results were already copied). `2` means the gate
refused the request.

The gate refuses, with exit code 2 and a message on stderr:

- an empty command (an interactive login attempt);
- any other verb, option or extra argument (for example a path after
  `push-code --profile P`);
- a profile that is not in `allowed_profiles`;
- shell syntax such as `;`, `&&`, `|`, `$(...)` or backticks, plus newlines
  and other control characters, NUL bytes, and whitespace inside a value;
- `--opt=value` spellings;
- paths containing `..`, absolute paths outside the allowed directories, and
  symlinks whose target is outside them (checked after `realpath`);
- over-long input: more than 4096 characters, more than 12 arguments, or an
  argument longer than 1024 characters.

## 1. Write `gate.yaml`

The gate looks for its config in this order: the `--config` option (use this
form in `authorized_keys`), then `$SCITEX_HPC_GATE_CONFIG`, then
`~/.scitex/hpc/gate.yaml`. The lookup does not depend on the working
directory. The gate refuses every request (it fails closed) if:

- the file is missing, unreadable, invalid, group/world-writable or owned by
  another user, or has an unknown key (also inside `profiles:`);
- any allowlisted directory that exists (`handle_dir`, `spec_dirs`,
  `fetch_dirs`, every `code_src`, and the directory of `log_path`) is not
  owned by the gate user or is group- or world-writable. Use `chmod 700`.
  Directories that do not exist yet are created by the gate, owned by it.

```yaml
# ~/.scitex/hpc/gate.yaml   (chmod 600)
allowed_profiles: [tsubame]            # names from profiles: in the HPC config
hpc_config: ~/.scitex/hpc/config.yaml  # optional; this is the default
handle_dir: ~/.scitex/hpc/gate/handles # submit writes handles here (created 0700)
spec_dirs: [~/.scitex/hpc/gate/specs]  # --spec files must resolve under these
fetch_dirs: [~/.scitex/hpc/gate/results]  # fetch --dest must resolve under these; omit to disable fetch
allow_stdin_spec: false                # DEFAULT false: 'submit --spec -' runs any program (see threat model)
tunnel_port: 18780                     # must match permitopen in authorized_keys
max_tunnel_seconds: 3600               # one 'tunnel' session lasts at most this long
tunnel_heartbeat_seconds: 30
log_path: ~/.scitex/hpc/gate/gate.log  # JSON lines, created 0600
profiles:                              # optional per-profile extras; keys must be in allowed_profiles
  tsubame:
    code_src: ~/proj/scitex-on-tsubame-copy   # gate-host dir (chmod 700) that push-code sends
    code_dst: ~/proj/scitex-on-tsubame        # cluster dir; absolute or ~/, never / or ~
    code_excludes: [data/, outputs, .git]     # rsync --exclude patterns, [A-Za-z0-9._/*?+-] only
    code_delete: false                        # true adds rsync --delete (mirror deletions)
    post_fetch_chgrp: tsubame-users           # after fetch: chgrp -R on the job's remote dir
```

`allow_stdin_spec` stays **off** unless you set it. With it off, `submit`
accepts only spec files that the gate host's owner placed in `spec_dirs`.

`post_fetch_chgrp` exists because the TSUBAME project group has a 0 GB
quota: files a job creates must be moved to the user group. The value must
match `[a-z_][a-z0-9_-]{0,31}`; anything else refuses the whole config. The
target is the job's recorded working directory (what `fetch` pulled), never
the home directory, `/` or a top-level directory.

The gate reads profiles only from `hpc_config`, or from
`$SCITEX_DIR/hpc/config.yaml` when `hpc_config` is not set. It ignores
`SCITEX_HPC_CONFIG`, so the whole policy lives in one file.

## 2. The keys on the gate host

The gate host carries **three** keys for this workflow. Each does one thing,
and only the gate key can forward a port. Review the three lines together.

```text
# 1. Gate key (new): TSUBAME job verbs + the one tunnel port
restrict,port-forwarding,command="/home/USER/.venv/bin/scitex-hpc gate --config /home/USER/.scitex/hpc/gate.yaml",from="127.0.0.1,::1",permitopen="127.0.0.1:18780" ssh-ed25519 AAAA... agent-gate@host

# 2. id_mesh: file sync only (designed by the installer; shown for reference)
restrict,command="/usr/bin/rrsync /home/USER/proj/affairs",from="127.0.0.1,::1" ssh-ed25519 AAAA... id_mesh@host

# 3. Code-sync key (new): job code into the laptop copy that push-code sends
restrict,command="/usr/bin/rrsync /home/USER/proj/scitex-on-tsubame-copy",from="127.0.0.1,::1" ssh-ed25519 AAAA... agent-code@host
```

`rrsync` ships with rsync. Its path depends on the distribution
(`/usr/bin/rrsync` on Debian/Ubuntu; some packages put it under
`/usr/share/doc/rsync/scripts/`). Use the absolute path that exists on the
gate host, because sshd's non-interactive `PATH` may not include it.

About the gate key line:

- Use the absolute path of the installed `scitex-hpc`, for the same `PATH`
  reason.
- `command=` forces the gate for every session of this key, whatever the
  client asks for. scp, sftp, rsync and `ssh host bash` all go through the
  gate, and the gate refuses them.
- `restrict` turns off port, agent and X11 forwarding, PTY allocation, and
  `~/.ssh/rc`. **`port-forwarding` turns port forwarding back on.** Without
  it, `permitopen` has nothing to allow and `tunnel` carries no traffic.
  `tests/integration/test_gate_sshd.py` checks this against a real sshd.
- `permitopen="127.0.0.1:18780"` is the only destination the key can forward
  to. A forward to any other host or port is refused by sshd.
- `from="127.0.0.1,::1"` is loopback because the gate host is reached through
  a Cloudflare Tunnel. `cloudflared` on the gate host connects to sshd from
  localhost, so every legitimate session arrives from loopback, and a
  connection from anywhere else is refused.

**`permitopen` goes on the gate key only.** `ssh -N -L ...` opens a permitted
forward *without running the forced command*, so a `permitopen` on an rrsync
key would hand that key a tunnel that neither rrsync nor the gate ever sees.
The two rrsync keys keep plain `restrict` (no forwarding at all).

**Remote forwards (`-R`): optional sshd hardening, a host decision.**
`port-forwarding` re-enables remote forwarding as well as local, and
`authorized_keys` has no way to switch only `-R` off: `permitlisten="none"`
makes OpenSSH reject the whole key line, and leaving `permitlisten` out allows
a listen on any port. So with the OpenSSH default (`AllowTcpForwarding yes`) a
holder of the gate key **can open a remote listener on the gate host**.

To block that, put this in the gate host's `sshd_config` (globally, or in a
`Match User USER` block) and reload sshd:

```text
AllowTcpForwarding local
```

This is host-wide: it also stops every other remote forward to that host
(for example a reverse tunnel an operator asks agents to set up). Whether to
apply it is the host owner's decision. On scitex-laptop-01 the operator chose
to keep remote forwarding (2026-12, agents set up reverse tunnels for him on
request), so there the remote-listener ability of the gate key is an accepted
risk. The gate itself still limits commands; the Cloudflare Access policy
limits who can connect at all.

The e2e tests show both halves against a real sshd: with
`AllowTcpForwarding yes` the gate key line can open a remote listener; with
`local` it cannot, and the permitted `-L` tunnel still works.

### Client side: one Host alias per key

On the agent host, give each new key its own `Host` alias with
`IdentitiesOnly yes`, so ssh offers only that key and never falls back to
`id_mesh` (or any key in an agent):

```text
# ~/.ssh/config on the agent host
Host scitex-gate
    HostName <gate-hostname>
    User USER
    IdentityFile ~/.ssh/id_scitex_gate
    IdentitiesOnly yes
    ProxyCommand cloudflared access ssh --hostname %h

Host scitex-code-sync
    HostName <gate-hostname>
    User USER
    IdentityFile ~/.ssh/id_scitex_code_sync
    IdentitiesOnly yes
    ProxyCommand cloudflared access ssh --hostname %h
```

Then:

```bash
rsync -a --delete ./ scitex-code-sync:                     # rrsync: paths are relative to the copy dir
ssh scitex-gate push-code --profile tsubame                # copy dir -> TSUBAME code_dst
ssh scitex-gate help
ssh scitex-gate submit --profile tsubame --spec job.json   # S under spec_dirs ('-' only if allow_stdin_spec)
ssh scitex-gate status --profile tsubame --job-handle tsubame-123456
ssh scitex-gate fetch  --profile tsubame --job-handle tsubame-123456 --dest run-1
ssh scitex-gate cancel --profile tsubame --job-handle tsubame-123456
ssh -L 18780:127.0.0.1:18780 scitex-gate tunnel           # do not add -N: the gate would not run
```

**The gate restricts what this key can do. Who can reach the tunnel at all is
decided by the Cloudflare Access policy, not by the gate.** Anyone who passes
Access and holds the private key gets exactly the verbs above. Keep the
Access policy as narrow as the key.

## Install checklist

- [ ] `gate.yaml` is `chmod 600`, owned by the gate user, with no unknown keys.
- [ ] `handle_dir`, `spec_dirs`, `fetch_dirs`, every `code_src` and the log
      directory are owned by the gate user and `chmod 700` (the gate refuses
      to start otherwise).
- [ ] `allow_stdin_spec` is absent or `false`, unless stdin specs are wanted
      on purpose.
- [ ] The gate key line has exactly `permitopen="127.0.0.1:18780"` and **no
      `permitlisten`**.
- [ ] Decide on remote forwards: either `sshd_config` has
      `AllowTcpForwarding local` (no key can open a remote `-R` listener), or
      the host owner has knowingly kept remote forwarding (see above).
- [ ] Port 18780 on the gate host serves **only** the gate/relay service.
      `ssh -N -L` reaches that port without running the gate, so whatever
      listens there is reachable by every holder of the gate key.
- [ ] The two rrsync keys have no `port-forwarding` and no `permitopen`.
- [ ] `SSH_ORIGINAL_COMMAND=help /home/USER/.venv/bin/scitex-hpc gate --config ~/.scitex/hpc/gate.yaml`
      exits 0; `ssh scitex-gate bash -i` exits 2 "refused".

## Audit log

The gate appends one JSON line per invocation to `log_path`. The file is
created with mode 0600 and tightened back to 0600 if its mode was loosened;
the gate never follows a symlink at that path. Each line holds the time, pid,
`SSH_CONNECTION`, the parsed verb and arguments (or, for a request that does
not parse, the first 200 characters of the raw command), the decision
(`allow`/`deny`) and its reason, the error class for a failed action, the
exit code and the duration. `push-code` adds its source, destination,
excludes and delete flag; `fetch` adds the `chgrp` group and whether it
completed. For stdin specs, only the byte count is logged, never the content.
File contents and credentials are never logged. If the log cannot be opened,
the gate refuses the request.

## Threat model and limits

- **In scope:** a holder of the key (an AI agent on another host) trying to
  get a shell, run other commands, read or write files outside the
  configured directories, use other profiles, or forward to other ports.
- **`submit` is real compute.** A stdin spec can run any program as a TSUBAME
  batch job under the profile's account and budget. That is why
  `allow_stdin_spec` is off by default: with it off, only specs that the gate
  host's owner placed in `spec_dirs` run. The gate does not rate-limit
  submissions; budget limits are the scheduler's and the profile's
  (`max_walltime_seconds`, `bundle`).
- **`push-code` sends whatever is in `code_src`.** Anyone holding the
  code-sync key decides that content, so pushed code is as trusted as that
  key. Symlinks pointing outside `code_src` are skipped, so a planted link
  cannot carry a reference to other gate-host files, but files inside
  `code_src` are sent as they are. With `code_delete: true`, files under
  `code_dst` that are not in `code_src` are deleted; keep `code_dst` a
  dedicated directory.
- **One shared handle namespace.** Every holder of the key can query, fetch
  or cancel any handle in `handle_dir`. Use separate keys with separate gate
  configs if agents must not touch each other's jobs.
- **`ssh -N -L ...` with the gate key** opens the permitted forward without
  running any command. sshd allows this because forwarding is a connection
  feature, not part of the session, so the gate neither logs it nor bounds it
  with `max_tunnel_seconds`. sshd's own log records it. Bound such sessions
  with sshd `ClientAliveInterval`/`ClientAliveCountMax` or the Access session
  duration, and keep port 18780 for the gate/relay service only.
- **Fetched results are untrusted data** written under `fetch_dirs`.
- Paths are checked after `realpath` but before use. The allowlisted
  directories must be writable only by the gate host's user (the startup
  check enforces this for the directories themselves), which also rules out
  symlink swaps between the check and the use.
- Do not let sshd `AcceptEnv` pass `SCITEX_*` variables. The `--config` in
  `command=` pins the policy file regardless.
