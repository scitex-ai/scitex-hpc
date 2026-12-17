"""Static analysis of a shell command line: which HPC sites does it touch, and how?

Pure string work, no subprocesses: the caller supplies ``resolve`` (alias ->
HostName) so tests and the hook control every side effect. The analysis is
deliberately conservative: when a line cannot be tokenised, ``Analysis.unsure``
is set and the hook asks a human instead of guessing.
"""

from __future__ import annotations

import hashlib
import os
import re
import shlex
from dataclasses import dataclass, field
from typing import Callable, Optional

__all__ = [
    "Analysis",
    "Connection",
    "SchedulerCall",
    "TRIGGER_RE",
    "analyze",
    "classify_remote",
]

#: Quick pre-filter: a command without any of these words cannot touch a site.
TRIGGER_RE = re.compile(
    r"(?<![\w.-])(ssh|scp|sftp|rsync|autossh|mosh|qsub|qstat|qdel|qrsh|qacct|qrstat|"
    r"qalter|qhold|qrls|sbatch|squeue|sacct|sstat|scancel|srun|salloc|scontrol|sinfo)"
    r"(?![\w-])"
)

CONNECT_TOOLS = {"ssh", "scp", "sftp", "rsync", "autossh", "mosh"}
SUBMIT_CMDS = {"qsub", "qrsh", "sbatch", "salloc", "srun"}
STATUS_CMDS = {"qstat", "qrstat", "qacct", "squeue", "sacct", "sstat"}
NODE_STATUS_CMDS = {"sinfo"}
OTHER_SCHED_CMDS = {"qdel", "qalter", "qhold", "qrls", "scancel", "scontrol"}
SCHED_CMDS = SUBMIT_CMDS | STATUS_CMDS | NODE_STATUS_CMDS | OTHER_SCHED_CMDS

AGENT_CMDS = {
    "claude",
    "codex",
    "aider",
    "opencode",
    "hermes",
    "gemini",
    "cursor-agent",
    "goose",
    "openhands",
    "sac",
    "scitex-agent-container",
}
RESIDENT_CMDS = {"nohup", "setsid", "daemonize", "disown"}
IDE_CMDS = {
    "code-server",
    "jupyter",
    "jupyter-lab",
    "jupyter-notebook",
    "code",
    "vscode-server",
}
CRON_CMDS = {"crontab"}

# ssh options that take an argument (OpenSSH 9).
_SSH_ARG_OPTS = set("BbcDEeFIiJLlmOoPpQRSWw")
_SCP_ARG_OPTS = set("cDFiJlLoPSX")
_SFTP_ARG_OPTS = set("BbcDFiJlLoPRSs")
_WRAPPERS = {
    "sudo",
    "nohup",
    "time",
    "nice",
    "env",
    "command",
    "exec",
    "timeout",
    "stdbuf",
    "rtk",
    "builtin",
    "setsid",
    "ionice",
    "chrt",
    "flock",
}
_SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
_OPS = {";", "&&", "||", "|", "&", "|&", "(", ")", ";;", "!", "{", "}"}
_REDIRECT_RE = re.compile(r"^\d*(>>?|<<?<?|>&|<&|&>>?)$")
_REMOTE_PATH_RE = re.compile(r"^(?:[^@/:\s]+@)?(\[[^\]]+\]|[A-Za-z0-9._-]+):(?!//)")


@dataclass
class SchedulerCall:
    command: str  # basename, e.g. "qsub"
    argv: list
    category: str  # submit | status | node-status | scheduler

    @property
    def poll_key(self) -> Optional[str]:
        if self.category == "status":
            return "job-status"
        if self.category == "node-status":
            return "node-status"
        if self.command == "scontrol" and len(self.argv) > 1 and self.argv[1] == "show":
            return "job-status"
        return None

    @property
    def is_submit(self) -> bool:
        if self.category != "submit":
            return False
        if self.command == "srun" and any(
            a == "--jobid" or a.startswith("--jobid=") for a in self.argv
        ):
            return False  # a step inside an existing allocation, not a new job
        return True

    def fingerprint(self) -> str:
        """Stable identity of 'the same submission', ignoring per-attempt names.

        Job names (``-N``, ``-J``, ``--job-name``) and the Grid Engine directive
        prefix (``-C``) change on every attempt, so a retry under a fresh name is
        still the same submission.
        """
        kept, skip = [], False
        for arg in self.argv:
            if skip:
                skip = False
                continue
            if arg in ("-N", "-C", "-J", "--job-name"):
                skip = True
                continue
            if arg.startswith("--job-name="):
                continue
            kept.append(arg)
        return hashlib.sha256("\0".join(kept).encode()).hexdigest()[:16]


@dataclass
class Connection:
    tool: str  # ssh | scp | sftp | rsync | autossh | mosh
    destination: str  # host part as written (alias or hostname)
    ssh_options: list = field(default_factory=list)  # passed to `ssh -G` / `-O check`
    remote_command: Optional[str] = None
    control_only: bool = False  # ssh -O <ctl>: talks to a master, opens nothing
    via_jump: bool = False


@dataclass
class Analysis:
    connections: list = field(default_factory=list)
    # (connection index or None for local, SchedulerCall)
    scheduler_calls: list = field(default_factory=list)
    # (connection index or None, category) for login-node-forbidden activity
    forbidden: list = field(default_factory=list)
    approve_invocations: int = 0
    unsure: Optional[str] = None


def _host_of(destination: str) -> str:
    dest = destination
    if dest.startswith("ssh://"):
        dest = dest[len("ssh://") :]
        dest = dest.split("/", 1)[0]
        if dest.rsplit(":", 1)[-1].isdigit():
            dest = dest.rsplit(":", 1)[0]
    if "@" in dest:
        dest = dest.rsplit("@", 1)[1]
    return dest.strip("[]")


def _tokens(command: str) -> list:
    lexer = shlex.shlex(
        command.replace("\n", " ; "), posix=True, punctuation_chars=";&|()<>"
    )
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


_SUBSTITUTION_RES = (
    re.compile(r"\$\(([^()]*)\)"),
    re.compile(r"`([^`]*)`"),
    re.compile(r"<\(([^()]*)\)"),
)


def _substitutions(command: str) -> tuple:
    """(inner commands, the command with each substitution blanked out)."""
    found = []
    for pattern in _SUBSTITUTION_RES:
        found += pattern.findall(command)
        command = pattern.sub(" __SUBST__ ", command)
    return found, command


def _simple_commands(tokens: list) -> list:
    commands, current, skip_next = [], [], False
    for tok in tokens:
        if skip_next:
            skip_next = False
            continue
        if tok in _OPS:
            if current:
                commands.append(current)
            current = []
            continue
        if _REDIRECT_RE.match(tok):
            skip_next = True
            continue
        current.append(tok)
    if current:
        commands.append(current)
    return commands


def _strip_wrappers(argv: list) -> list:
    argv = list(argv)
    while argv:
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", argv[0]):
            argv.pop(0)
            continue
        head = os.path.basename(argv[0])
        if head not in _WRAPPERS:
            break
        argv.pop(0)
        if head == "rtk" and argv and argv[0] == "proxy":
            argv.pop(0)
        elif head in (
            "timeout",
            "nice",
            "ionice",
            "chrt",
            "stdbuf",
            "sudo",
            "env",
            "flock",
        ):
            takes_value = {
                "timeout": {"-s", "--signal", "-k", "--kill-after"},
                "nice": {"-n", "--adjustment"},
                "ionice": {"-c", "-n", "-p"},
                "sudo": {"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-U"},
                "env": {"-u", "-C", "-S"},
                "stdbuf": {"-i", "-o", "-e"},
                "chrt": set(),
                "flock": {"-w", "-E", "--timeout", "--conflict-exit-code"},
            }[head]
            while argv and (
                argv[0].startswith("-")
                or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", argv[0])
            ):
                opt = argv.pop(0)
                if opt in takes_value and argv:
                    argv.pop(0)
            if head == "timeout" and argv:
                argv.pop(0)  # the duration
            if head in ("chrt", "flock") and argv:
                argv.pop(0)  # priority / lock file
    return argv


def _parse_ssh(argv: list, tool: str) -> tuple:
    """Return (destination, options, remote_command, control_only, jumps)."""
    opts, jumps, control_only, i = [], [], False, 1
    while i < len(argv):
        tok = argv[i]
        if tok == "--":
            i += 1
            break
        if not tok.startswith("-") or tok == "-":
            break
        j = 1
        while j < len(tok):
            letter = tok[j]
            if letter in _SSH_ARG_OPTS:
                value = tok[j + 1 :]
                if not value and i + 1 < len(argv):
                    i += 1
                    value = argv[i]
                opts += ["-" + letter, value]
                if letter == "O":
                    control_only = True
                if letter == "J":
                    jumps += [h for h in value.split(",") if h]
                if letter == "o" and value.lower().replace(" ", "").startswith(
                    "proxyjump="
                ):
                    jumps += [
                        h
                        for h in value.split("=", 1)[1].split(",")
                        if h and h != "none"
                    ]
                break
            opts.append("-" + letter)
            j += 1
        i += 1
    if i >= len(argv):
        return None, opts, None, control_only, jumps
    destination = argv[i]
    rest = argv[i + 1 :]
    # ssh itself joins the remaining words with spaces; the remote shell re-parses.
    remote = " ".join(rest) if rest else None
    return destination, opts, remote, control_only, jumps


def _remote_hosts(argv: list, arg_opts: set) -> list:
    hosts, i = [], 1
    while i < len(argv):
        tok = argv[i]
        if tok.startswith("-") and len(tok) > 1 and not tok.startswith("--"):
            if tok[-1] in arg_opts and len(tok) == 2:
                i += 2
                continue
            i += 1
            continue
        if tok.startswith("--"):
            if tok in ("--rsh", "--rsync-path") or tok == "-e":
                i += 2
                continue
            i += 1
            continue
        if (
            tok.startswith("rsync://")
            or tok.startswith("scp://")
            or tok.startswith("sftp://")
        ):
            hosts.append(_host_of(tok.split("://", 1)[1].split("/", 1)[0]))
        else:
            m = _REMOTE_PATH_RE.match(tok)
            if m:
                hosts.append(_host_of(m.group(0)[:-1]))
        i += 1
    return hosts


def _rsync_hosts(argv: list) -> list:
    hosts, i = [], 1
    while i < len(argv):
        tok = argv[i]
        if tok in (
            "-e",
            "--rsh",
            "--rsync-path",
            "--files-from",
            "--exclude-from",
            "--include-from",
            "--password-file",
            "-f",
            "--filter",
        ):
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        if tok.startswith("rsync://"):
            hosts.append(_host_of(tok[len("rsync://") :].split("/", 1)[0]))
        else:
            m = _REMOTE_PATH_RE.match(tok)
            if m:
                hosts.append(_host_of(m.group(0)[:-1]))
        i += 1
    return hosts


def _resident_wrapper(raw: list) -> Optional[str]:
    """``nohup`` / ``setsid`` in front of a command detach it from the session."""
    for word in raw:
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", word):
            continue
        head = os.path.basename(word)
        if head in RESIDENT_CMDS:
            return "resident_or_auto_restart"
        if head not in _WRAPPERS:
            return None
    return None


def classify_remote(argv: list) -> Optional[str]:
    """Login-node-forbidden category of one remote simple command, if any."""
    if not argv:
        return None
    head = os.path.basename(argv[0])
    if head in AGENT_CMDS:
        return "ai_agent"
    if head in RESIDENT_CMDS:
        return "resident_or_auto_restart"
    if head == "screen" and any(a.startswith("-d") or a == "-dm" for a in argv[1:]):
        return "resident_or_auto_restart"
    if (
        head == "tmux"
        and any(a in ("new", "new-session") for a in argv[1:])
        and "-d" in argv
    ):
        return "resident_or_auto_restart"
    if head in IDE_CMDS:
        return "ide_server"
    if head in CRON_CMDS:
        return "cron"
    if head in ("make", "ninja", "cmake") and any(
        a.startswith("-j") or a == "--parallel" for a in argv[1:]
    ):
        return "parallel_build"
    if head.startswith("python") and "-m" in argv and "http.server" in argv:
        return "tcp_server"
    if head in ("nc", "ncat", "socat") and any(
        a in ("-l", "-lk", "-lp") or a.startswith("TCP-LISTEN") for a in argv[1:]
    ):
        return "tcp_server"
    return None


def analyze(
    command: str,
    *,
    _depth: int = 0,
    _context: Optional[int] = None,
    _result: Optional[Analysis] = None,
) -> Analysis:
    """Find every connection, remote scheduler call and forbidden launch.

    ``_context`` is the index of the connection whose remote side we are
    inside (None = the local machine).
    """
    result = _result if _result is not None else Analysis()
    if _depth > 6:
        result.unsure = "command nesting is too deep to analyse"
        return result
    inners, command = _substitutions(command)
    for inner in inners:
        analyze(inner, _depth=_depth + 1, _context=_context, _result=result)
    try:
        tokens = _tokens(command)
    except ValueError as exc:  # unbalanced quotes
        result.unsure = f"cannot tokenise the command ({exc})"
        return result
    for raw in _simple_commands(tokens):
        argv = _strip_wrappers(raw)
        if not argv:
            continue
        head = os.path.basename(argv[0])
        if (
            head in _SHELLS
            and len(argv) >= 3
            and any(a.startswith("-") and "c" in a for a in argv[1:-1])
        ):
            script_index = next(
                (
                    k + 1
                    for k, a in enumerate(argv[1:], start=1)
                    if a.startswith("-") and "c" in a
                ),
                None,
            )
            if script_index is not None and script_index < len(argv):
                analyze(
                    argv[script_index],
                    _depth=_depth + 1,
                    _context=_context,
                    _result=result,
                )
            continue
        if head == "eval" and len(argv) > 1:
            analyze(
                " ".join(argv[1:]), _depth=_depth + 1, _context=_context, _result=result
            )
            continue
        if head == "scitex-hpc" and "approve" in argv[1:2] + argv[1:3]:
            result.approve_invocations += 1
        if head.startswith("python") and "scitex_hpc" in argv and "approve" in argv:
            result.approve_invocations += 1
        if _context is not None:
            category = classify_remote(argv) or _resident_wrapper(raw)
            if category:
                result.forbidden.append((_context, category))
            if head in CONNECT_TOOLS:
                result.forbidden.append((_context, "ssh_out"))
                continue
        if head in ("ssh", "autossh", "mosh"):
            dest, opts, remote, control_only, jumps = _parse_ssh(argv, head)
            for jump in jumps:
                result.connections.append(
                    Connection(head, _host_of(jump), [], None, False, True)
                )
            if dest is None:
                continue
            result.connections.append(
                Connection(head, _host_of(dest), opts, remote, control_only)
            )
            index = len(result.connections) - 1
            if remote:
                analyze(remote, _depth=_depth + 1, _context=index, _result=result)
            continue
        if head == "scp":
            for host in _remote_hosts(argv, _SCP_ARG_OPTS):
                result.connections.append(Connection("scp", host))
            continue
        if head == "sftp":
            dest, opts, _, _, _ = _parse_ssh(argv, "sftp")
            if dest:
                result.connections.append(
                    Connection("sftp", _host_of(dest.split(":", 1)[0]))
                )
            continue
        if head == "rsync":
            for host in _rsync_hosts(argv):
                result.connections.append(Connection("rsync", host))
            continue
        if head in SCHED_CMDS:
            if head in SUBMIT_CMDS:
                category = "submit"
            elif head in STATUS_CMDS:
                category = "status"
            elif head in NODE_STATUS_CMDS:
                category = "node-status"
            else:
                category = "scheduler"
            result.scheduler_calls.append(
                (_context, SchedulerCall(head, argv, category))
            )
    return result


def approval_hits(call: SchedulerCall, triggers: list) -> list:
    """The approval triggers (policy entries) that ``call`` sets off."""
    hits = []
    for trigger in triggers:
        commands = trigger.get("commands") or []
        if commands and call.command not in commands:
            continue
        option = trigger.get("option")
        if not option:
            continue
        values = [str(v) for v in trigger.get("values") or []]
        excepted = [str(v) for v in trigger.get("except_values") or []]
        argv = call.argv
        for k, arg in enumerate(argv[1:], start=1):
            value = None
            if arg == option:
                value = argv[k + 1] if k + 1 < len(argv) else ""
            elif option.startswith("--") and arg.startswith(option + "="):
                value = arg.split("=", 1)[1]
            else:
                continue
            if values and value not in values:
                continue
            if excepted and value in excepted:
                continue
            hits.append(f"{option} {value}".strip() if (values or excepted) else option)
            break
    return hits


Resolver = Callable[[Connection], Optional[str]]
