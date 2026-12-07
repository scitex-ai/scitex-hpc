"""Offline log and result retrieval regressions; no SSH or scheduler resources."""

import shlex
import subprocess
from dataclasses import dataclass

import pytest

from scitex_hpc.scheduler import ComputeClient, HostProfile, JobHandle, ResourceBundle


@dataclass
class Result:
    stdout: str = ""
    returncode: int = 0


class Runner:
    def __init__(self, *results):
        self.results, self.calls = list(results), []

    def __call__(self, host, command):
        if not self.results:
            pytest.fail("Unexpected transport call")
        self.calls.append((host, command))
        return self.results.pop(0)


class Syncer:
    def __init__(self, returncode=0):
        self.returncode, self.calls = returncode, []

    def __call__(self, host, local, remote, *, direction):
        self.calls.append((host, local, remote, direction))
        return Result("", self.returncode)


def grid_engine_profile():
    return HostProfile(
        "cluster",
        "grid-engine",
        account="example",
        dialect="tsubame",
        bundle=ResourceBundle("cpu_test", 4, 8192),
    )


def handle(**overrides):
    fields = {
        "stdout_path": "~/runs/.scitex-hpc/logs/demo.$JOB_ID.out",
        "stderr_path": "~/runs/.scitex-hpc/logs/demo.$JOB_ID.err",
    }
    fields.update(overrides)
    return JobHandle("cluster", "grid-engine", "777", **fields)


def test_logs_return_size_and_tail_of_each_stream():
    # Arrange
    runner = Runner(Result("12\nhello world\n"), Result("0\n"))
    client = ComputeClient(grid_engine_profile(), runner=runner)
    # Act
    logs = client.logs(handle(), max_bytes=1024)
    # Assert
    assert (logs.stdout, logs.stdout_bytes, logs.stderr, logs.stderr_bytes) == (
        "hello world\n",
        12,
        "",
        0,
    )


def test_logs_resolve_job_id_placeholder_in_reported_path():
    # Arrange
    runner = Runner(Result("0\n"), Result("0\n"))
    client = ComputeClient(grid_engine_profile(), runner=runner)
    # Act
    logs = client.logs(handle())
    # Assert
    assert logs.stdout_path == "~/runs/.scitex-hpc/logs/demo.777.out"


def test_logs_remote_command_carries_no_unresolved_placeholder():
    # Arrange
    runner = Runner(Result("0\n"), Result("0\n"))
    client = ComputeClient(grid_engine_profile(), runner=runner)
    # Act
    client.logs(handle())
    # Assert
    assert ("demo.777.out" in runner.calls[0][1], "$JOB_ID" in runner.calls[0][1]) == (
        True,
        False,
    )


def test_logs_report_unwritten_stream_as_none_not_empty():
    # Arrange
    runner = Runner(Result("", 3), Result("", 3))
    client = ComputeClient(grid_engine_profile(), runner=runner)
    # Act
    logs = client.logs(handle())
    # Assert
    assert (logs.stdout, logs.stderr, logs.truncated) == (None, None, False)


def test_logs_flag_truncation_when_file_exceeds_window():
    # Arrange
    runner = Runner(Result("5000\nabc"), Result("0\n"))
    client = ComputeClient(grid_engine_profile(), runner=runner)
    # Act
    logs = client.logs(handle(), max_bytes=3)
    # Assert
    assert logs.truncated is True


def test_logs_refuse_legacy_handle_without_paths():
    # Arrange
    client = ComputeClient(grid_engine_profile(), runner=Runner())
    # Act
    read = client.logs
    # Assert
    with pytest.raises(ValueError, match="no log paths"):
        read(handle(stdout_path=None, stderr_path=None))


def test_logs_remote_command_is_shell_safe(tmp_path):
    # Arrange: run the generated command locally against a real file.
    log_dir = tmp_path / "logs dir"
    log_dir.mkdir()
    (log_dir / "demo.777.out").write_text("line one\nline two\n")
    path = str(log_dir / "demo.$JOB_ID.out")

    def local(host, command):
        done = subprocess.run(shlex.split(command), capture_output=True, text=True)
        return Result(done.stdout, done.returncode)

    client = ComputeClient(grid_engine_profile(), runner=local)
    # Act
    logs = client.logs(handle(stdout_path=path, stderr_path=None), max_bytes=9)
    # Assert
    assert (logs.stdout, logs.stdout_bytes, logs.stderr) == ("line two\n", 18, None)


def test_fetch_pulls_directory_contents_once():
    # Arrange
    syncer = Syncer()
    client = ComputeClient(grid_engine_profile(), runner=Runner(), syncer=syncer)
    # Act
    client.fetch(handle(), "~/runs/out", "/local/out")
    # Assert
    assert syncer.calls == [("cluster", "/local/out", "~/runs/out/", "pull")]


@pytest.mark.parametrize("remote", ["relative/out", "~/a/../b", "~/with space"])
def test_fetch_rejects_unsafe_remote_paths(remote):
    # Arrange
    client = ComputeClient(grid_engine_profile(), runner=Runner(), syncer=Syncer())
    # Act
    fetch = client.fetch
    # Assert
    with pytest.raises(ValueError):
        fetch(handle(), remote, "/local/out")


def test_fetch_failure_is_loud():
    # Arrange
    client = ComputeClient(grid_engine_profile(), runner=Runner(), syncer=Syncer(23))
    # Act
    fetch = client.fetch
    # Assert
    with pytest.raises(RuntimeError, match="did not complete"):
        fetch(handle(), "~/runs/out", "/local/out")


def test_handle_for_other_host_is_refused_before_transport():
    # Arrange
    client = ComputeClient(grid_engine_profile(), runner=Runner(), syncer=Syncer())
    other = JobHandle("elsewhere", "grid-engine", "777")
    # Act
    read = client.logs
    # Assert
    with pytest.raises(ValueError, match="another host"):
        read(other)
