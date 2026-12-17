"""Host-wide usage ledger: one JSON-lines file per site, guarded by flock.

Every process and agent of this user on this host shares
``$SCITEX_DIR/hpc/ledger/<site>.jsonl`` (``SCITEX_HPC_LEDGER_DIR`` overrides
the directory). Check-and-record happens under one exclusive lock, so two
processes racing for the last allowed slot cannot both get it.
"""

from __future__ import annotations

import errno
import fcntl
import getpass
import json
import os
import socket
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

__all__ = ["Ledger", "LedgerBusy", "actor", "ledger_dir"]

#: Entries older than this are dropped when the file is compacted.
KEEP_S = 48 * 3600
#: Compact once the file grows past this size.
COMPACT_BYTES = 256 * 1024


class LedgerBusy(RuntimeError):
    """The ledger lock could not be taken in time; treat as 'cannot verify'."""


def ledger_dir() -> Path:
    explicit = os.environ.get("SCITEX_HPC_LEDGER_DIR")
    if explicit:
        return Path(explicit)
    root = Path(os.environ.get("SCITEX_DIR", str(Path.home() / ".scitex")))
    return root / "hpc" / "ledger"


def actor() -> str:
    """Who is acting: SCITEX_HPC_ACTOR, else the agent id, else user@host."""
    for var in ("SCITEX_HPC_ACTOR", "SCITEX_CARDS_AGENT_ID"):
        if os.environ.get(var):
            return os.environ[var]
    try:
        user = getpass.getuser()
    except Exception:  # pragma: no cover - no passwd entry
        user = str(os.getuid())
    return f"{user}@{socket.gethostname()}"


class Ledger:
    def __init__(self, site: str, directory: Path | None = None):
        self.site = site
        self.directory = Path(directory) if directory else ledger_dir()
        self.path = self.directory / f"{site}.jsonl"
        self.lock_path = self.directory / f"{site}.lock"

    def _ensure_dir(self) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.directory, 0o700)
        except OSError:
            pass

    @contextmanager
    def locked(self, timeout_s: float = 5.0) -> Iterator["Ledger"]:
        """Hold the site's exclusive lock; raise LedgerBusy after ``timeout_s``."""
        self._ensure_dir()
        fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            deadline = time.monotonic() + timeout_s
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EAGAIN, errno.EACCES):
                        raise
                    if time.monotonic() >= deadline:
                        raise LedgerBusy(
                            f"ledger {self.lock_path} is locked by another process"
                        ) from exc
                    time.sleep(0.01)
            try:
                yield self
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    def events(self, since: float | None = None) -> list[dict]:
        """Parsed entries (oldest first); unreadable lines are skipped."""
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        out = []
        for line in raw.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict) or not isinstance(
                event.get("t"), (int, float)
            ):
                continue
            if since is not None and event["t"] < since:
                continue
            out.append(event)
        return out

    def append(self, events: list[dict]) -> None:
        """Append entries. Call while holding :meth:`locked`."""
        if not events:
            return
        self._ensure_dir()
        data = "".join(json.dumps(e, sort_keys=True) + "\n" for e in events)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, data.encode("utf-8"))
        finally:
            os.close(fd)
        self._maybe_compact()

    def _maybe_compact(self) -> None:
        try:
            if self.path.stat().st_size < COMPACT_BYTES:
                return
        except FileNotFoundError:
            return
        keep = self.events(since=time.time() - KEEP_S)
        tmp = self.path.with_suffix(".jsonl.tmp")
        tmp.write_text(
            "".join(json.dumps(e, sort_keys=True) + "\n" for e in keep),
            encoding="utf-8",
        )
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)


@contextmanager
def scheduler_lock(site: str, timeout_s: float = 300.0) -> Iterator[None]:
    """Serialise scheduler operations for ``site`` across processes on this host.

    Separate from the ledger lock, which is only held for bookkeeping.
    """
    directory = ledger_dir()
    directory.mkdir(parents=True, exist_ok=True)
    fd = os.open(directory / f"{site}.scheduler.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EAGAIN, errno.EACCES):
                    raise
                if time.monotonic() >= deadline:
                    raise LedgerBusy(
                        f"another scheduler operation for {site} is still running"
                    ) from exc
                time.sleep(0.05)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
