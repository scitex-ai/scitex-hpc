"""Reading a machine's own answer."""

import subprocess
from dataclasses import dataclass

import pytest

from scitex_hpc.places import observe


@dataclass
class Answer:
    stdout: str = ""
    returncode: int = 0


def test_load_memory_disk_and_free_gpus_are_read():
    # Arrange
    def ask(host, command):
        return Answer("32\n35.31\n64000\n47.5\n12\n9000\n")

    # Act
    (seen,) = observe(["one"], runner=ask)
    # Assert
    assert (seen.cpus, seen.load, seen.memory_mib, seen.disk_stall, seen.gpus, seen.gpus_free) == (
        32,
        35.31,
        64000,
        47.5,
        2,
        1,
    )


def test_a_kernel_without_the_disk_measure_does_not_count_as_busy():
    # Arrange
    def ask(host, command):
        return Answer("32\n1.0\n64000\n-\n")

    # Act
    (seen,) = observe(["one"], runner=ask)
    # Assert
    assert (seen.problem, seen.disk_stall, seen.disk_busy) == (None, None, False)


def refuse(host, command):
    raise TimeoutError


@pytest.mark.parametrize(
    "ask",
    [refuse, lambda h, c: Answer("", 255), lambda h, c: Answer("no such thing")],
)
def test_a_machine_without_usable_answer_has_a_problem(ask):
    # Arrange
    hosts = ["one"]
    # Act
    (seen,) = observe(hosts, runner=ask)
    # Assert
    assert seen.problem


def test_a_broken_gpu_driver_leaves_the_machine_usable_for_cpu_work(tmp_path):
    # Arrange
    tool = tmp_path / "nvidia-smi"
    tool.write_text("#!/bin/bash\necho 'Failed to initialize NVML'; exit 18\n")
    tool.chmod(0o755)

    def ask(host, command):
        return subprocess.run(
            ["/bin/bash", "-c", f"PATH={tmp_path}:$PATH; {command}"],
            capture_output=True,
            text=True,
        )

    # Act
    (seen,) = observe(["one"], runner=ask)
    # Assert
    assert (seen.problem, seen.gpus, seen.cpus > 0) == (None, 0, True)
