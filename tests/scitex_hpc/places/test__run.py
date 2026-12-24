"""The whole way with a folder on this disk in place of the other machine."""

import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from scitex_hpc.places import LEFT_OUT, Need, Pool, run

POOL = Pool("own", ("one",))


@dataclass
class Machine:
    """Runs what it is asked in its own home; Slurm is left out of the command."""

    home: Path
    sync_code: int = 0
    slow_to_remove: bool = False
    launched: list = field(default_factory=list)

    def ask(self, host, command):
        if command.startswith("nproc"):
            return subprocess.CompletedProcess([], 0, "8\n0.5\n16000\n0.3\n", "")
        if self.slow_to_remove and command.startswith("rm "):
            raise subprocess.TimeoutExpired(command, 600)
        return subprocess.run(
            ["bash", "-c", command], cwd=self.home, capture_output=True, text=True
        )

    def sync(self, host, local, remote, *, direction, exclude=()):
        ends = [local, f"{self.home}/{remote}"]
        if direction == "pull":
            ends.reverse()
        left_out = [f"--exclude={pattern}" for pattern in exclude]
        done = subprocess.run(["rsync", "-a", *left_out, *ends])
        return subprocess.CompletedProcess([], self.sync_code or done.returncode)

    def launch(self, argv, stdin=None):
        self.launched.append(argv)
        start = argv[-1].split(" && ", 1)[1].replace("$HOME", str(self.home))
        return subprocess.run(["bash", "-c", start], stdin=stdin)

    def leftovers(self):
        return list((self.home / ".cache/scitex-hpc/runs").glob("*"))


@pytest.fixture
def place(tmp_path):
    machine, project = Machine(tmp_path / "home"), tmp_path / "project"
    machine.home.mkdir()
    (project / "secrets").mkdir(parents=True)
    (project / "secrets" / "a.key").write_text("x")
    (project / "in.txt").write_text("7")
    return machine, project


def go(machine, project, *command, **more):
    return run(
        POOL,
        Need(),
        project,
        command,
        runner=machine.ask,
        syncer=machine.sync,
        launcher=machine.launch,
        **more,
    )


def error_of(machine, project, *command, **more):
    try:
        go(machine, project, *command, **more)
    except (RuntimeError, ValueError) as exc:
        return type(exc), str(exc)


def test_results_come_back_and_nothing_stays_there(place):
    # Arrange
    machine, project = place
    work = "mkdir out && cat in.txt > out/in.txt"
    # Act
    result = go(machine, project, work, collect=["out"])
    # Assert
    assert (
        result.exit_code,
        (project / "out/in.txt").read_text(),
        machine.leftovers(),
    ) == (0, "7", [])


def test_results_come_back_when_the_command_fails(place):
    # Arrange
    machine, project = place
    work = "mkdir out && echo bad > out/report; exit 3"
    # Act
    result = go(machine, project, work, collect=["out"])
    # Assert
    assert (result.exit_code, (project / "out/report").read_text()) == (3, "bad\n")


def test_a_copy_that_cannot_be_removed_does_not_hide_the_result(place):
    # Arrange
    machine, project = place
    machine.slow_to_remove = True
    # Act
    result = go(machine, project, "exit 3")
    # Assert
    assert (result.exit_code, [Path(result.left_behind).name]) == (
        3,
        [path.name for path in machine.leftovers()],
    )


def test_secrets_are_not_sent(place):
    # Arrange
    machine, project = place
    # Act
    result = go(machine, project, "test ! -e secrets")
    # Assert
    assert (result.exit_code, "secrets" in LEFT_OUT) == (0, True)


def test_the_template_of_the_settings_is_sent_without_the_settings(place):
    # Arrange
    machine, project = place
    for name in (".env", ".env.local", ".env.example"):
        (project / name).write_text("A=1")
    # Act
    result = go(machine, project, "mkdir out && ls -A | grep env > out/names", collect=["out"])
    # Assert
    assert (result.exit_code, (project / "out/names").read_text()) == (
        0,
        ".env.example\n",
    )


def test_nothing_runs_when_the_folder_did_not_arrive(place):
    # Arrange
    machine, project = place
    machine.sync_code = 23
    # Act
    error = error_of(machine, project, "true")
    # Assert
    assert (error, machine.launched, machine.leftovers()) == (
        (RuntimeError, "The folder did not reach one"),
        [],
        [],
    )


@pytest.mark.parametrize("path", ["/etc", "../x", "~/x", "a b", ""])
def test_only_folders_inside_the_sent_folder_come_back(place, path):
    # Arrange
    machine, project = place
    # Act
    error = error_of(machine, project, "true", collect=[path])
    # Assert
    assert (error[0], machine.launched) == (ValueError, [])


def test_results_that_did_not_come_back_are_said_and_leave_no_empty_folder(place):
    # Arrange
    machine, project = place
    # Act
    error = error_of(machine, project, "true", collect=["out"])
    # Assert
    assert (error, (project / "out").exists()) == (
        (
            RuntimeError,
            "The command ended with 0, but these did not come back: out",
        ),
        False,
    )


@pytest.mark.parametrize(
    "more,expected",
    [({}, "--nice=1000"), ({"priority": "urgent"}, "--nice=0"), ({"priority": "night"}, "--nice=5000")],
)
def test_slurm_gets_the_level_of_urgency(place, more, expected):
    # Arrange
    machine, project = place
    # Act
    go(machine, project, "true", **more)
    # Assert
    assert expected in machine.launched[0]


def test_an_unknown_level_is_refused_before_anything_is_sent(place):
    # Arrange
    machine, project = place
    # Act
    error = error_of(machine, project, "true", priority="now")
    # Assert
    assert (error[0], machine.launched) == (ValueError, [])


def test_slurm_gets_the_machine_the_limits_and_a_full_shell_path(place):
    # Arrange
    machine, project = place
    expected = {"--nodelist=one", "--cpus-per-task=1", "--mem=4096M", "/bin/bash"}
    # Act
    go(machine, project, "true")
    # Assert
    assert expected <= set(machine.launched[0])
