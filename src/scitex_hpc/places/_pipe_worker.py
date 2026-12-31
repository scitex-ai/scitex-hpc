"""Source sent with the job. It must run with just the system Python library."""

from __future__ import annotations

import os
import resource
import signal
import subprocess
import sys


def _end(*_):
    # Let subprocess.run reap the command even if the connection has gone.
    raise TimeoutError


def main():
    size, seconds, *argv = sys.argv[1:]
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    # Pipes are exempt. Refuse regular-file data writes by this filter as well.
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    os.environ.update(PATH="/usr/local/bin:/usr/bin:/bin", PYTHONDONTWRITEBYTECODE="1")
    signal.signal(signal.SIGALRM, _end)
    signal.setitimer(signal.ITIMER_REAL, float(seconds))
    stream = sys.stdout.buffer
    stream.write(b"STX-PIPE/1\n")
    stream.flush()
    # Do not hand an incomplete input to a command that might accept a short file.
    data = sys.stdin.buffer.read(int(size) + 1)
    if len(data) != int(size):
        return 2
    # The stderr stream might itself be a copy of the input. Return only its size.
    child = subprocess.run(argv, input=data, capture_output=True, check=False)
    output = child.stdout if child.returncode == 0 else b""
    stream.write(f"END {child.returncode} {len(output)} {len(child.stderr)}\n".encode())
    stream.write(output)
    stream.flush()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except TimeoutError:
        sys.exit(124)
