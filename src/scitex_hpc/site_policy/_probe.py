"""Local, connection-free probes: where am I, am I an agent, is a master open?"""

from __future__ import annotations

import fnmatch
import os
import socket
import subprocess
from typing import Optional

from ._registry import SitePolicy

__all__ = [
    "agent_detected",
    "local_site",
    "master_alive",
    "resolve_hostname",
    "shared_connection_options",
]

#: Environment variables that mark the caller as an AI agent.
AGENT_ENV = (
    "SCITEX_HPC_AGENT",
    "CLAUDECODE",
    "CLAUDE_CODE_ENTRYPOINT",
    "CODEX_SANDBOX",
    "CODEX_MANAGED_BY_NPM",
    "SCITEX_CARDS_AGENT_ID",
)

_SSH_KEEP_OPTS = {"-F", "-o", "-S", "-p", "-l", "-J", "-i"}


def agent_detected() -> bool:
    return any(os.environ.get(v) for v in AGENT_ENV)


def local_site(policies: list) -> Optional[SitePolicy]:
    """The site whose login node this machine is, if any.

    ``SCITEX_HPC_LOCAL_SITE`` declares it explicitly; otherwise the local
    hostname and FQDN are matched against each site's hostnames.
    """
    declared = os.environ.get("SCITEX_HPC_LOCAL_SITE")
    if declared:
        for policy in policies:
            if policy.site == declared:
                return policy
    names = {socket.gethostname().lower()}
    try:
        names.add(socket.getfqdn().lower())
    except Exception:  # pragma: no cover
        pass
    for policy in policies:
        if any(
            fnmatch.fnmatchcase(n, p.lower()) for n in names for p in policy.hostnames
        ):
            return policy
    return None


def probe_options(options: list) -> list:
    """Keep only the ssh options that change which host/socket is meant."""
    kept, i = [], 0
    while i < len(options):
        opt = options[i]
        if opt in _SSH_KEEP_OPTS and i + 1 < len(options):
            kept += [opt, options[i + 1]]
            i += 2
            continue
        takes_arg = len(opt) == 2 and opt[1] in "BbcDEeILmOQRWw"
        i += 2 if (takes_arg and i + 1 < len(options)) else 1
    return kept


def resolve_hostname(
    destination: str, options: Optional[list] = None, timeout: float = 2.0
) -> Optional[str]:
    """HostName that ``ssh -G`` resolves ``destination`` to (local parse only)."""
    try:
        out = subprocess.run(
            ["ssh", *probe_options(options or []), "-G", destination],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    for line in out.stdout.splitlines():
        if line.startswith("hostname "):
            return line.split(" ", 1)[1].strip()
    return None


def master_alive(
    destination: str, options: Optional[list] = None, timeout: float = 2.0
) -> bool:
    """True when a live ControlMaster already serves ``destination``.

    ``ssh -O check`` only talks to the local control socket, so it opens no
    connection to the site. Anything else (no socket, dead master, ssh
    missing) means the next ssh would be a NEW connection.
    """
    try:
        out = subprocess.run(
            ["ssh", *probe_options(options or []), "-O", "check", destination],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return out.returncode == 0


def shared_connection_options(destination: str, timeout: float = 15.0) -> list:
    """ssh options that send a command over an already open shared connection.

    Empty when there is none, or when it does not answer: a master whose
    network line is gone still says "running" to ``ssh -O check``, and a
    command sent over it hangs. So one ``true`` has to come back first.

    ``ProxyCommand=false`` keeps the promise "no new login": if the master
    disappears in between, ssh fails instead of quietly connecting anew.
    """
    if not master_alive(destination):
        return []
    try:
        config = subprocess.run(
            ["ssh", "-G", destination], capture_output=True, text=True, timeout=2.0
        )
        path = next(
            line.split(" ", 1)[1].strip()
            for line in config.stdout.splitlines()
            if line.lower().startswith("controlpath ")
        )
        options = ["-o", "ControlMaster=no", "-o", f"ControlPath={path}"]
        options += ["-o", "ProxyCommand=false"]
        answer = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", *options, destination, "true"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
        )
    except (OSError, StopIteration, subprocess.SubprocessError):
        return []
    return options if answer.returncode == 0 else []
