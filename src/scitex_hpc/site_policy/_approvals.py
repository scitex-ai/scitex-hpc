"""Explicit user approvals for options a site reserves for the user's decision.

Records live in ``$SCITEX_DIR/hpc/approvals/<site>.jsonl`` (one JSON object
per line), next to the ledger. A record names who approved, the evidence
(an email id, a ticket, a message link) and when it expires::

    {"id": "...", "site": "tsubame4", "scope": "priority", "by": "Y. Watanabe",
     "ref": "mail 2026-12-17 'use -p -4 for the rerun'",
     "created": 1766000000.0, "expires": 1766086400.0}

Write one with ``scitex-hpc approve <site> priority --by WHO --ref EVIDENCE``
or :func:`approve`. The agent hook asks a human before any agent runs
``scitex-hpc approve``, so an agent cannot approve itself silently.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path

from ._ledger import actor, ledger_dir

__all__ = ["SCOPES", "active_approvals", "approvals_path", "approve", "revoke"]

SCOPES = ("priority",)


def approvals_path(site: str) -> Path:
    explicit = os.environ.get("SCITEX_HPC_APPROVALS_DIR")
    base = Path(explicit) if explicit else ledger_dir().parent / "approvals"
    return base / f"{site}.jsonl"


def _read(site: str) -> list[dict]:
    try:
        lines = approvals_path(site).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    out = []
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            out.append(record)
    return out


def approve(
    site: str,
    scope: str,
    *,
    by: str,
    ref: str,
    hours: float = 24.0,
    note: str = "",
) -> dict:
    """Record that ``by`` approved ``scope`` at ``site``, citing ``ref``."""
    if scope not in SCOPES:
        raise ValueError(f"scope must be one of {', '.join(SCOPES)}")
    if not by or not by.strip():
        raise ValueError("--by must name the person who approved")
    if not ref or not ref.strip():
        raise ValueError("--ref must cite the evidence of the approval")
    if not 0 < hours <= 24 * 30:
        raise ValueError("hours must be between 0 and 720")
    now = time.time()
    record = {
        "id": uuid.uuid4().hex[:12],
        "site": site,
        "scope": scope,
        "by": by.strip(),
        "ref": ref.strip(),
        "note": note,
        "recorded_by": actor(),
        "created": now,
        "expires": now + hours * 3600,
    }
    path = approvals_path(site)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, (json.dumps(record, sort_keys=True) + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    return record


def revoke(site: str, approval_id: str | None = None) -> int:
    """Expire one approval (or all of them for the site); return how many."""
    now = time.time()
    count = 0
    records = _read(site)
    for record in records:
        if record.get("expires", 0) > now and (
            approval_id is None or record.get("id") == approval_id
        ):
            record["expires"] = now
            record["revoked"] = now
            count += 1
    if count:
        path = approvals_path(site)
        tmp = path.with_suffix(".jsonl.tmp")
        tmp.write_text(
            "".join(json.dumps(r, sort_keys=True) + "\n" for r in records),
            encoding="utf-8",
        )
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    return count


def active_approvals(site: str, scope: str, now: float | None = None) -> list[dict]:
    now = time.time() if now is None else now
    return [
        r
        for r in _read(site)
        if r.get("scope") == scope
        and isinstance(r.get("expires"), (int, float))
        and r["expires"] > now
        and r.get("by")
        and r.get("ref")
    ]
