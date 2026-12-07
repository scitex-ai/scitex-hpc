"""Append-only JSON-lines audit log, created 0600 and never followed through a symlink."""

from __future__ import annotations

import json
import os
from pathlib import Path


def open_audit_log(path: Path) -> int:
    """Open ``path`` for appending; create parents 0700 and the file 0600.

    Raises ``OSError`` when the log cannot be opened; the caller refuses the
    request (no audit trail, no action).
    """
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
    except OSError:
        os.close(fd)
        raise
    return fd


def write_audit_record(fd: int, record: dict) -> None:
    """Write one JSON line with a single ``write`` (atomic for O_APPEND)."""
    line = json.dumps(record, sort_keys=True, ensure_ascii=True, default=str) + "\n"
    os.write(fd, line.encode("ascii"))
