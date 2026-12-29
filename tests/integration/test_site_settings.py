"""Values of one site come from the environment or the user configuration.

Each command runs as its own process. `ssh` is a stand-in that notes its
arguments, so a command that must stop early is seen not to have asked.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

BASE = ("ci.base", "SCITEX_HPC_CI_BASE")
ACCOUNT = ("ci.account", "SCITEX_HPC_CI_ACCOUNT")
PATHS = ("quota.paths", "SCITEX_HPC_QUOTA_PATHS")
HINT = ("login_guard.quota_hint", "SCITEX_HPC_QUOTA_HINT")

BOOK = ["ci-runners", "book-supervisor"]
NEEDS = [
    (["ci-runners", "discover"], {}, BASE),
    (["ci-runners", "show-monitor"], {}, BASE),
    (["ci-runners", "watch"], {}, BASE),
    (["ci-runners", "exec-supervisor", "--overlap-jobid", "1"], {}, BASE),
    (BOOK, {}, BASE),
    ([*BOOK, "--ci-base", "/shared/ci"], {}, ACCOUNT),
    (["quota", "validate"], {}, PATHS),
    (["quota", "validate"], {"SCITEX_HPC_QUOTA_PATHS": ""}, PATHS),
    (["sentinel", "install"], {}, HINT),
    (["sentinel", "install", "--yes"], {}, HINT),
    (["sentinel", "show"], {}, HINT),
]

CONFIG = """\
ci:
  base: /shared/from-config/ci
  account: config-account
quota:
  paths: [/shared/one, /shared/two]
login_guard:
  quota_hint: show-quota 'my project' 100%
"""


@pytest.fixture
def site(tmp_path):
    """Run a command with a home of its own and an `ssh` that answers."""
    folder = tmp_path / "bin"
    folder.mkdir()
    ssh = folder / "ssh"
    ssh.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$*" >> "{tmp_path}/ssh-calls"\n'
        'case "$*" in\n'
        '  *"df -i"*) echo "fs 100 10 90 10% /shared" ;;\n'
        "  *) echo actions-runner-a ;;\n"
        "esac\n"
    )
    ssh.chmod(0o755)

    def run(argv, *, config=None, env=None):
        path = tmp_path / ".scitex" / "hpc" / "config.yaml"
        if config is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(config)
        return subprocess.run(
            [sys.executable, "-m", "scitex_hpc", *argv],
            capture_output=True,
            text=True,
            timeout=60,
            cwd=tmp_path,
            env={
                **os.environ,
                "HOME": str(tmp_path),
                "PATH": f"{folder}{os.pathsep}{os.environ['PATH']}",
                **(env or {}),
            },
        )

    run.calls = tmp_path / "ssh-calls"
    return run


def _plan(result):
    """The JSON plan inside the text of a dry run."""
    text = result.stdout
    return json.JSONDecoder().raw_decode(text[text.index("{") :])[0]


@pytest.mark.parametrize("argv,env,names", NEEDS)
def test_a_missing_value_is_named_both_ways(site, argv, env, names):
    # Arrange
    key, variable = names
    # Act
    result = site(argv, env=env)
    # Assert
    assert key in result.stderr and variable in result.stderr


@pytest.mark.parametrize("argv,env,names", NEEDS)
def test_a_missing_value_stops_with_exit_code_2(site, argv, env, names):
    # Arrange
    expected = 2
    # Act
    result = site(argv, env=env)
    # Assert
    assert result.returncode == expected


@pytest.mark.parametrize("argv,env,names", NEEDS)
def test_a_missing_value_stops_before_the_site_is_asked(site, argv, env, names):
    # Arrange
    calls = site.calls
    # Act
    site(argv, env=env)
    # Assert
    assert not calls.exists()


@pytest.mark.parametrize("command", ["discover", "book-supervisor"])
def test_help_needs_no_site_value(site, command):
    # Arrange
    argv = ["ci-runners", command, "--help"]
    # Act
    result = site(argv)
    # Assert
    assert result.returncode == 0 and "SCITEX_HPC_CI_BASE" in result.stdout


def test_ci_base_comes_from_the_config(site):
    # Arrange
    argv = ["ci-runners", "discover", "--json"]
    # Act
    result = site(argv, config=CONFIG)
    # Assert
    assert json.loads(result.stdout)[0]["dir"].startswith("/shared/from-config/ci/")


def test_the_environment_wins_over_the_config(site):
    # Arrange
    env = {"SCITEX_HPC_CI_BASE": "/shared/from-env/ci"}
    # Act
    result = site(["ci-runners", "discover", "--json"], config=CONFIG, env=env)
    # Assert
    assert json.loads(result.stdout)[0]["dir"].startswith("/shared/from-env/ci/")


def test_an_option_wins_over_the_environment(site):
    # Arrange
    argv = ["ci-runners", "discover", "--json", "--ci-base", "/shared/from-option"]
    # Act
    result = site(argv, env={"SCITEX_HPC_CI_BASE": "/shared/from-env"})
    # Assert
    assert json.loads(result.stdout)[0]["dir"].startswith("/shared/from-option/")


def test_an_explicit_config_file_is_read_instead(site, tmp_path):
    # Arrange
    other = tmp_path / "other.yaml"
    other.write_text("ci:\n  base: /shared/other-file\n")
    # Act
    result = site(
        ["ci-runners", "discover", "--json"],
        config=CONFIG,
        env={"SCITEX_HPC_CONFIG": str(other)},
    )
    # Assert
    assert json.loads(result.stdout)[0]["dir"].startswith("/shared/other-file/")


def test_the_account_comes_from_the_config(site):
    # Arrange
    argv = BOOK
    # Act
    result = site(argv, config=CONFIG)
    # Assert
    assert _plan(result)["account"] == "config-account"


def test_the_account_comes_from_the_environment(site):
    # Arrange
    env = {"SCITEX_HPC_CI_ACCOUNT": "env-account"}
    # Act
    result = site(BOOK, config=CONFIG, env=env)
    # Assert
    assert _plan(result)["account"] == "env-account"


def test_quota_checks_every_path_of_the_config(site):
    # Arrange
    argv = ["quota", "validate", "--host", "hpc1", "--json"]
    # Act
    result = site(argv, config=CONFIG)
    # Assert
    rows = json.loads(result.stdout)["paths"]
    assert [row["path"] for row in rows] == ["/shared/one", "/shared/two"]


def test_quota_paths_in_the_environment_are_separated_by_colons(site):
    # Arrange
    env = {"SCITEX_HPC_QUOTA_PATHS": "/shared/three:/shared/four"}
    # Act
    result = site(["quota", "validate", "--host", "hpc1", "--json"], env=env)
    # Assert
    rows = json.loads(result.stdout)["paths"]
    assert [row["path"] for row in rows] == ["/shared/three", "/shared/four"]


def test_the_quota_hint_is_written_into_the_guard(site):
    # Arrange
    argv = ["sentinel", "show"]
    # Act
    result = site(argv, config=CONFIG)
    # Assert
    assert "#   show-quota 'my project' 100%\n" in result.stdout


def test_the_guard_prints_the_hint_as_it_was_written(site, tmp_path):
    # Arrange
    guard = tmp_path / "guard.sh"
    guard.write_text(site(["sentinel", "show"], config=CONFIG).stdout)
    script = (
        "uname() { echo spartan-login1; }\n"
        "unset SLURM_JOB_ID SLURM_JOBID\n"
        f'. "{guard}"\ndu /data/x\n'
    )
    # Act
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    # Assert
    assert "walking:  show-quota 'my project' 100%\n" in result.stderr


def test_an_unreadable_config_is_named_not_called_missing(site):
    # Arrange
    broken = "ci: [unclosed\n"
    # Act
    result = site(["ci-runners", "discover"], config=broken)
    # Assert
    assert result.returncode == 2 and "cannot read" in result.stderr


def test_a_section_that_is_no_mapping_counts_as_missing(site):
    # Arrange
    config = "ci: /shared/ci\n"
    # Act
    result = site(["ci-runners", "discover"], config=config)
    # Assert
    assert result.returncode == 2 and "ci.base" in result.stderr
