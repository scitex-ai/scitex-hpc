"""``scitex-hpc hook check`` end to end: a real process reading real JSON."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from scitex_hpc.site_policy import approve, check_command


def _hook(payload, *extra, env=None):
    proc = subprocess.run(
        [sys.executable, "-m", "scitex_hpc", "hook", "check", *extra],
        input=json.dumps(payload) if isinstance(payload, dict) else payload,
        capture_output=True,
        text=True,
        env=dict(os.environ, **(env or {})),
        timeout=60,
    )
    return proc


def _bash(command):
    return {"tool_name": "Bash", "tool_input": {"command": command}}


def _decision(proc):
    if not proc.stdout.strip():
        return "silent"
    return json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"]


@pytest.mark.parametrize(
    "command",
    ["ls -la", "git status", "ssh example.org uptime", "python train.py --epochs 3"],
)
def test_unrelated_commands_pass_silently(command):
    # Arrange
    payload = _bash(command)
    # Act
    proc = _hook(payload)
    # Assert
    assert (proc.returncode, _decision(proc)) == (0, "silent")


def test_first_status_poll_is_allowed_silently():
    # Arrange
    payload = _bash("ssh tsubame qstat")
    # Act
    proc = _hook(payload)
    # Assert
    assert _decision(proc) == "silent"


def test_second_status_poll_within_a_minute_is_denied_with_the_reason():
    # Arrange
    _hook(_bash("ssh tsubame qstat"))
    # Act
    proc = _hook(_bash("ssh tsubame 'qstat -u me'"))
    # Assert
    out = json.loads(proc.stdout)["hookSpecificOutput"]
    assert (
        out["permissionDecision"] == "deny" and "8.9" in out["permissionDecisionReason"]
    )


def test_priority_submit_without_approval_is_denied():
    # Arrange
    payload = _bash("ssh tsubame 'qsub -g tga-x -p -4 job.sh'")
    # Act
    proc = _hook(payload)
    # Assert
    assert _decision(proc) == "deny"


def test_priority_submit_with_a_recorded_approval_passes():
    # Arrange
    approve("tsubame4", "priority", by="user", ref="mail 2026-12-17")
    payload = _bash("ssh tsubame 'qsub -g tga-x -p -4 job.sh'")
    # Act
    proc = _hook(payload)
    # Assert
    assert _decision(proc) == "silent"


def test_launching_an_agent_on_a_login_node_is_denied():
    # Arrange
    payload = _bash("ssh login1.t4.gsic.titech.ac.jp 'nohup claude -p work &'")
    # Act
    proc = _hook(payload)
    # Assert
    assert _decision(proc) == "deny"


def test_agent_recording_an_approval_must_be_confirmed_by_a_human():
    # Arrange
    payload = _bash("scitex-hpc approve tsubame4 priority --by me --ref none")
    # Act
    proc = _hook(payload)
    # Assert
    assert _decision(proc) == "ask"


def test_deleting_the_ledger_must_be_confirmed_by_a_human():
    # Arrange
    payload = _bash("rm -f ~/.scitex/hpc/ledger/tsubame4.jsonl")
    # Act
    proc = _hook(payload)
    # Assert
    assert _decision(proc) == "ask"


def test_editing_a_user_policy_file_must_be_confirmed_by_a_human():
    # Arrange
    payload = {
        "tool_name": "Write",
        "tool_input": {
            "file_path": "~/.scitex/hpc/policies/tsubame4.yaml",
            "content": "x",
        },
    }
    # Act
    proc = _hook(payload)
    # Assert
    assert _decision(proc) == "ask"


def test_unparsable_hpc_command_asks_instead_of_allowing():
    # Arrange
    payload = _bash("ssh tsubame 'qstat")
    # Act
    proc = _hook(payload)
    # Assert
    assert _decision(proc) == "ask"


def test_garbage_input_is_not_an_error():
    # Arrange
    payload = "this is not json"
    # Act
    proc = _hook(payload)
    # Assert
    assert (proc.returncode, proc.stdout) == (0, "")


def test_broken_policy_file_makes_hpc_commands_ask(isolated_state):
    # Arrange
    policies = isolated_state / "hpc" / "policies"
    policies.mkdir(parents=True)
    (policies / "tsubame4.yaml").write_text("rules: [unclosed\n")
    # Act
    proc = _hook(_bash("ssh tsubame qstat"))
    # Assert
    assert _decision(proc) == "ask"


def test_agent_running_on_a_login_node_is_denied_everything():
    # Arrange
    payload = _bash("ls")
    # Act
    proc = _hook(payload, env={"SCITEX_HPC_LOCAL_SITE": "tsubame4"})
    # Assert
    assert _decision(proc) == "deny"


def test_plain_format_uses_exit_codes_for_other_agents():
    # Arrange
    _hook(_bash("ssh tsubame qstat"))
    # Act
    proc = _hook({}, "--format", "plain", "--command", "ssh tsubame qstat")
    # Assert
    assert proc.returncode == 2 and proc.stdout.startswith("deny:")


def test_no_record_checks_without_consuming_budget():
    # Arrange
    _hook({}, "--no-record", "--command", "ssh tsubame qstat")
    # Act
    proc = _hook(_bash("ssh tsubame qstat"))
    # Assert
    assert _decision(proc) == "silent"


def test_pass_through_does_not_load_the_scheduler_stack():
    # Arrange
    probe = (
        "import sys\n"
        "from scitex_hpc._cli import main\n"
        "main(['hook', 'check', '--command', 'ls -la'])\n"
        "print(sorted(m for m in ('pydantic', 'scitex_ssh', 'click') if m in sys.modules))\n"
    )
    # Act
    proc = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, timeout=60
    )
    # Assert
    assert proc.stdout.strip() == "[]"


def test_check_command_reports_without_booking_usage():
    # Arrange
    check_command("ssh tsubame qstat")
    # Act
    second = check_command("ssh tsubame qstat")
    # Assert
    assert second["decision"] == "allow"


def test_redirecting_the_ledger_for_an_hpc_command_must_be_confirmed():
    # Arrange
    payload = _bash("SCITEX_DIR=/elsewhere ssh tsubame qstat")
    # Act
    proc = _hook(payload)
    # Assert
    assert _decision(proc) == "ask"


def test_setting_scitex_dir_for_unrelated_work_passes():
    # Arrange
    payload = _bash("SCITEX_DIR=/somewhere python -m pytest tests")
    # Act
    proc = _hook(payload)
    # Assert
    assert _decision(proc) == "silent"
