"""The scripts take the values of a site from the environment, or stop.

Every script runs as its own process, in a home of its own and with stand-ins
for the programs that would reach outside the test's folder.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_PACKAGE = _ROOT / "src" / "scitex_hpc"
WRAPPER = _ROOT / ".github" / "ci" / "exec-in-sif.sh"
DUP_WATCH = _ROOT / "scripts" / "ci-runner-dup-watch.sh"
HEALTH = _ROOT / "scripts" / "ci-runner-health.sh"
POOLED = _ROOT / "scripts" / "ci-pooled-supervisor.sh"
CENSUS = _PACKAGE / "lock_census" / "index-lock-census.sh"
TP1 = _PACKAGE / "model_serve" / "experiments" / "qwen38-tp1-canary.sh"
CANARY = _PACKAGE / "model_serve" / "experiments" / "sglang-qwen38-canary.sh"

IN_JOB = {"SLURM_JOB_ID": "1", "SLURM_JOB_ACCOUNT": "example-account"}
# script, its argument, what is set, the variable that is not
NEEDS = [
    (HEALTH, "", {}, "CI_ROOT"),
    (DUP_WATCH, "", {"DUP_WATCH_LOG": "log"}, "CI_ROOT"),
    (DUP_WATCH, "", {"CI_ROOT": "ci"}, "DUP_WATCH_LOG"),
    (POOLED, "", IN_JOB, "CI_POOLED_ROOT"),
    (POOLED, "", {"CI_POOLED_ROOT": "pool"}, "SLURM_JOB_ACCOUNT"),
    (CENSUS, "", {}, "LOCK_CENSUS_PARENTS"),
    (TP1, "1m", IN_JOB, "SGLANG_BASE"),
    (CANARY, "baseline", IN_JOB, "SGLANG_BASE"),
    (CANARY, "baseline", {"BASE": "old-name"}, "SGLANG_BASE"),
]
_OURS = {name for *_, name in NEEDS} | {"SCITEX_CI_SHARED_ROOT", "BASE"}

# The pooled supervisor would work under /tmp; without the folder it ends at once.
# The first call made while it runs may tell it that its walltime is near.
MKDIR = """\
case "$*" in *.tracked*) [ -z "$TEST_WALLTIME" ] || kill -USR1 $PPID ;; esac
"""


@pytest.fixture
def run(tmp_path):
    """Run a script with stand-ins; `programs` maps a name to its shell body."""
    folder = tmp_path / "bin"
    folder.mkdir()

    def _run(script, *args, programs=None, **env):
        # `sleep` ends the script that called it: the watchers never end themselves.
        programs = {"sleep": "kill $PPID", **(programs or {})}
        if script == POOLED:
            programs["mkdir"] = MKDIR
        for name, body in programs.items():
            (folder / name).write_text(f"#!/bin/sh\n{body}\n")
            (folder / name).chmod(0o755)
        kept = {
            k: v
            for k, v in os.environ.items()
            if k not in _OURS and not k.startswith("SLURM_")
        }
        return subprocess.run(
            ["bash", str(script), *args],
            capture_output=True,
            text=True,
            timeout=20,
            cwd=tmp_path,
            env={
                **kept,
                "HOME": str(tmp_path),
                "PATH": f"{folder}{os.pathsep}{os.environ['PATH']}",
                **env,
            },
        )

    return _run


@pytest.mark.parametrize("script,arg,env,name", NEEDS)
def test_a_missing_variable_is_named(run, script, arg, env, name):
    # Arrange
    args = arg.split()
    # Act
    result = run(script, *args, **env)
    # Assert
    assert f"{name} not set" in result.stderr


@pytest.mark.parametrize("script,arg,env,name", NEEDS)
def test_a_missing_variable_stops_the_script(run, script, arg, env, name):
    # Arrange -- not 1: the lock census uses it for "locks found", a success
    stopped = (2, 78)
    # Act
    result = run(script, *arg.split(), **env)
    # Assert
    assert result.returncode in stopped


@pytest.mark.parametrize("script,arg", [(TP1, "1m"), (CANARY, "baseline")])
def test_the_canaries_look_below_sglang_base(run, tmp_path, script, arg):
    # Arrange
    base = str(tmp_path / "models")
    # Act
    result = run(script, arg, SGLANG_BASE=base, **IN_JOB)
    # Assert
    assert f"missing SGLang image: {base}/containers/" in result.stderr


def test_the_census_scans_the_given_parents(run, tmp_path):
    # Arrange
    (tmp_path / "repos" / "one" / ".git").mkdir(parents=True)
    env = {"LOCK_CENSUS_PARENTS": str(tmp_path / "repos")}
    # Act
    result = run(CENSUS, LOCK_CENSUS_ALARM_CMD="/bin/true", **env)
    # Assert
    assert result.returncode == 0 and "scanned=1" in result.stdout


def test_the_health_check_looks_below_ci_root(run, tmp_path):
    # Arrange
    root = str(tmp_path / "no-such-folder")
    # Act
    result = run(HEALTH, CI_ROOT=root)
    # Assert
    assert f"runner root not found: {root}" in result.stderr


@pytest.fixture
def watch_log(run, tmp_path):
    """What dup-watch writes when a runner gets a second listener."""
    listener = "/x/actions-runner-a/bin/Runner.Listener"
    pgrep = (
        'case "$1" in -f) printf "1\\n2\\n"; exit ;; esac\n'
        f'[ -e primed ] && echo "999999 {listener}"\n'
        "touch primed"
    )

    def _log(*outputs):
        for age, (name, text) in enumerate(outputs):
            (tmp_path / name).write_text(text)
            os.utime(tmp_path / name, (1_000_000 - age, 1_000_000 - age))
        env = {"CI_ROOT": "ci", "DUP_WATCH_LOG": "log"}
        run(DUP_WATCH, programs={"pgrep": pgrep}, **env)
        return (tmp_path / "log").read_text()

    return _log


def test_dup_watch_quotes_the_newest_job_output(watch_log):
    # Arrange
    newest, older = ("slurm-7.out", "new line\n"), ("slurm-9.out", "old line\n")
    # Act
    log = watch_log(newest, older)
    # Assert
    assert "new line" in log and "old line" not in log


def test_dup_watch_says_so_when_there_is_no_job_output(watch_log):
    # Arrange
    outputs = ()
    # Act
    log = watch_log(*outputs)
    # Assert
    assert "supervisor log tail\n    (unreadable)" in log


def test_the_pooled_supervisor_names_no_account():
    # Arrange
    text = POOLED.read_text()
    # Act
    directives = [ln for ln in text.splitlines() if ln.startswith("#SBATCH")]
    # Assert
    assert directives and not any("account" in ln for ln in directives)


def test_the_pooled_supervisor_runs_when_both_values_are_there(run):
    # Arrange
    env = {"CI_POOLED_ROOT": "pool", **IN_JOB}
    # Act
    result = run(POOLED, **env)
    # Assert
    assert "launched keepalive loops" in result.stderr


def test_the_pooled_supervisor_resubmits_to_the_same_account(run, tmp_path):
    # Arrange -- the script names none, so a bare `sbatch` would take the default
    programs = {"sbatch": f'echo "$@" > "{tmp_path}/submitted"'}
    env = {"CI_POOLED_ROOT": "pool", "TEST_WALLTIME": "1", **IN_JOB}
    # Act
    run(POOLED, programs=programs, **env)
    # Assert
    submitted = (tmp_path / "submitted").read_text().split()
    assert submitted == ["--account=example-account", str(POOLED)]


@pytest.fixture
def wrapper(run, tmp_path):
    """Run the CI wrapper; the stand-in shows what apptainer would be given."""
    (tmp_path / "ci.sif").touch()
    show = 'echo "tmp=$APPTAINER_TMPDIR"\necho "args=$*"'

    def _wrapper(**env):
        return run(
            WRAPPER,
            "inner.sh",
            programs={"apptainer": show},
            SCITEX_CI_SIF=str(tmp_path / "ci.sif"),
            SCITEX_CI_APPTAINER="",
            TMPDIR=str(tmp_path / "local"),
            **env,
        )

    return _wrapper


def test_the_wrapper_says_that_it_uses_a_local_folder(wrapper):
    # Arrange
    expected = "SCITEX_CI_SHARED_ROOT not set: using node-local temp\n"
    # Act
    result = wrapper()
    # Assert
    assert result.stderr == expected


def test_the_wrapper_keeps_local_temp_without_a_shared_root(wrapper, tmp_path):
    # Arrange
    expected = f"tmp={tmp_path}/local/apptainer-tmp\n"
    # Act
    result = wrapper()
    # Assert
    assert expected in result.stdout and "--bind" not in result.stdout


def test_the_wrapper_uses_and_binds_the_shared_root(wrapper, tmp_path):
    # Arrange
    root = tmp_path / "shared"
    root.mkdir()
    # Act
    out = wrapper(SCITEX_CI_SHARED_ROOT=str(root)).stdout
    # Assert
    assert f"tmp={root}/ci/apptainer-tmp\n" in out and f"--bind {root} " in out


def test_the_wrapper_stops_when_the_shared_root_is_not_there(wrapper, tmp_path):
    # Arrange
    root = str(tmp_path / "gone")
    # Act
    result = wrapper(SCITEX_CI_SHARED_ROOT=root)
    # Assert
    assert result.returncode == 1 and "SCITEX_CI_SHARED_ROOT" in result.stdout


def test_the_alarm_unit_starts_from_the_home_of_its_user():
    # Arrange
    unit = _PACKAGE / "systemd_alarm" / "scitex-unit-failed@.service"
    # Act
    starts = [ln for ln in unit.read_text().splitlines() if ln.startswith("ExecStart=")]
    # Assert
    assert [ln.split()[0] for ln in starts] == [
        "ExecStart=%h/.local/bin/scitex-ci-alarm"
    ]


def test_the_shipped_guard_is_what_the_renderer_writes():
    # Arrange
    from scitex_hpc.login_guard import SPARTAN_PROFILE, render_guard

    sample = SPARTAN_PROFILE.replace(quota_hint_cmd="<login_guard.quota_hint>")
    # Act
    shipped = (_PACKAGE / "login_guard" / "login-guard.sh").read_text()
    # Assert
    assert shipped == render_guard(sample)
