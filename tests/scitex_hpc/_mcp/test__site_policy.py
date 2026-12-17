"""Site-policy MCP tools over the actual FastMCP transport."""

import asyncio
import json
import os

import pytest

pytest.importorskip("fastmcp")
from fastmcp import Client

from scitex_hpc._mcp.server import mcp


@pytest.fixture(autouse=True)
def isolated_state(tmp_path):
    saved = os.environ.get("SCITEX_DIR")
    os.environ["SCITEX_DIR"] = str(tmp_path / "scitex")
    try:
        yield
    finally:
        if saved is None:
            os.environ.pop("SCITEX_DIR", None)
        else:
            os.environ["SCITEX_DIR"] = saved


def _call(name, arguments):
    async def run():
        async with Client(mcp) as client:
            result = await client.call_tool(name, arguments)
            return json.loads(result.content[0].text)

    return asyncio.run(run())


def _catalog():
    async def run():
        async with Client(mcp) as client:
            return {tool.name for tool in await client.list_tools()}

    return asyncio.run(run())


def test_site_policy_tools_are_registered():
    # Arrange
    expected = {
        "site_policy_list_sites",
        "site_policy_load_policy",
        "site_policy_usage",
        "site_policy_check_command",
        "site_policy_acquire",
        "site_policy_record_retry",
        "site_policy_guard_connection",
        "site_policy_active_approvals",
    }
    # Act
    names = _catalog()
    # Assert
    assert expected <= names


def test_approving_is_not_available_to_agents_over_mcp():
    # Arrange
    forbidden = {"site_policy_approve", "site_policy_revoke"}
    # Act
    names = _catalog()
    # Assert
    assert forbidden.isdisjoint(names)


def test_load_policy_returns_cited_rules():
    # Arrange
    arguments = {"site": "tsubame4"}
    # Act
    policy = _call("site_policy_load_policy", arguments)
    # Assert
    assert policy["rules"]["ssh_new_connections_per_hour"]["value"] == 30


def test_acquire_over_mcp_books_and_then_refuses_a_too_early_poll():
    # Arrange
    _call("site_policy_acquire", {"site": "tsubame4", "kind": "poll"})
    # Act
    second = _call("site_policy_acquire", {"site": "tsubame4", "kind": "poll"})
    # Assert
    assert second["decision"] == "deny"
