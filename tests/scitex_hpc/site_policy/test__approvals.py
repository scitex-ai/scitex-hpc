"""The approval flow: record, consult at submit time, expire, revoke."""

from __future__ import annotations

import time

import pytest

from scitex_hpc.site_policy import (
    Intent,
    Ledger,
    acquire,
    active_approvals,
    approve,
    revoke,
)

from .conftest import raised


def test_approve_records_who_and_evidence():
    # Arrange
    by, ref = "Y. Watanabe", "mail 2026-12-17"
    # Act
    record = approve("tsubame4", "priority", by=by, ref=ref)
    # Assert
    active = active_approvals("tsubame4", "priority")
    assert [r["id"] for r in active] == [record["id"]] and active[0]["by"] == by


@pytest.mark.parametrize(
    "kwargs",
    [
        {"by": "", "ref": "mail"},
        {"by": "user", "ref": "  "},
        {"by": "user", "ref": "mail", "hours": 0},
        {"by": "user", "ref": "mail", "hours": 10_000},
    ],
)
def test_approve_refuses_missing_evidence_or_absurd_validity(kwargs):
    # Arrange
    site = "tsubame4"
    # Act
    caught = raised(ValueError, lambda: approve(site, "priority", **kwargs))
    # Assert
    assert str(caught)


def test_unknown_scope_is_refused():
    # Arrange
    scope = "anything"
    # Act
    caught = raised(ValueError, lambda: approve("tsubame4", scope, by="u", ref="r"))
    # Assert
    assert "scope" in str(caught)


def test_expired_approvals_are_not_active():
    # Arrange
    approve("tsubame4", "priority", by="u", ref="r", hours=1)
    # Act
    active = active_approvals("tsubame4", "priority", now=time.time() + 2 * 3600)
    # Assert
    assert active == []


def test_revoke_expires_every_active_approval():
    # Arrange
    approve("tsubame4", "priority", by="u", ref="r1")
    approve("tsubame4", "priority", by="u", ref="r2")
    # Act
    count = revoke("tsubame4")
    # Assert
    assert count == 2 and active_approvals("tsubame4", "priority") == []


def test_priority_submission_is_refused_then_allowed_after_approval():
    # Arrange
    intent = Intent("tsubame4", submits=["job"], approvals_needed=["-p -4"])
    refused = acquire(intent)
    approval = approve("tsubame4", "priority", by="u", ref="mail")
    # Act
    allowed = acquire(intent, wait_s=5)
    # Assert
    submits = [e for e in Ledger("tsubame4").events() if e["kind"] == "submit"]
    assert (
        not refused.allowed
        and allowed.allowed
        and submits[-1]["approval"] == approval["id"]
    )
