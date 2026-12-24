"""``scitex-hpc policy`` / ``approve`` / ``hook`` through the real click tree."""

from __future__ import annotations

import json
import os

import pytest
from click.testing import CliRunner

from scitex_hpc._cli._root import cli


@pytest.fixture(autouse=True)
def isolated_state(tmp_path):
    saved = os.environ.get("SCITEX_DIR")
    os.environ["SCITEX_DIR"] = str(tmp_path / "scitex")
    try:
        yield tmp_path / "scitex"
    finally:
        if saved is None:
            os.environ.pop("SCITEX_DIR", None)
        else:
            os.environ["SCITEX_DIR"] = saved


def _run(*args):
    return CliRunner().invoke(cli, list(args))


def test_acquire_exits_zero_then_one_when_the_poll_comes_too_soon():
    # Arrange
    _run("policy", "acquire", "tsubame4", "--kind", "poll")
    # Act
    second = _run("policy", "acquire", "tsubame4", "--kind", "poll")
    # Assert
    assert second.exit_code == 1


def test_show_usage_field_counts_recorded_connections():
    # Arrange
    _run("policy", "acquire", "tsubame4", "--kind", "ssh", "--count", "2")
    # Act
    result = _run(
        "policy", "show-usage", "tsubame4", "--field", "ssh_new_connections_last_hour"
    )
    # Assert
    assert result.output.strip() == "2"


def test_approve_records_an_active_approval():
    # Arrange
    _run("approve", "tsubame4", "priority", "--by", "user", "--ref", "mail 1")
    # Act
    result = _run("policy", "approvals", "list", "tsubame4", "--json")
    # Assert
    assert json.loads(result.output)[0]["ref"] == "mail 1"


def test_approve_requires_evidence():
    # Arrange
    args = ("approve", "tsubame4", "priority", "--by", "user")
    # Act
    result = _run(*args)
    # Assert
    assert result.exit_code != 0


def test_revoke_refuses_without_yes():
    # Arrange
    _run("approve", "tsubame4", "priority", "--by", "user", "--ref", "mail 1")
    # Act
    result = _run("policy", "approvals", "revoke", "tsubame4")
    # Assert
    assert result.exit_code != 0 and "--yes" in result.output


def test_show_lists_unknown_spartan_rules_as_not_enforced():
    # Arrange
    args = ("policy", "show", "spartan")
    # Act
    result = _run(*args)
    # Assert
    assert "ssh_new_connections_per_hour: UNKNOWN (not enforced)" in result.output


def test_show_snippet_json_is_a_pretooluse_hook():
    # Arrange
    args = ("hook", "show-snippet", "--json")
    # Act
    result = _run(*args)
    # Assert
    hook = json.loads(result.output)["hooks"]["PreToolUse"][0]["hooks"][0]
    assert hook["command"] == "scitex-hpc hook check"
