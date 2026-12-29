"""One Slurm task. Exchange bytes only after the worker signals readiness."""

from __future__ import annotations

import os
import select
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field

from ._choose import Choice


@dataclass(frozen=True)
class PipeResult:
    choice: Choice
    exit_code: int
    output: bytes = field(repr=False)
    error_tail: bytes


class PipeError(RuntimeError):
    """The command failed, or the returned bytes could not be verified."""

    def __init__(self, message, choice, exit_code=None, error_tail=b""):
        super().__init__(message)
        self.choice = choice
        self.exit_code = exit_code
        self.error_tail = error_tail


def _result(choice, reply):
    newline = reply.find(b"\n", 0, 81)
    fields = reply[:newline].split() if newline >= 0 else []
    if len(fields) != 4 or fields[0] != b"END":
        raise PipeError("missing job header", choice)
    try:
        code, length, nerr = map(int, fields[1:])
    except ValueError:
        raise PipeError("invalid job header", choice) from None
    if length != len(reply) - newline - 1 or nerr < 0:
        raise PipeError("incomplete or invalid job output", choice)
    tail = f"{nerr} bytes of stderr withheld".encode() if nerr else b""
    if code:
        raise PipeError(f"command exited with status {code}", choice, code, tail)
    return PipeResult(choice, 0, reply[newline + 1 :], tail)


# Arm in a fresh single-threaded interpreter, never a preexec_fn in a threaded
# caller. Slurm's --quit-on-interrupt cancels the allocation on the first INT.
# Check for death before prctl as well. The flag survives the exec of srun.
_WATCH_PARENT = """
import ctypes, os, signal, sys
PR_SET_PDEATHSIG = 1
if ctypes.CDLL(None).prctl(PR_SET_PDEATHSIG, signal.SIGINT, 0, 0, 0):
    sys.exit(125)
if os.getppid() != int(sys.argv[1]):
    sys.exit(125)
os.execvp(sys.argv[2], sys.argv[2:])
"""


def _start(argv):
    if not sys.platform.startswith("linux"):
        raise RuntimeError("places.pipe needs Linux for caller-death cancellation")
    return subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-B",
            "-S",
            "-c",
            _WATCH_PARENT,
            str(os.getpid()),
            *argv,
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        bufsize=0,
    )


def _withdraw(job):
    if job.poll() is None:
        job.send_signal(signal.SIGINT)
        try:
            job.wait(timeout=1)
        except subprocess.TimeoutExpired:
            job.kill()
            job.wait()


def _started(job, deadline, choice):
    # Use unbuffered reads here so communicate() receives the entire next frame.
    remaining = b"STX-PIPE/1\n"
    while remaining:
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([job.stdout], [], [], left)[0]:
            raise TimeoutError("no free machine before wait_s")
        prefix = job.stdout.read(len(remaining))
        if not prefix:
            raise PipeError("no free machine or job could not start", choice)
        if not remaining.startswith(prefix):
            raise PipeError("invalid job start", choice)
        remaining = remaining[len(prefix) :]


def transfer(choice, argv, data, deadline, run_s):
    """Send nothing before START. Reap the launcher on every exit path."""
    with _start(argv) as job:
        try:
            _started(job, deadline, choice)
            reply, _ = job.communicate(data, timeout=run_s)
            if job.returncode == 124:
                raise TimeoutError("command exceeded run_s")
            if job.returncode:
                raise PipeError("job connection failed", choice, job.returncode)
            return _result(choice, reply)
        except subprocess.TimeoutExpired:
            # TimeoutExpired retains its partial stdout. Keep it out of the error.
            pass
        finally:
            _withdraw(job)
    raise TimeoutError("command exceeded run_s")
