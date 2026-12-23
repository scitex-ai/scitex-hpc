"""The ledger says "reused" only when the command really went over the shared connection.

A small ``ssh`` / ``scp`` program first on PATH answers in the real one's form
(``-O check``, ``-G``, a command) and writes every call to a file.
"""

from __future__ import annotations

import os

import pytest

from scitex_hpc.site_policy import Ledger
from scitex_hpc.site_policy._enforce import copy_from, exec_remote
from scitex_hpc.site_policy._probe import shared_connection_options

PROGRAM = """#!/bin/bash
echo "${0##*/} $*" >> "$STAND_IN/calls"
case " $* " in
  *" -O check "*) [ -f "$STAND_IN/master" ]; exit ;;
  *" -G "*) case $* in *tsubame*) echo "hostname login.t4.gsic.titech.ac.jp" ;; *) echo "hostname ${!#}" ;; esac; echo "controlpath $STAND_IN/socket"; exit ;;
esac
case " $* " in
  *ControlPath=none*) echo own-login >> "$STAND_IN/lines" ;;
  *"ControlPath=$STAND_IN/socket"*) [ ! -f "$STAND_IN/silent" ] || exit 255 ;;
esac
echo done
"""


@pytest.fixture
def ssh(tmp_path):
    folder = tmp_path / "stand-in"
    folder.mkdir()
    for name in ("ssh", "scp"):
        (folder / name).write_text(PROGRAM)
        (folder / name).chmod(0o755)
    saved = {k: os.environ.get(k) for k in ("PATH", "STAND_IN")}
    os.environ.update(PATH=f"{folder}:{saved['PATH']}", STAND_IN=str(folder))
    yield folder
    for key, value in saved.items():
        os.environ.pop(key, None) if value is None else os.environ.update({key: value})


def _kinds():
    return [
        e["kind"] for e in Ledger("tsubame4").events() if e["kind"].startswith("ssh")
    ]


def _own_logins(ssh):
    lines = ssh / "lines"
    return len(lines.read_text().splitlines()) if lines.exists() else 0


def test_over_an_open_connection_the_command_is_reused_and_counted_so(ssh):
    # Arrange
    (ssh / "master").touch()
    # Act
    exec_remote("tsubame", "hostname")
    # Assert
    assert (_kinds(), _own_logins(ssh)) == (["ssh_reuse"], 0)


def test_without_an_open_connection_the_login_is_counted(ssh):
    # Arrange: no master
    # Act
    exec_remote("tsubame", "hostname")
    # Assert
    assert (_kinds(), _own_logins(ssh)) == (["ssh"], 1)


def test_a_master_that_does_not_answer_is_not_used(ssh):
    # Arrange: "-O check" says running, the line behind it is dead
    (ssh / "master").touch()
    (ssh / "silent").touch()
    # Act
    exec_remote("tsubame", "hostname")
    # Assert
    assert (_kinds(), _own_logins(ssh)) == (["ssh"], 1)


def test_a_reused_command_can_never_log_in_by_itself(ssh):
    # Arrange
    (ssh / "master").touch()
    # Act
    exec_remote("tsubame", "hostname")
    # Assert
    sent = [c for c in (ssh / "calls").read_text().splitlines() if "hostname" in c]
    assert sent and all("ProxyCommand=false" in c for c in sent)


def test_a_file_is_fetched_over_the_open_connection(ssh, tmp_path):
    # Arrange
    (ssh / "master").touch()
    # Act
    copy_from("tsubame", "a.out", str(tmp_path))
    # Assert
    assert (_kinds(), _own_logins(ssh)) == (["ssh_reuse"], 0)


def test_a_caller_who_wants_an_own_login_gets_and_pays_it(ssh):
    # Arrange
    (ssh / "master").touch()
    # Act
    exec_remote("tsubame", "hostname", ssh_opts=["-o", "ControlPath=none"])
    # Assert
    assert (_kinds(), _own_logins(ssh)) == (["ssh"], 1)


def test_a_host_outside_every_site_is_not_probed_for_a_connection(ssh):
    # Arrange
    (ssh / "master").touch()
    # Act
    exec_remote("my-workstation", "hostname")
    # Assert
    calls = (ssh / "calls").read_text()
    assert ("-O check" in calls, _kinds()) == (False, [])


def test_the_options_name_the_socket_of_the_open_connection(ssh):
    # Arrange
    (ssh / "master").touch()
    # Act
    options = shared_connection_options("tsubame")
    # Assert
    assert f"ControlPath={ssh}/socket" in options
