"""Pytest fixtures and rootdir marker for this package.

A conftest.py at tests/ is the canonical SciTeX convention
(audit-project PS208) — it pins the pytest rootdir and gives
downstream fixtures a home. It also keeps the suite on this
machine and away from the keys of the person who runs it.

subprocess coverage is configured in pyproject.toml via coverage.py's subprocess patch; test collection must not install .pth files or overwrite caller-owned coverage environment variables.
"""

from __future__ import annotations

import atexit
import ipaddress
import os
import re
import shutil
import site
import socket
import sys
import tempfile
from pathlib import Path

import pytest

_GUARD = Path(tempfile.mkdtemp(prefix="scitex-hpc-tests-"))
atexit.register(shutil.rmtree, _GUARD, ignore_errors=True)

# --- no test sees the keys of the person who runs it ------------------------
# pytest prints what it compares, so nothing key-like of the caller may be in the
# environment. An empty HOME hides ~/.ssh and every configuration kept below it.
# Tests set the made-up values they need.
_CALLERS_OWN = re.compile(
    r"API_?KEY|(^|_)KEYS?$|TOKEN|SECRET|PASSWORD|PASSWD|PASSPHRASE|CREDENTIAL|BEARER"
    r"|COOKIE|(^|_)(PASS|PAT|DSN)$|DATABASE_URL|ASKPASS|^SSH_A|^AWS_|^GNUPGHOME$"
    r"|^GIT_(SSH|CONFIG)|^RSYNC_RSH$|^(KUBECONFIG|NETRC|DOCKER_CONFIG|GH_CONFIG_DIR)$"
    r"|^XDG_\w+_HOME$|^(BASH_ENV|ENV)$|^SCITEX_DIR$|^SCITEX_HPC_",
    re.I,
)
for _name in [n for n in os.environ if _CALLERS_OWN.search(n)]:
    del os.environ[_name]
# Child interpreters keep finding packages installed with `pip install --user`.
os.environ["PYTHONUSERBASE"] = site.getuserbase()
os.environ["HOME"] = str(_GUARD / "home")
Path(os.environ["HOME"]).mkdir()

# --- no test reaches another machine ----------------------------------------
# First on PATH lies a stand-in for every program that opens a session elsewhere or
# talks to a scheduler. It notes the call and refuses; the test then fails and names
# the call. A test that wants an answer puts its own stand-in in front.
_REMOTE_PROGRAMS = tuple(
    "ssh scp sftp autossh mosh curl wget gh "
    "sbatch srun salloc squeue sacct sacctmgr scancel scontrol sinfo "
    "qsub qstat qdel qacct qrsh qalter".split()
)
_BIN = _GUARD / "bin"
_CALLS = _GUARD / "calls"
_REAL = {n: shutil.which(n) for n in (*_REMOTE_PROGRAMS, "rsync")}
# Every copy of them, not only the first on PATH: a test may name another one by its
# full path or by a PATH of its own.
_SYSTEM_DIRS = ["/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
_REAL_PATHS = {
    os.path.realpath(found)
    for folder in [*os.environ.get("PATH", os.defpath).split(os.pathsep), *_SYSTEM_DIRS]
    for n in _REAL
    if folder and (found := shutil.which(n, path=folder))
}

_REFUSE = f"""\
printf '%s\\n' "${{0##*/}} $*" >> "{_CALLS}"
echo "refused: a test called ${{0##*/}} $*" >&2
exit 255
"""
# `ssh -G HOST` and `ssh -O check HOST` ask this machine only: no configuration and no
# open connection of the caller is there to be found.
_SSH_LOCAL = """\
for arg; do third=$second; second=$last; last=$arg; done
[ "$second" = -G ] && { echo "hostname $last"; exit 0; }
[ "$third $second" = "-O check" ] && exit 255
"""
_BIN.mkdir()
for _name in _REMOTE_PROGRAMS:
    (_BIN / _name).write_text(
        "#!/bin/sh\n" + (_SSH_LOCAL if _name == "ssh" else "") + _REFUSE
    )
if _REAL["rsync"]:  # copies on this machine stay possible
    (_BIN / "rsync").write_text(
        "#!/bin/sh\nremote() {\n" + _REFUSE + "}\n"
        'for arg; do case $arg in [-/.]*) ;; *:*) remote "$@" ;; esac; done\n'
        f'exec "{_REAL["rsync"]}" "$@"\n'
    )
for _program in _BIN.iterdir():
    _program.chmod(0o755)
os.environ["PATH"] = f"{_BIN}{os.pathsep}{os.environ.get('PATH', os.defpath)}"
os.environ["GIT_ALLOW_PROTOCOL"] = "file"


def _is_this_machine(host) -> bool:
    if isinstance(host, bytes):
        host = host.decode()
    if host in (None, "", "localhost", socket.gethostname()):
        return True
    try:
        address = ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return False
    return address.is_loopback or address.is_unspecified


def _refuse_other_machines(event, args):
    """Audit hook: what this interpreter itself does, without any program."""
    if event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
        address = args[1]
        if not isinstance(address, tuple) or _is_this_machine(address[0]):
            return  # a Unix socket, or a connected one that was checked before
        what = f"{event} {address[0]}"
    elif event in ("socket.getaddrinfo", "socket.gethostbyname"):
        if _is_this_machine(args[0]):
            return
        what = f"{event} {args[0]}"
    elif event == "subprocess.Popen":
        # A real program called by its full path, or found on a PATH of the test.
        program, _, _, env = args
        program = os.fsdecode(program)
        path = (env if env is not None else os.environ).get("PATH")
        found = shutil.which(program, path=path)
        if not found or os.path.basename(program) == "rsync":
            return
        if os.path.realpath(found) not in _REAL_PATHS:
            return
        what = f"{event} {found}"
    else:
        return
    with open(_CALLS, "a", encoding="utf-8") as calls:
        calls.write(what + "\n")
    raise PermissionError(f"refused: a test reached for another machine: {what}")


sys.addaudithook(_refuse_other_machines)


@pytest.fixture(autouse=True)
def no_test_reaches_another_machine():
    """Fail the test that called a remote program or address without a stand-in."""
    yield _CALLS
    if _CALLS.exists():
        calls = _CALLS.read_text(encoding="utf-8").strip()
        _CALLS.unlink()
        pytest.fail(f"the test reached for another machine: {calls[:400]}")


@pytest.fixture
def ssh_finds_nobody(tmp_path):
    """An `ssh` of the test's own that answers like an unreachable machine."""
    folder = tmp_path / "ssh-finds-nobody"
    folder.mkdir()
    program = folder / "ssh"
    program.write_text(
        "#!/bin/sh\necho 'ssh: Could not resolve hostname' >&2\nexit 255\n"
    )
    program.chmod(0o755)
    before = os.environ["PATH"]
    os.environ["PATH"] = f"{folder}{os.pathsep}{before}"
    yield
    os.environ["PATH"] = before
