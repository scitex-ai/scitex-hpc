"""Run the actual pipe worker and its commands as local processes, without Slurm."""

from __future__ import annotations

import functools
import os
import subprocess
import sys
import time

import pytest

from scitex_hpc import places
from scitex_hpc.places._observe import read_answer

POOL = places.Pool("lab", ("small", "roomy"), partition="day")
NEED = places.Need(cpus=2, memory_mib=4096, gpus=1)
PYTHON = (sys.executable, "-I", "-B", "-S")
COPY = (*PYTHON, "-c", "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())")


def capacity(hosts):
    return [read_answer(host, _measure(host).stdout) for host in hosts]


def _measure(host):
    # Synthetic measurements in the same format as places.observe.
    n = {"small": 1, "roomy": 8}[host]
    return subprocess.run(
        [*PYTHON, "-c", f"print('{n} 0.25 32000 0.1 0')"],
        capture_output=True,
        text=True,
        check=True,
    )


def on_this_machine(argv):
    """Keep the submitted command intact. Only the allocation is left out."""
    split = argv.index("/usr/bin/python3")
    assert "--nodelist=roomy" in argv[:split]
    assert "--cpus-per-task=2" in argv[:split]
    assert "--mem=4096M" in argv[:split]
    assert "--partition=day" in argv[:split]
    assert "--gres=gpu:1" in argv[:split]
    assert "--nice=5000" in argv[:split]
    assert "--quit-on-interrupt" in argv[:split]
    return [sys.executable, *argv[split + 1 :]]


def send(data, command=COPY, *, launch=on_this_machine, wait_s=5, run_s=15):
    return places.pipe(
        command,
        data,
        NEED,
        POOL,
        priority="night",
        wait_s=wait_s,
        run_s=run_s,
        observer=capacity,
        launcher=launch,
    )


def error_of(kind, call):
    """Return what ``call`` raised; fail when it did not raise ``kind``."""
    with pytest.raises(kind) as caught:
        call()
    return caught.value


def with_source(body):
    # A fresh interpreter with the exact tree under test.
    return f"import sys; sys.path[:0] = {sys.path!r}\n" + body


@pytest.mark.parametrize("data", [b"", b"x", b"\xff\n\0\xfe\r\x80"])
def test_binary_round_trip(data):
    # Arrange
    expected = ("roomy", 0, data, b"")
    # Act
    result = send(data)
    # Assert
    assert (
        result.choice.host,
        result.exit_code,
        result.output,
        result.error_tail,
    ) == expected


def test_fifty_megabytes_round_trip():
    # Arrange
    data = bytes(range(250)) * 200_000
    # Act
    result = send(data)
    # Assert
    assert (len(data), result.output == data) == (50_000_000, True)


def test_command_that_writes_first_cannot_deadlock():
    # Arrange
    script = (
        "import sys; sys.stdout.buffer.write(b'y' * 200000); "
        "sys.stdout.flush(); sys.stdout.buffer.write(sys.stdin.buffer.read())"
    )
    # Act
    result = send(b"x" * 200000, (*PYTHON, "-c", script))
    # Assert
    assert result.output == b"y" * 200000 + b"x" * 200000


def test_diagnostics_cannot_repeat_the_stream(capfd):
    # Arrange
    data = b"invented-59874"
    script = "import sys; sys.stderr.buffer.write(sys.stdin.buffer.read()); print('ok')"
    # Act
    result = send(data, (*PYTHON, "-c", script))
    # Assert
    assert (
        result.output,
        bool(result.error_tail),
        data in result.error_tail,
        data in repr(result).encode(),
        capfd.readouterr(),
    ) == (b"ok\n", True, False, False, ("", ""))


def test_half_output_followed_by_failure_is_an_error(capfd):
    # Arrange
    script = (
        "import sys; part = sys.stdin.buffer.read(7); "
        "sys.stdout.buffer.write(part); sys.stderr.buffer.write(part); sys.exit(19)"
    )
    attempt = functools.partial(send, b"partial-stream", (*PYTHON, "-c", script))
    # Act
    error = error_of(places.PipeError, attempt)
    # Assert
    assert (error.exit_code, "partial" in str(error), capfd.readouterr()) == (
        19,
        False,
        ("", ""),
    )


def test_transport_drops_one_byte_but_exits_zero():
    # Arrange
    def cut(argv):
        # Relay the live start signal, then deliberately truncate the final frame.
        relay = (
            "import subprocess, sys\n"
            "p = subprocess.Popen(sys.argv[1:], stdin=sys.stdin.buffer, stdout=-1)\n"
            "sys.stdout.buffer.write(p.stdout.readline()); sys.stdout.flush()\n"
            "sys.stdout.buffer.write(p.stdout.read()[:-1]); sys.exit(p.wait())"
        )
        return [*PYTHON, "-c", relay, *on_this_machine(argv)]

    # Act
    attempt = functools.partial(send, b"synthetic", launch=cut)
    # Assert
    with pytest.raises(places.PipeError):
        attempt()


def test_never_started_job_times_out():
    # Arrange
    def wait(argv):
        return [*PYTHON, "-c", "import time; time.sleep(20)"]

    attempt = functools.partial(send, b"queued", launch=wait, wait_s=0.5)
    start = time.monotonic()
    # Act
    error = error_of(TimeoutError, attempt)
    elapsed = time.monotonic() - start
    # Assert
    assert ("no free machine" in str(error), elapsed < 4) == (True, True)


def test_started_command_hits_its_own_deadline():
    # Arrange
    command = (*PYTHON, "-c", "import time; time.sleep(20)")
    # Act
    attempt = functools.partial(send, b"started", command, run_s=0.5)
    # Assert
    with pytest.raises(TimeoutError, match="run_s"):
        attempt()


def test_pool_data_policy_prevents_submission():
    # Arrange
    need = places.Need(data="clinical")
    # Act
    attempt = functools.partial(
        places.pipe,
        COPY,
        b"data",
        need,
        POOL,
        wait_s=2,
        run_s=1,
        observer=capacity,
        launcher=on_this_machine,
    )
    # Assert
    with pytest.raises(places.PipeError, match="no free machine"):
        attempt()


def test_missing_input_never_reaches_the_filter():
    # Arrange
    def short_input(argv):
        forward = (
            "import subprocess, sys\n"
            "p = subprocess.Popen(sys.argv[1:], stdin=-1, stdout=-1)\n"
            "sys.stdout.buffer.write(p.stdout.readline()); sys.stdout.flush()\n"
            "out = p.communicate(sys.stdin.buffer.read()[:-1])[0]\n"
            "sys.stdout.buffer.write(out); sys.exit(p.returncode)"
        )
        return [*PYTHON, "-c", forward, *on_this_machine(argv)]

    # Act
    attempt = functools.partial(send, b"one byte missing", launch=short_input)
    # Assert
    with pytest.raises(places.PipeError):
        attempt()


def test_no_command_line_copy(capfd):
    # Arrange
    data = b"synthetic-148595"
    words = []

    def record(argv):
        words.extend(argv)
        return on_this_machine(argv)

    # Act
    result = send(data, launch=record)
    # Assert
    assert (
        result.output == data,
        bool(words),
        any(data in word.encode() for word in words),
        capfd.readouterr(),
    ) == (True, True, False, ("", ""))


def test_binary_cli_registered_as_pipe():
    # Arrange
    from scitex_hpc._cli._compute import compute
    from scitex_hpc._cli._places import compute_pipe

    # Act
    registered = compute.commands["pipe"]
    # Assert
    assert registered is compute_pipe


def test_binary_cli_offers_pipe_options():
    # Arrange
    from scitex_hpc._cli._places import compute_pipe

    # Act
    names = {option.name for option in compute_pipe.params}
    # Assert
    assert {"wait_s", "run_s", "command", "priority", "pool"} <= names


def test_the_submit_policy_is_applied_to_the_job(tmp_path):
    # Arrange
    policy = tmp_path / "hpc" / "policies"
    policy.mkdir(parents=True)
    (policy / "detached.yaml").write_text(
        "site: detached\n"
        "match:\n  hostnames: [roomy]\n"
        "rules:\n"
        "  submit_max_per_window: {value: 0, window_s: 3600}\n"
    )
    code = """
from scitex_hpc.site_policy._evaluate import PolicyViolation
import time
from scitex_hpc.places._pipe import _submission
try:
    with _submission("roomy", ["srun", "--nice=0", "/bin/cat"], time.monotonic()+5):
        raise AssertionError("submit limit ignored")
except PolicyViolation as exc:
    assert "submit_max_per_window" in str(exc)
    print("refused")
"""
    env = {
        "HOME": str(tmp_path),
        "SCITEX_DIR": str(tmp_path),
        "PATH": os.environ["PATH"],
    }
    # Act
    trial = subprocess.run(
        [*PYTHON, "-c", with_source(code)], env=env, capture_output=True, check=True
    )
    # Assert
    assert (trial.returncode, trial.stdout) == (0, b"refused\n")


def _wait_for_text(path, text, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if path.is_file() and path.read_text() == text:
            return True
        time.sleep(0.02)
    return False


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux launcher")
def test_dead_caller_withdraws_pending_job(tmp_path):
    # Arrange
    marker = tmp_path / "status"
    queued = """
import signal, sys, time
from pathlib import Path
def withdrawn(*_):
    Path(sys.argv[1]).write_text('withdrawn')
    sys.exit(0)

signal.signal(signal.SIGINT, withdrawn)
print('ready', flush=True)
time.sleep(6)
"""
    owner = """
import os, sys
from scitex_hpc.places._transport import _start
job = _start([sys.executable, "-I", "-B", "-S", "-c", sys.argv[1], sys.argv[2]])
assert job.stdout.readline() == b'ready\\n'
os._exit(0)
"""
    # Act
    proc = subprocess.run(
        [*PYTHON, "-c", with_source(owner), queued, str(marker)],
        capture_output=True,
        timeout=5,
        check=True,
    )
    withdrawn = _wait_for_text(marker, "withdrawn", 3)
    # Assert
    assert (proc.returncode, withdrawn) == (0, True), (
        "the queued launcher outlived its caller"
    )


def test_cannot_publish_received_stderr_on_command_failure():
    # Arrange
    script = "import sys;sys.stderr.buffer.write(sys.stdin.buffer.read());sys.exit(2)"
    attempt = functools.partial(send, b"hidden", (*PYTHON, "-c", script))
    # Act
    error = error_of(places.PipeError, attempt)
    # Assert
    assert (b"hidden" in error.error_tail, bool(error.error_tail)) == (False, True)


def test_stdout_contains_every_byte_once_with_a_successful_error_stream():
    # Arrange
    command = (
        "import sys; b=sys.stdin.buffer.read(); "
        "sys.stderr.buffer.write(b); sys.stdout.buffer.write(b)"
    )
    data = bytes(range(256)) * 1500
    # Act
    result = send(data, (*PYTHON, "-c", command))
    # Assert
    assert (
        result.output == data,
        len(result.error_tail) < 96,
        str(len(data)).encode() in result.error_tail,
    ) == (True, True, True)


def test_a_failed_transport_cannot_return_a_valid_frame():
    # Arrange
    def fail(argv):
        program = "import subprocess,sys; subprocess.run(sys.argv[1:],check=True); sys.exit(12)"
        return [*PYTHON, "-c", program, *on_this_machine(argv)]

    # Act
    attempt = functools.partial(send, b"complete", launch=fail)
    # Assert
    with pytest.raises(places.PipeError):
        attempt()


def test_single_shell_word_is_run():
    # Arrange
    command = "cat"
    # Act
    result = send(b"abc", command)
    # Assert
    assert result.output == b"abc"


def test_literal_argv_is_not_expanded():
    # Arrange
    command = (*PYTHON, "-c", "import sys;print(sys.argv[1])", "* $FAKE | cat")
    # Act
    result = send(b"", command)
    # Assert
    assert result.output == b"* $FAKE | cat\n"


@pytest.mark.parametrize("limit", [0, -1, float("nan"), float("inf")])
def test_bad_wait_deadline_is_refused(limit):
    # Arrange
    data = b"data"
    # Act
    attempt = functools.partial(send, data, wait_s=limit)
    # Assert
    with pytest.raises(ValueError):
        attempt()


@pytest.mark.parametrize("limit", [0, -1, float("nan"), float("inf")])
def test_bad_run_deadline_is_refused(limit):
    # Arrange
    data = b"data"
    # Act
    attempt = functools.partial(send, data, run_s=limit)
    # Assert
    with pytest.raises(ValueError):
        attempt()


def test_disconnection_exits_before_any_input_is_sent():
    # Arrange
    def disconnect(argv):
        return [*PYTHON, "-c", "import sys; sys.exit(7)"]

    # Act
    attempt = functools.partial(send, b"invented", launch=disconnect)
    # Assert
    with pytest.raises(places.PipeError):
        attempt()


def test_worker_disables_core_dumps_and_regular_file_data():
    # Arrange
    script = (
        "import resource as r; "
        "print(r.getrlimit(r.RLIMIT_CORE), r.getrlimit(r.RLIMIT_FSIZE))"
    )
    # Act
    result = send(b"", (*PYTHON, "-c", script))
    # Assert
    assert result.output == b"(0, 0) (0, 0)\n"


def test_no_input_or_success_on_an_empty_failed_command():
    # Arrange
    command = (*PYTHON, "-c", "import sys; sys.exit(37)")
    attempt = functools.partial(send, b"", command)
    # Act
    error = error_of(places.PipeError, attempt)
    # Assert
    assert (error.exit_code, "37" in str(error)) == (37, True)


def test_no_bytes_sent_before_the_start_ack():
    # Arrange
    def early(argv):
        source = (
            "import select, subprocess, sys\n"
            "if select.select([sys.stdin], [], [], 0.12)[0]: sys.exit(1)\n"
            "sys.exit(subprocess.call(sys.argv[1:]))"
        )
        return [*PYTHON, "-c", source, *on_this_machine(argv)]

    # Act
    result = send(b"ready", launch=early)
    # Assert
    assert result.output == b"ready"


@pytest.fixture(scope="module")
def pipe_help():
    code = """
from scitex_hpc._cli._root import main
raise SystemExit(main(["compute", "pipe", "--help"]))
"""
    return subprocess.run(
        [*PYTHON, "-c", with_source(code)], capture_output=True, check=True
    ).stdout


def test_top_level_compute_pipe_help(pipe_help):
    # Arrange
    options = (b"--wait-s", b"--run-s")
    # Act
    shown = tuple(option in pipe_help for option in options)
    # Assert
    assert shown == (True, True)


def test_compute_pipe_help_warns_about_unencrypted_bytes(pipe_help):
    # Arrange
    warning = "Slurm does not encrypt the bytes between machines by default."
    # Act
    text = " ".join(pipe_help.decode().split())
    # Assert
    assert warning in text
