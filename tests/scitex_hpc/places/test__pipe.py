"""Run the actual pipe worker and its commands as local processes, without Slurm."""

from __future__ import annotations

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


@pytest.mark.parametrize("data", [b"", b"x", b"\xff\n\0\xfe\r\x80"])
def test_binary_round_trip(data):
    result = send(data)
    assert result.choice.host == "roomy"
    assert result.exit_code == 0
    assert result.output == data
    assert result.error_tail == b""


def test_fifty_megabytes():
    data = bytes(range(250)) * 200_000
    assert len(data) == 50_000_000
    assert send(data).output == data


def test_command_that_writes_first_cannot_deadlock():
    script = (
        "import sys; sys.stdout.buffer.write(b'y' * 200000); "
        "sys.stdout.flush(); sys.stdout.buffer.write(sys.stdin.buffer.read())"
    )
    assert (
        send(b"x" * 200000, (*PYTHON, "-c", script)).output
        == b"y" * 200000 + b"x" * 200000
    )


def test_diagnostics_cannot_repeat_the_stream(capfd):
    data = b"invented-59874"
    script = "import sys; sys.stderr.buffer.write(sys.stdin.buffer.read()); print('ok')"
    result = send(data, (*PYTHON, "-c", script))
    assert result.output == b"ok\n"
    assert result.error_tail and data not in result.error_tail
    assert data not in repr(result).encode()
    assert capfd.readouterr() == ("", "")


def test_half_output_followed_by_failure_is_an_error(capfd):
    script = (
        "import sys; part = sys.stdin.buffer.read(7); "
        "sys.stdout.buffer.write(part); sys.stderr.buffer.write(part); sys.exit(19)"
    )
    with pytest.raises(places.PipeError) as exc:
        send(b"partial-stream", (*PYTHON, "-c", script))
    assert exc.value.exit_code == 19
    assert "partial" not in str(exc.value)
    assert capfd.readouterr() == ("", "")


def test_transport_drops_one_byte_but_exits_zero():
    def cut(argv):
        # Relay the live start signal, then deliberately truncate the final frame.
        relay = (
            "import subprocess, sys\n"
            "p = subprocess.Popen(sys.argv[1:], stdin=sys.stdin.buffer, stdout=-1)\n"
            "sys.stdout.buffer.write(p.stdout.readline()); sys.stdout.flush()\n"
            "sys.stdout.buffer.write(p.stdout.read()[:-1]); sys.exit(p.wait())"
        )
        return [*PYTHON, "-c", relay, *on_this_machine(argv)]

    with pytest.raises(places.PipeError):
        send(b"synthetic", launch=cut)


def test_never_started():
    def wait(argv):
        return [*PYTHON, "-c", "import time; time.sleep(20)"]

    start = time.monotonic()
    with pytest.raises(TimeoutError, match="no free machine"):
        send(b"queued", launch=wait, wait_s=0.5)
    assert time.monotonic() - start < 4


def test_started_command_hits_its_own_deadline():
    with pytest.raises(TimeoutError, match="run_s"):
        send(b"started", (*PYTHON, "-c", "import time; time.sleep(20)"), run_s=0.5)


def test_pool_data_policy_prevents_submission():
    with pytest.raises(places.PipeError, match="no free machine"):
        places.pipe(
            COPY,
            b"data",
            places.Need(data="clinical"),
            POOL,
            wait_s=2,
            run_s=1,
            observer=capacity,
            launcher=on_this_machine,
        )


def test_missing_input_never_reaches_the_filter():
    def short_input(argv):
        forward = (
            "import subprocess, sys\n"
            "p = subprocess.Popen(sys.argv[1:], stdin=-1, stdout=-1)\n"
            "sys.stdout.buffer.write(p.stdout.readline()); sys.stdout.flush()\n"
            "out = p.communicate(sys.stdin.buffer.read()[:-1])[0]\n"
            "sys.stdout.buffer.write(out); sys.exit(p.returncode)"
        )
        return [*PYTHON, "-c", forward, *on_this_machine(argv)]

    with pytest.raises(places.PipeError):
        send(b"one byte missing", launch=short_input)


def test_no_command_line_copy(capfd):
    data = b"synthetic-148595"

    def check(argv):
        assert all(data not in word.encode() for word in argv)
        return on_this_machine(argv)

    assert send(data, launch=check).output == data
    assert capfd.readouterr() == ("", "")


def test_binary_cli_registered():
    from scitex_hpc._cli._compute import compute
    from scitex_hpc._cli._places import compute_pipe

    assert compute.commands["pipe"] is compute_pipe
    assert {"wait_s", "run_s", "command", "priority", "pool"} <= {
        option.name for option in compute_pipe.params
    }


def test_the_submit_policy_is_applied_to_the_job(tmp_path):
    import os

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
    trial = subprocess.run(
        [*PYTHON, "-c", _with_source(code)],
        env={
            "HOME": str(tmp_path),
            "SCITEX_DIR": str(tmp_path),
            "PATH": os.environ["PATH"],
        },
        capture_output=True,
        check=True,
    )
    assert trial.returncode == 0 and trial.stdout == b"refused\n"


def _with_source(body):
    # A fresh interpreter with the exact tree under test.
    return f"import sys; sys.path[:0] = {sys.path!r}\n" + body


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux launcher")
def test_dead_caller_withdraws_pending_job(tmp_path):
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
    proc = subprocess.run(
        [*PYTHON, "-c", _with_source(owner), queued, str(marker)],
        capture_output=True,
        timeout=5,
        check=True,
    )
    assert proc.returncode == 0
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if marker.is_file() and marker.read_text() == "withdrawn":
            return
        time.sleep(0.02)
    pytest.fail("the queued launcher outlived its caller")


def test_cannot_publish_received_stderr_on_command_failure():
    with pytest.raises(places.PipeError) as err:
        script = (
            "import sys;sys.stderr.buffer.write(sys.stdin.buffer.read());sys.exit(2)"
        )
        send(b"hidden", (*PYTHON, "-c", script))
    assert b"hidden" not in err.value.error_tail
    assert err.value.error_tail


def test_stdout_contains_every_byte_once_with_a_successful_error_stream():
    command = (
        "import sys; b=sys.stdin.buffer.read(); "
        "sys.stderr.buffer.write(b); sys.stdout.buffer.write(b)"
    )
    data = bytes(range(256)) * 1500
    result = send(data, (*PYTHON, "-c", command))
    assert result.output == data and len(result.error_tail) < 96
    assert str(len(data)).encode() in result.error_tail


def test_a_failed_transport_cannot_return_a_valid_frame():
    def fail(argv):
        program = "import subprocess,sys; subprocess.run(sys.argv[1:],check=True); sys.exit(12)"
        return [*PYTHON, "-c", program, *on_this_machine(argv)]

    with pytest.raises(places.PipeError):
        send(b"complete", launch=fail)


def test_single_shell_word_and_literal_argv():
    assert send(b"abc", "cat").output == b"abc"
    command = (*PYTHON, "-c", "import sys;print(sys.argv[1])", "* $FAKE | cat")
    assert send(b"", command).output == b"* $FAKE | cat\n"


@pytest.mark.parametrize("limit", [0, -1, float("nan"), float("inf")])
def test_bad_deadlines_are_refused_before_observation(limit):
    with pytest.raises(ValueError):
        send(b"data", wait_s=limit)
    with pytest.raises(ValueError):
        send(b"data", run_s=limit)


def test_disconnection_exits_before_any_input_is_sent():
    def disconnect(argv):
        return [*PYTHON, "-c", "import sys; sys.exit(7)"]

    with pytest.raises(places.PipeError):
        send(b"invented", launch=disconnect)


def test_worker_disables_core_dumps_and_regular_file_data():
    script = (
        "import resource as r; "
        "print(r.getrlimit(r.RLIMIT_CORE), r.getrlimit(r.RLIMIT_FSIZE))"
    )
    assert send(b"", (*PYTHON, "-c", script)).output == b"(0, 0) (0, 0)\n"


def test_no_input_or_success_on_an_empty_failed_command():
    with pytest.raises(places.PipeError) as exc:
        send(b"", (*PYTHON, "-c", "import sys; sys.exit(37)"))
    assert exc.value.exit_code == 37
    assert "37" in str(exc.value)


def test_no_bytes_sent_before_the_start_ack():
    def early(argv):
        source = (
            "import select, subprocess, sys\n"
            "if select.select([sys.stdin], [], [], 0.12)[0]: sys.exit(1)\n"
            "sys.exit(subprocess.call(sys.argv[1:]))"
        )
        return [*PYTHON, "-c", source, *on_this_machine(argv)]

    assert send(b"ready", launch=early).output == b"ready"


def test_top_level_compute_pipe_help():
    code = """
from scitex_hpc._cli._root import main
raise SystemExit(main(["compute", "pipe", "--help"]))
"""
    p = subprocess.run(
        [*PYTHON, "-c", _with_source(code)], capture_output=True, check=True
    )
    assert b"--wait-s" in p.stdout and b"--run-s" in p.stdout
