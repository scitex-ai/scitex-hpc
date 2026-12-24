"""scitex-hpc's own operations go through the policy before anything is sent."""

from __future__ import annotations

from types import SimpleNamespace

from scitex_hpc.scheduler import (
    BatchRequest,
    ComputeClient,
    HostProfile,
    ResourceBundle,
)
from scitex_hpc.scheduler._models import JobHandle
from scitex_hpc.site_policy import Ledger, PolicyViolation, approve, guard_connection
from scitex_hpc.site_policy._enforce import guarded_syncer

from .conftest import raised


class RecordingRunner:
    """A real exec_remote-shaped callable that answers like TSUBAME's qsub/qstat."""

    def __init__(self):
        self.commands = []

    def __call__(self, host, command, *args, **kwargs):
        self.commands.append(command)
        if "qsub" in command:
            return SimpleNamespace(returncode=0, stdout="12345\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def _profile():
    return HostProfile(
        host="tsubame",
        scheduler="grid-engine",
        account="tga-test",
        bundle=ResourceBundle("cpu_4", cpus=4, memory_mib=7680),
        dialect="tsubame",
        priority_range=(-5, -3),
        priority_default=-5,
    )


def _spec(**kwargs):
    return BatchRequest(argv=("python", "a.py"), working_directory="~/work", **kwargs)


def test_submit_is_recorded_in_the_shared_ledger():
    # Arrange
    client = ComputeClient(_profile(), runner=RecordingRunner())
    # Act
    client.submit(_spec())
    # Assert
    kinds = [e["kind"] for e in Ledger("tsubame4").events()]
    assert "submit" in kinds


def test_priority_submit_without_approval_never_reaches_the_host():
    # Arrange
    runner = RecordingRunner()
    client = ComputeClient(_profile(), runner=runner)
    # Act
    raised(PolicyViolation, lambda: client.submit(_spec(priority=-4)))
    # Assert
    assert runner.commands == []


def test_priority_submit_with_approval_is_sent():
    # Arrange
    approve("tsubame4", "priority", by="user", ref="ticket 1")
    runner = RecordingRunner()
    client = ComputeClient(_profile(), runner=runner)
    # Act
    handle = client.submit(_spec(priority=-4))
    # Assert
    assert handle.native_id == "12345"


def test_one_status_check_counts_as_one_poll_even_with_the_accounting_query():
    # Arrange
    runner = RecordingRunner()
    client = ComputeClient(_profile(), runner=runner)
    job = JobHandle("tsubame", "grid-engine", "12345")
    # Act
    client.status(job)
    # Assert
    polls = [e for e in Ledger("tsubame4").events() if e["kind"] == "poll"]
    assert len(runner.commands) == 2 and len(polls) == 1


def test_a_second_status_check_within_a_minute_raises_instead_of_polling():
    # Arrange
    runner = RecordingRunner()
    client = ComputeClient(_profile(), runner=runner)
    job = JobHandle("tsubame", "grid-engine", "12345")
    client.status(job)
    sent = len(runner.commands)
    # Act
    raised(PolicyViolation, lambda: client.status(job))
    # Assert
    assert len(runner.commands) == sent


def test_hosts_outside_every_site_are_not_recorded():
    # Arrange
    host = "my-workstation"
    # Act
    guard_connection(host, remote_command="squeue", probe=False)
    # Assert
    assert list((Ledger("tsubame4").directory).glob("*.jsonl")) == []


class RecordingSyncer:
    """A real sync_dir-shaped callable; remembers what would be transferred."""

    def __init__(self):
        self.calls = []

    def __call__(self, host, local, remote, *, direction="push"):
        self.calls.append((host, remote, direction))
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def test_a_transfer_is_recorded_as_a_login_in_the_shared_ledger():
    # Arrange
    syncer = RecordingSyncer()
    # Act
    guarded_syncer(syncer, probe=False)("tsubame", "results", "~/work/results/")
    # Assert
    logins = [e for e in Ledger("tsubame4").events() if e["kind"] == "ssh"]
    assert (len(syncer.calls), len(logins)) == (1, 1)


def test_a_transfer_past_the_hourly_limit_is_not_started():
    # Arrange
    syncer = RecordingSyncer()
    for _ in range(30):
        guard_connection("tsubame", probe=False)
    transfer = guarded_syncer(syncer, probe=False)
    # Act
    raised(PolicyViolation, lambda: transfer("tsubame", "results", "~/work/results/"))
    # Assert
    assert syncer.calls == []


def test_fetch_goes_through_the_policy():
    # Arrange
    syncer = RecordingSyncer()
    client = ComputeClient(_profile(), runner=RecordingRunner(), syncer=syncer)
    # Act
    client.fetch(JobHandle("tsubame", "grid-engine", "1"), "~/work/results", "results")
    # Assert
    # (a new login, or the shared connection where the test host has one)
    kinds = [e["kind"] for e in Ledger("tsubame4").events()]
    assert len(syncer.calls) == 1 and kinds in (["ssh"], ["ssh_reuse"])


def test_fetch_from_a_host_without_a_policy_is_not_recorded():
    # Arrange
    syncer = RecordingSyncer()
    client = ComputeClient(
        HostProfile("cluster", "slurm"), runner=RecordingRunner(), syncer=syncer
    )
    # Act
    client.fetch(JobHandle("cluster", "slurm", "1"), "~/work/results", "results")
    # Assert
    assert (len(syncer.calls), Ledger("tsubame4").events()) == (1, [])
