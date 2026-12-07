"""run_gate end to end in-process: real policy, real files, real audit log.

Only the SSH transport is replaced (the same runner/syncer injection the
scheduler tests use), so no cluster is contacted; the gate logic is not mocked.
"""

from __future__ import annotations

import io
import json
import stat
from dataclasses import dataclass

import pytest

from scitex_hpc.gate import VERBS, load_gate_config, run_gate
from scitex_hpc.gate._actions import tunnel
from scitex_hpc.scheduler import ComputeClient, load_profile


@dataclass
class Result:
    stdout: str = ""
    returncode: int = 0


class Transport:
    """Records SSH commands and rsync pulls; replies from a fixed script."""

    def __init__(self, *results):
        self.results, self.calls, self.syncs = list(results), [], []

    def runner(self, host, command):
        self.calls.append((host, command))
        if not self.results:
            raise AssertionError("unexpected extra SSH call")
        return self.results.pop(0)

    def factory(self, profile, config):
        return ComputeClient(
            load_profile(profile, path=config.hpc_config), runner=self.runner
        )

    def syncer(self, host, local, remote, **kwargs):
        self.syncs.append((host, local, remote, kwargs))
        return Result(returncode=0)


@dataclass
class Outcome:
    code: int
    stdout: str
    stderr: str


def gate(env, raw, transport=None, stdin=b""):
    transport = transport or Transport()
    out, err = io.StringIO(), io.StringIO()
    code = run_gate(
        raw,
        config_path=env.config,
        environ={"SSH_CONNECTION": "127.0.0.1 50000 127.0.0.1 22"},
        stdin=io.BytesIO(stdin),
        stdout=out,
        stderr=err,
        client_factory=transport.factory,
        syncer=transport.syncer,
    )
    return Outcome(code, out.getvalue(), err.getvalue())


SPEC = {"argv": ["hostname"], "working_directory": "~/runs/demo"}


def test_submit_from_spec_dir_stores_a_handle_and_logs_allow(gate_env):
    # Arrange
    transport = Transport(Result("Your job 12345 has been submitted\n12345\n"))
    # Act
    outcome = gate(gate_env, "submit --profile tsubame --spec job.json", transport)
    record = gate_env.log_records()[-1]
    # Assert
    assert (
        outcome.code,
        json.loads(outcome.stdout)["job_handle"],
        (gate_env.handle_dir / "tsubame-12345.json").is_file(),
        record["decision"],
        record["exit_code"],
    ) == (0, "tsubame-12345", True, "allow", 0)


def test_stdin_spec_is_validated_and_never_logged(gate_env):
    # Arrange
    transport = Transport(Result("777\n"))
    body = json.dumps({**SPEC, "argv": ["echo", "do-not-log-this"]}).encode()
    # Act
    outcome = gate(gate_env, "submit --profile tsubame --spec -", transport, body)
    log_text = gate_env.log.read_text()
    # Assert
    assert (
        outcome.code,
        "do-not-log-this" in log_text,
        '"source": "stdin"' in log_text,
    ) == (
        0,
        False,
        True,
    )


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        json.dumps({**SPEC, "extra": 1}).encode(),
        json.dumps({"argv": "hostname", "working_directory": "/w"}).encode(),
        json.dumps({**SPEC, "working_directory": "/w/../etc"}).encode(),
        b"{" + b" " * (70 * 1024) + b"}",
    ],
    ids=["not-json", "unknown-field", "argv-string", "traversal", "oversize"],
)
def test_bad_stdin_spec_is_refused_before_any_ssh(gate_env, body):
    # Arrange
    transport = Transport()
    # Act
    outcome = gate(gate_env, "submit --profile tsubame --spec -", transport, body)
    # Assert
    assert (outcome.code, transport.calls) == (2, [])


def test_status_queries_the_scheduler_for_the_stored_handle(gate_env):
    # Arrange
    name = gate_env.add_handle()
    transport = Transport(Result(""), Result("", returncode=1))
    # Act
    outcome = gate(gate_env, f"status --profile tsubame --job-handle {name}", transport)
    # Assert
    assert (
        outcome.code,
        json.loads(outcome.stdout)["state"],
        transport.calls[1][1].count("qacct -j 4242"),
    ) == (
        0,
        "unknown",
        1,
    )


def test_cancel_sends_qdel_for_this_job_only(gate_env):
    # Arrange
    name = gate_env.add_handle()
    transport = Transport(Result(""))
    # Act
    outcome = gate(gate_env, f"cancel --profile tsubame --job-handle {name}", transport)
    # Assert
    assert (outcome.code, "qdel 4242" in transport.calls[0][1]) == (0, True)


def test_fetch_pulls_the_recorded_working_directory_into_dest(gate_env):
    # Arrange
    name = gate_env.add_handle()
    transport = Transport()
    # Act
    outcome = gate(
        gate_env,
        f"fetch --profile tsubame --job-handle {name} --dest run1",
        transport,
    )
    # Assert
    assert (outcome.code, transport.syncs) == (
        0,
        [
            (
                "tsubame-test",
                str(gate_env.fetch_dir / "run1") + "/",
                "~/runs/demo/",
                {"direction": "pull", "extra_opts": ("--safe-links",)},
            )
        ],
    )


def test_fetch_refuses_handles_not_submitted_through_the_gate(gate_env):
    # Arrange
    name = gate_env.add_handle(meta=False)
    transport = Transport()
    # Act
    outcome = gate(gate_env, f"fetch --profile tsubame --job-handle {name}", transport)
    # Assert
    assert (outcome.code, transport.syncs) == (2, [])


def test_handle_from_another_host_is_not_acted_on(gate_env):
    # Arrange
    name = gate_env.add_handle(host="other-test", meta=False)
    transport = Transport()
    # Act
    outcome = gate(gate_env, f"cancel --profile tsubame --job-handle {name}", transport)
    # Assert
    assert (outcome.code, transport.calls) == (1, [])


def test_backend_failure_is_exit_1_and_logged(gate_env):
    # Arrange
    name = gate_env.add_handle()
    transport = Transport(Result("", returncode=1))
    # Act
    outcome = gate(gate_env, f"cancel --profile tsubame --job-handle {name}", transport)
    record = gate_env.log_records()[-1]
    # Assert
    assert (
        outcome.code,
        record["decision"],
        record["error"].startswith("RuntimeError"),
    ) == (
        1,
        "allow",
        True,
    )


def test_refusal_is_logged_with_reason_and_raw_excerpt(gate_env):
    # Arrange
    raw = "help; rm -rf ~"
    # Act
    outcome = gate(gate_env, raw)
    record = gate_env.log_records()[-1]
    # Assert
    assert (
        outcome.code,
        record["decision"],
        record["raw_excerpt"],
        record["exit_code"],
        record["ssh_connection"].startswith("127.0.0.1"),
        bool(record["reason"]),
    ) == (2, "deny", raw, 2, True, True)


def test_audit_log_is_created_private(gate_env):
    # Arrange
    raw = "help"
    # Act
    gate(gate_env, raw)
    mode = stat.S_IMODE(gate_env.log.stat().st_mode)
    # Assert
    assert mode == 0o600


def test_audit_log_that_was_loosened_is_tightened_to_0600(gate_env):
    # Arrange
    gate_env.log.parent.mkdir(parents=True, exist_ok=True)
    gate_env.log.write_text("")
    gate_env.log.chmod(0o644)
    # Act
    gate(gate_env, "help")
    mode = stat.S_IMODE(gate_env.log.stat().st_mode)
    # Assert
    assert mode == 0o600


def test_missing_config_refuses_even_help(tmp_path):
    # Arrange
    env_config = tmp_path / "absent.yaml"
    out, err = io.StringIO(), io.StringIO()
    # Act
    code = run_gate("help", config_path=env_config, stdout=out, stderr=err)
    # Assert
    assert (code, out.getvalue(), "refused" in err.getvalue()) == (2, "", True)


def test_unwritable_audit_log_refuses_the_request(gate_env):
    # Arrange: the log path is a directory, so it cannot be opened for append
    gate_env.log.mkdir(parents=True)
    # Act
    outcome = gate(gate_env, "help")
    # Assert
    assert (outcome.code, outcome.stdout) == (2, "")


def test_symlink_at_the_log_path_is_refused_not_followed(gate_env):
    # Arrange
    target = gate_env.root / "elsewhere.log"
    target.write_text("")
    gate_env.log.parent.mkdir(parents=True)
    gate_env.log.symlink_to(target)
    # Act
    outcome = gate(gate_env, "help")
    # Assert
    assert (outcome.code, target.read_text()) == (2, "")


def test_submitted_job_id_survives_a_handle_storage_failure(gate_env):
    # Arrange: handle_dir is a file, so storing the handle fails after submit
    gate_env.handle_dir.rmdir()
    gate_env.handle_dir.write_text("")
    transport = Transport(Result("31337\n"))
    # Act
    outcome = gate(gate_env, "submit --profile tsubame --spec job.json", transport)
    # Assert
    assert (
        outcome.code,
        json.loads(outcome.stdout)["job"]["native_id"],
        "do not resubmit" in outcome.stderr,
    ) == (1, "31337", True)


def test_help_lists_every_allowed_verb(gate_env):
    # Arrange
    raw = "help"
    # Act
    outcome = gate(gate_env, raw)
    # Assert
    assert (outcome.code, [v for v in VERBS if f"  {v}" not in outcome.stdout]) == (
        0,
        [],
    )


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def test_tunnel_holds_until_the_max_duration_with_heartbeats(gate_env):
    # Arrange
    config = load_gate_config(gate_env.write_config(max_tunnel_seconds=5))
    clock, err, record = Clock(), io.StringIO(), {}
    # Act
    code = tunnel(config, stderr=err, record=record, clock=clock, sleep=clock.sleep)
    # Assert
    assert (code, record["tunnel"]["end"], err.getvalue().count("heartbeat")) == (
        0,
        "max duration reached",
        5,
    )


class ClosedPipe(io.StringIO):
    def write(self, text):
        raise BrokenPipeError


def test_tunnel_ends_when_the_client_is_gone(gate_env):
    # Arrange
    config = load_gate_config(gate_env.config)
    clock, record = Clock(), {}
    # Act
    tunnel(config, stderr=ClosedPipe(), record=record, clock=clock, sleep=clock.sleep)
    # Assert
    assert record["tunnel"]["end"] == "client disconnected"
