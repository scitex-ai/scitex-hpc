"""Static analysis of shell commands: connections, scheduler calls, launches."""

from __future__ import annotations

import pytest

from scitex_hpc.site_policy import load_policy
from scitex_hpc.site_policy._commands import analyze, approval_hits


def test_plain_ssh_with_remote_qstat_is_one_connection_and_one_status_call():
    # Arrange
    command = "ssh hpc1 qstat"
    # Act
    analysis = analyze(command)
    # Assert
    assert [c.destination for c in analysis.connections] == ["hpc1"] and [
        call.poll_key for _, call in analysis.scheduler_calls
    ] == ["job-status"]


def test_user_at_host_and_options_are_parsed():
    # Arrange
    command = "ssh -p 22 -o ControlMaster=auto ux01@login.hpc1.invalid 'cd x && qsub -g tga-x job.sh'"
    # Act
    analysis = analyze(command)
    # Assert
    conn = analysis.connections[0]
    assert conn.destination == "login.hpc1.invalid" and conn.ssh_options[
        :2
    ] == ["-p", "22"]


def test_qsub_inside_remote_command_is_a_submission():
    # Arrange
    command = "ssh hpc1 'cd /work && qsub -g tga-x job.sh'"
    # Act
    analysis = analyze(command)
    # Assert
    assert [call.is_submit for _, call in analysis.scheduler_calls] == [True]


def test_wrappers_and_nested_shells_are_seen_through():
    # Arrange
    command = "timeout 30 rtk proxy bash -lc \"ssh hpc1 'qstat -u me'\""
    # Act
    analysis = analyze(command)
    # Assert
    assert (
        analysis.connections[0].destination == "hpc1"
        and len(analysis.scheduler_calls) == 1
    )


def test_command_substitution_is_analysed():
    # Arrange
    command = 'JOBS=$(ssh hpc1 qstat) && echo "$JOBS"'
    # Act
    analysis = analyze(command)
    # Assert
    assert [c.destination for c in analysis.connections] == ["hpc1"]


@pytest.mark.parametrize(
    "command, hosts",
    [
        ("scp results.tar hpc1:/work/", ["hpc1"]),
        ("scp -P 2222 me@hpc2:/data/x .", ["hpc2"]),
        ("rsync -av --delete src/ hpc1:/work/src/", ["hpc1"]),
        (
            "rsync -e 'ssh -p 22' -a d/ login.hpc2.invalid:/x/",
            ["login.hpc2.invalid"],
        ),
        ("rsync -a ./a ./b", []),
        ("sftp hpc1", ["hpc1"]),
    ],
)
def test_file_transfers_name_their_remote_hosts(command, hosts):
    # Arrange
    expected = hosts
    # Act
    analysis = analyze(command)
    # Assert
    assert [c.destination for c in analysis.connections] == expected


def test_ssh_control_command_opens_no_connection():
    # Arrange
    command = "ssh -O check hpc1"
    # Act
    analysis = analyze(command)
    # Assert
    assert analysis.connections[0].control_only is True


def test_proxy_jump_counts_the_jump_host_too():
    # Arrange
    command = "ssh -J hpc1 inner-node hostname"
    # Act
    analysis = analyze(command)
    # Assert
    assert [c.destination for c in analysis.connections] == ["hpc1", "inner-node"]


@pytest.mark.parametrize(
    "remote, category",
    [
        ("claude -p 'fix it'", "ai_agent"),
        ("nohup python serve.py &", "resident_or_auto_restart"),
        ("tmux new -d -s x 'python a.py'", "resident_or_auto_restart"),
        ("make -j8", "parallel_build"),
        ("jupyter lab --no-browser", "ide_server"),
        ("crontab -l", "cron"),
        ("python3 -m http.server 8000", "tcp_server"),
        ("ssh other-host", "ssh_out"),
    ],
)
def test_forbidden_login_node_launches_are_classified(remote, category):
    # Arrange
    command = f'ssh hpc1 "{remote}"'
    # Act
    analysis = analyze(command)
    # Assert
    assert (0, category) in analysis.forbidden


def test_local_commands_are_not_flagged_as_login_node_launches():
    # Arrange
    command = "nohup claude -p hi &"
    # Act
    analysis = analyze(command)
    # Assert
    assert analysis.forbidden == [] and analysis.connections == []


def test_unbalanced_quotes_mark_the_analysis_unsure():
    # Arrange
    command = "ssh hpc1 'qstat"
    # Act
    analysis = analyze(command)
    # Assert
    assert analysis.unsure


def test_scitex_hpc_approve_is_detected():
    # Arrange
    command = "scitex-hpc approve tsubame4 priority --by me --ref x"
    # Act
    analysis = analyze(command)
    # Assert
    assert analysis.approve_invocations == 1


@pytest.mark.parametrize(
    "remote, hits",
    [
        ("qsub -g g -p -4 job.sh", ["-p -4"]),
        ("qsub -g g -p -5 job.sh", []),
        ("qsub -g g -q prior job.sh", ["-q prior"]),
        ("qsub -g g -ar 123 job.sh", ["-ar"]),
        ("qsub -g g job.sh", []),
        ("qstat -p -4", []),
    ],
)
def test_tsubame_priority_options_trigger_approval(remote, hits):
    # Arrange
    triggers = load_policy("tsubame4").approval_triggers("priority")
    call = analyze(f"ssh t4 '{remote}'").scheduler_calls[0][1]
    # Act
    found = approval_hits(call, triggers)
    # Assert
    assert found == hits


def test_spartan_covid_qos_triggers_approval():
    # Arrange
    triggers = load_policy("spartan").approval_triggers("priority")
    call = analyze("ssh spartan sbatch --qos=covid19 job.sh").scheduler_calls[0][1]
    # Act
    found = approval_hits(call, triggers)
    # Assert
    assert found == ["--qos covid19"]


def test_retry_fingerprint_ignores_job_name_but_not_arguments():
    # Arrange
    first = analyze("ssh hpc1 'qsub -N a1 -g g job.sh'").scheduler_calls[0][1]
    renamed = analyze("ssh hpc1 'qsub -N b2 -g g job.sh'").scheduler_calls[0][1]
    other = analyze("ssh hpc1 'qsub -N a1 -g g other.sh'").scheduler_calls[0][1]
    # Act
    prints = (first.fingerprint(), renamed.fingerprint(), other.fingerprint())
    # Assert
    assert prints[0] == prints[1] != prints[2]


def test_srun_inside_an_allocation_is_not_a_new_job():
    # Arrange
    command = "ssh hpc2 'srun --jobid=123 --overlap hostname'"
    # Act
    call = analyze(command).scheduler_calls[0][1]
    # Assert
    assert call.is_submit is False
