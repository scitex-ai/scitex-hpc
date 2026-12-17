"""FastMCP adapters for the site-policy Python API (``scitex_hpc.site_policy``).

``approve`` and ``revoke`` are deliberately NOT exposed: an approval for a
priority option must come from the user, and an MCP call from an agent would
bypass the hook that asks a human before ``scitex-hpc approve`` runs.
"""

from __future__ import annotations

from typing import Optional

from .. import site_policy as sp
from ..site_policy._enforce import intent_for_kind


def register_site_policy_tools(mcp):
    """Register on the package's existing server; never construct another one."""

    @mcp.tool()
    def site_policy_list_sites() -> list:
        """List the HPC sites with a usage policy (shipped and user/project-defined)."""
        return sp.list_sites()

    @mcp.tool()
    def site_policy_load_policy(site: str) -> dict:
        """Return a site's merged policy: each rule's value, source URL and section; unknowns listed."""
        return sp.load_policy(site).as_dict()

    @mcp.tool()
    def site_policy_usage(site: str) -> dict:
        """Current use on this host against the site's limits (read-only)."""
        return sp.usage(site)

    @mcp.tool()
    def site_policy_check_command(command: str) -> dict:
        """Would this shell command be allowed? decision = allow | pass | deny | ask; books nothing."""
        return sp.check_command(command)

    @mcp.tool()
    def site_policy_acquire(
        site: str,
        kind: str,
        purpose: str = "",
        key: Optional[str] = None,
        count: int = 1,
        queued: Optional[int] = None,
        dry_run: bool = False,
    ) -> dict:
        """Take a slot under a site limit (kind = ssh | poll | submit | retry) and record it."""
        intent = intent_for_kind(
            site, kind, purpose=purpose, key=key, count=count, queued=queued
        )
        decision = sp.acquire(intent, record=not dry_run, via="mcp")
        return dict(decision.as_dict(), message=decision.message())

    @mcp.tool()
    def site_policy_record_retry(site: str, key: str) -> dict:
        """Count one automatic retry of operation KEY; denied past the site's retry limit."""
        decision = sp.record_retry(site, key)
        return dict(decision.as_dict(), message=decision.message())

    @mcp.tool()
    def site_policy_guard_connection(
        host: str, remote_command: Optional[str] = None, purpose: str = ""
    ) -> dict:
        """Check and record one SSH connection (and its remote command) before making it."""
        try:
            decision = sp.guard_connection(
                host, remote_command=remote_command, purpose=purpose
            )
        except sp.PolicyViolation as exc:
            decision = exc.decision
        return dict(decision.as_dict(), message=decision.message())

    @mcp.tool()
    def site_policy_active_approvals(site: str) -> list:
        """List the unexpired user approvals for a site's priority options (read-only)."""
        return sp.active_approvals(site, "priority")
