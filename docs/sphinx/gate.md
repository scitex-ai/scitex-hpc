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
| `submit --profile P --spec -` | The same, with the JSON read from stdin (at most 64 KiB) and validated against the `BatchRequest` schema. Needs `allow_stdin_spec: true`. |
| `status --profile P --job-handle H` | Queries the scheduler for the stored handle `H`. Prints the normalized state as JSON. |
| `fetch --profile P --job-handle H [--dest D]` | rsyncs the job's working directory (recorded at submit) into `D` under a `fetch_dirs` entry. The default `D` is `<first fetch_dir>/<H>`. It skips symlinks that point outside the tree and never deletes anything. |
| `cancel --profile P --job-handle H` | Requests cancellation of that one job. |
| `tunnel` | Keeps the session open for the one forward that sshd permits (`tunnel_port`), with a heartbeat on stderr. It returns when the client goes away or after `max_tunnel_seconds`. |
| `help` | Lists the verbs and the allowed profiles. |

Exit codes: `0` means done. `1` means an allowed action failed (for example,
the scheduler refused it). `2` means the gate refused the request.

The gate refuses, with exit code 2 and a message on stderr:

- an empty command (an interactive login attempt);
- any other verb, option or extra argument;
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
directory. If the file is missing, unreadable, invalid, group/world-writable
or owned by another user, or if it has an unknown key, the gate refuses every
request. It fails closed.

```yaml
# ~/.scitex/hpc/gate.yaml   (chmod 600)
allowed_profiles: [tsubame]            # names from profiles: in the HPC config
hpc_config: ~/.scitex/hpc/config.yaml  # optional; this is the default
handle_dir: ~/.scitex/hpc/gate/handles # submit writes handles here (created 0700)
spec_dirs: [~/.scitex/hpc/gate/specs]  # --spec files must resolve under these
fetch_dirs: [~/.scitex/hpc/gate/results]  # fetch --dest must resolve under these; omit to disable fetch
allow_stdin_spec: true                 # 'submit --spec -'; default false (see threat model)
tunnel_port: 18780                     # must match permitopen in authorized_keys
max_tunnel_seconds: 3600               # one 'tunnel' session lasts at most this long
tunnel_heartbeat_seconds: 30
log_path: ~/.scitex/hpc/gate/gate.log  # JSON lines, created 0600
```

The gate reads profiles only from `hpc_config`, or from
`$SCITEX_DIR/hpc/config.yaml` when `hpc_config` is not set. It ignores
`SCITEX_HPC_CONFIG`, so the whole policy lives in one file.

## 2. Add the key to `authorized_keys`

Put this on one line. Use the absolute path of the installed `scitex-hpc`,
because sshd's non-interactive `PATH` may not include your virtualenv:

```text
restrict,port-forwarding,command="/home/USER/.venv/bin/scitex-hpc gate --config /home/USER/.scitex/hpc/gate.yaml",from="127.0.0.1,::1",permitopen="127.0.0.1:18780" ssh-ed25519 AAAA... agent@host
```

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

Clients connect through the tunnel, for example with
`ProxyCommand cloudflared access ssh --hostname <gate-hostname>`, and then run:

```bash
ssh gate help
ssh gate submit --profile tsubame --spec - < job.json   # prints {"job_handle": "tsubame-123456", ...}
ssh gate status --profile tsubame --job-handle tsubame-123456
ssh gate fetch  --profile tsubame --job-handle tsubame-123456 --dest run-1
ssh gate cancel --profile tsubame --job-handle tsubame-123456
ssh -L 18780:127.0.0.1:18780 gate tunnel                 # do not add -N: the gate would not run
```

**The gate restricts what this key can do. Who can reach the tunnel at all is
decided by the Cloudflare Access policy, not by the gate.** Anyone who passes
Access and holds the private key gets exactly the verbs above. Keep the
Access policy as narrow as the key.

## Audit log

The gate appends one JSON line per invocation to `log_path`. The file is
created with mode 0600 and tightened back to 0600 if its mode was loosened;
the gate never follows a symlink at that path. Each line holds the time, pid,
`SSH_CONNECTION`, the parsed verb and arguments (or, for a request that does
not parse, the first 200 characters of the raw command), the decision
(`allow`/`deny`) and its reason, the error class for a failed action, the
exit code and the duration. For stdin specs, only the byte count is logged,
never the content. File contents and credentials are never logged. If the log
cannot be opened, the gate refuses the request.

## Threat model and limits

- **In scope:** a holder of the key (an AI agent on another host) trying to
  get a shell, run other commands, read or write files outside the
  configured directories, use other profiles, or forward to other ports.
- **`submit` is real compute.** A stdin spec can run any program as a TSUBAME
  batch job under the profile's account and budget. That is the purpose of
  the gate. Set `allow_stdin_spec: false` to allow only specs that the gate
  host's owner placed in `spec_dirs`. The gate does not rate-limit
  submissions; budget limits are the scheduler's and the profile's
  (`max_walltime_seconds`, `bundle`).
- **One shared handle namespace.** Every holder of the key can query, fetch
  or cancel any handle in `handle_dir`. Use separate keys with separate gate
  configs if agents must not touch each other's jobs.
- **`ssh -N -L ...` with this key** opens the permitted forward without
  running any command. sshd allows this because forwarding is a connection
  feature, not part of the session, so the gate neither logs it nor bounds it
  with `max_tunnel_seconds`. sshd's own log records it. Bound such sessions
  with sshd `ClientAliveInterval`/`ClientAliveCountMax` or the Access session
  duration.
- **Fetched results are untrusted data** written under `fetch_dirs`.
- Paths are checked after `realpath` but before use. The allowlisted
  directories must be writable only by the gate host's user, which also
  rules out symlink swaps between the check and the use.
- Do not let sshd `AcceptEnv` pass `SCITEX_*` variables. The `--config` in
  `command=` pins the policy file regardless.
