"""The shared ledger under real concurrency: separate OS processes, real flock."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import time

from scitex_hpc.site_policy import Intent, Ledger, LedgerBusy, _ledger, acquire

from .conftest import raised, write_policy

_WORKER = textwrap.dedent(
    """
    import os, sys, time
    from scitex_hpc.site_policy import Intent, acquire
    go, attempts = sys.argv[1], int(sys.argv[2])
    while not os.path.exists(go):
        time.sleep(0.001)
    allowed = 0
    for _ in range(attempts):
        if acquire(Intent("tsubame4", new_connections=1, purpose="race")).allowed:
            allowed += 1
    print(allowed)
    """
)

_HOLDER = textwrap.dedent(
    """
    import sys, time
    from scitex_hpc.site_policy import Ledger
    with Ledger("tsubame4").locked():
        print("locked", flush=True)
        time.sleep(float(sys.argv[1]))
    """
)


def _spawn(script, *args):
    return subprocess.Popen(
        [sys.executable, "-c", script, *map(str, args)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=dict(os.environ),
    )


def test_two_processes_racing_never_exceed_the_hourly_limit(tmp_path, isolated_state):
    # Arrange: a tightened limit of 10 and two processes wanting 10 each
    write_policy(
        isolated_state / "hpc" / "policies",
        "tsubame4",
        "rules:\n  ssh_new_connections_per_hour: 10\n",
    )
    go = tmp_path / "go"
    workers = [_spawn(_WORKER, go, 10) for _ in range(2)]
    time.sleep(0.5)
    # Act
    go.write_text("")
    outputs = [w.communicate(timeout=60) for w in workers]
    # Assert
    allowed = sum(int(out.strip()) for out, _ in outputs)
    recorded = [e for e in Ledger("tsubame4").events() if e["kind"] == "ssh"]
    assert allowed == 10 and len(recorded) == 10


def test_every_attempt_is_recorded_once(tmp_path, isolated_state):
    # Arrange
    write_policy(
        isolated_state / "hpc" / "policies",
        "tsubame4",
        "rules:\n  ssh_new_connections_per_hour: 3\n",
    )
    go = tmp_path / "go"
    workers = [_spawn(_WORKER, go, 3) for _ in range(2)]
    # Act
    go.write_text("")
    for w in workers:
        w.communicate(timeout=60)
    # Assert
    kinds = [e["kind"] for e in Ledger("tsubame4").events()]
    assert kinds.count("ssh") == 3 and kinds.count("refused") == 3


def test_a_held_lock_makes_acquire_fail_closed():
    # Arrange
    holder = _spawn(_HOLDER, 5)
    holder.stdout.readline()  # "locked": the child now holds the lock
    # Act
    caught = raised(
        LedgerBusy,
        lambda: acquire(Intent("tsubame4", new_connections=1), lock_timeout_s=0.2),
    )
    # Assert
    holder.kill()
    holder.communicate()
    assert "locked by another process" in str(caught)


def test_ledger_file_is_private_to_the_user(isolated_state):
    # Arrange
    intent = Intent("tsubame4", new_connections=1)
    # Act
    acquire(intent)
    # Assert
    path = Ledger("tsubame4").path
    assert (
        path.parent == isolated_state / "hpc" / "ledger"
        and (path.stat().st_mode & 0o077) == 0
    )


def test_corrupt_lines_are_skipped_not_fatal():
    # Arrange
    ledger = Ledger("tsubame4")
    ledger.directory.mkdir(parents=True)
    ledger.path.write_text('{"t": 1, "kind": "ssh"}\nnot json\n{"kind": "no time"}\n')
    # Act
    events = ledger.events()
    # Assert
    assert len(events) == 1


def test_compaction_drops_entries_older_than_two_days():
    # Arrange
    ledger = Ledger("tsubame4")
    ledger.directory.mkdir(parents=True)
    old = time.time() - 3 * 24 * 3600
    lines = [
        json.dumps({"t": old, "kind": "ssh", "pad": "x" * 300}) for _ in range(1000)
    ]
    ledger.path.write_text("\n".join(lines) + "\n")
    # Act
    with ledger.locked():
        ledger.append([{"t": time.time(), "kind": "ssh", "decision": "allowed"}])
    # Assert
    assert (
        len(ledger.events()) == 1 and ledger.path.stat().st_size < _ledger.COMPACT_BYTES
    )


def test_ledger_dir_honours_the_explicit_override(tmp_path):
    # Arrange
    os.environ["SCITEX_HPC_LEDGER_DIR"] = str(tmp_path / "custom")
    # Act
    try:
        directory = _ledger.ledger_dir()
    finally:
        os.environ.pop("SCITEX_HPC_LEDGER_DIR")
    # Assert
    assert directory == tmp_path / "custom"
