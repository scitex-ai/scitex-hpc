"""push-code, post-fetch chgrp and the owner-only directory check.

Real policy, real files, real audit log. Only the SSH transport is replaced by
a recorder (the runner/syncer injection the other gate tests use); one test
runs a real local rsync through ``scitex_ssh.sync_dir``.
"""

from __future__ import annotations

import functools
import io
import json
import os
import shutil
import subprocess
from dataclasses import dataclass

import pytest
from scitex_ssh import sync_dir

from scitex_hpc.gate import GateConfigError, load_gate_config, run_gate
from scitex_hpc.scheduler import ComputeClient, load_profile
from scitex_hpc.scheduler._models import group_name


@dataclass
class Result:
    stdout: str = ""
    returncode: int = 0
    stderr: str = ""


class Transport:
    """Records SSH commands and rsync calls; SSH replies come from a script."""

    def __init__(self, *results, sync_code=0):
        self.results, self.calls, self.syncs = list(results), [], []
        self.sync_code = sync_code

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
        return Result(returncode=self.sync_code)


def gate(env, raw, transport):
    out, err = io.StringIO(), io.StringIO()
    code = run_gate(
        raw,
        config_path=env.config,
        environ={"SSH_CONNECTION": "127.0.0.1 50000 127.0.0.1 22"},
        stdin=io.BytesIO(b""),
        stdout=out,
        stderr=err,
        client_factory=transport.factory,
        syncer=transport.syncer,
    )
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def code_src(gate_env):
    src = gate_env.root / "code-copy"
    (src / "data").mkdir(parents=True)
    src.chmod(0o700)
    (src / "run.py").write_text("print('job')\n")
    (src / "data" / "big.bin").write_text("x")
    return src


def with_profile(env, **policy):
    env.write_config(profiles={"tsubame": policy})


CODE = {"code_dst": "~/proj/scitex-on-tsubame"}


# ---------------------------------------------------------------- push-code


def test_push_code_rsyncs_the_configured_dirs_only(gate_env, code_src):
    # Arrange
    with_profile(
        gate_env,
        code_src=str(code_src),
        code_excludes=["data/", "outputs", ".git"],
        **CODE,
    )
    transport = Transport()
    # Act
    code, out, _ = gate(gate_env, "push-code --profile tsubame", transport)
    record = gate_env.log_records()[-1]
    # Assert
    assert (code, transport.syncs, record["decision"], record["push_code"]) == (
        0,
        [
            (
                "tsubame-test",
                str(code_src) + "/",
                "proj/scitex-on-tsubame/",
                {
                    "direction": "push",
                    "exclude": ("data/", "outputs", ".git"),
                    "delete": False,
                    "extra_opts": ("--safe-links",),
                },
            )
        ],
        "allow",
        {
            "src": str(code_src),
            "dst": "~/proj/scitex-on-tsubame",
            "delete": False,
            "excludes": ["data/", "outputs", ".git"],
        },
    )


def test_push_code_uses_delete_only_when_configured(gate_env, code_src):
    # Arrange
    with_profile(gate_env, code_src=str(code_src), code_delete=True, **CODE)
    transport = Transport()
    # Act
    code, _, _ = gate(gate_env, "push-code --profile tsubame", transport)
    # Assert
    assert (code, transport.syncs[0][3]["delete"]) == (0, True)


def test_push_code_is_refused_without_code_config(gate_env):
    # Arrange: the default fixture config has no profiles: section
    transport = Transport()
    # Act
    code, _, err = gate(gate_env, "push-code --profile tsubame", transport)
    record = gate_env.log_records()[-1]
    # Assert
    assert (code, transport.syncs, record["decision"], "code_src" in err) == (
        2,
        [],
        "deny",
        True,
    )


@pytest.mark.parametrize(
    "raw",
    [
        "push-code --profile tsubame --src /etc",
        "push-code --profile tsubame --code-dst /tmp/x",
        "push-code --profile tsubame /etc/passwd",
        "push-code --profile tsubame --dest x",
        "push-code --profile tsubame --profile tsubame",
        "push-code --profile=tsubame",
        "push-code",
        "push-code --profile other",
        "push-code --profile tsubame; cat ~/.ssh/id_ed25519",
        "push-code --profile tsubame && id",
        "push-code --profile $(id)",
        "push-code --profile `id`",
        "push-code --profile tsubame | sh",
        "push-code --profile tsubame\nid",
        "push-code --profile 'tsubame -e sh'",
        "push-code --profile ../tsubame",
    ],
)
def test_push_code_refuses_client_paths_extra_args_and_injection(
    gate_env, code_src, raw
):
    # Arrange
    with_profile(gate_env, code_src=str(code_src), **CODE)
    transport = Transport()
    # Act
    code, _, _ = gate(gate_env, raw, transport)
    # Assert
    assert (code, transport.syncs, transport.calls) == (2, [], [])


def test_push_code_transfer_failure_is_exit_1(gate_env, code_src):
    # Arrange
    with_profile(gate_env, code_src=str(code_src), **CODE)
    transport = Transport(sync_code=23)
    # Act
    code, _, _ = gate(gate_env, "push-code --profile tsubame", transport)
    # Assert
    assert (code, gate_env.log_records()[-1]["error"].startswith("RuntimeError")) == (
        1,
        True,
    )


@pytest.mark.skipif(shutil.which("rsync") is None, reason="rsync not installed")
def test_push_code_real_rsync_applies_excludes_and_delete(gate_env, code_src):
    # Arrange: run the real sync_dir/rsync, with the remote host mapped to a dir
    home = gate_env.root / "cluster-home"
    stale = home / "proj" / "scitex-on-tsubame" / "stale.py"
    stale.parent.mkdir(parents=True)
    stale.write_text("old")

    def local_rsync(cmd, **kwargs):
        index = cmd.index("-e")
        argv = cmd[:index] + cmd[index + 2 :]
        argv[-1] = str(home / argv[-1].split(":", 1)[1])

        return subprocess.run(argv, **kwargs)

    def syncer(host, local, remote, **kwargs):
        return sync_dir(host, local, remote, runner=local_rsync, **kwargs)

    with_profile(
        gate_env,
        code_src=str(code_src),
        code_excludes=["data/"],
        code_delete=True,
        **CODE,
    )
    transport = Transport()
    out, err = io.StringIO(), io.StringIO()
    # Act
    code = run_gate(
        "push-code --profile tsubame",
        config_path=gate_env.config,
        environ={},
        stdout=out,
        stderr=err,
        client_factory=transport.factory,
        syncer=syncer,
    )
    dst = home / "proj" / "scitex-on-tsubame"
    # Assert
    assert (
        code,
        (dst / "run.py").read_text(),
        (dst / "data").exists(),
        stale.exists(),
    ) == (0, "print('job')\n", False, False)


# ------------------------------------------------------- fetch + chgrp


def fetch(env, transport):
    name = env.add_handle()
    return gate(env, f"fetch --profile tsubame --job-handle {name}", transport)


def test_fetch_without_post_fetch_chgrp_makes_no_ssh_call(gate_env):
    # Arrange
    transport = Transport()
    # Act
    code, out, _ = fetch(gate_env, transport)
    # Assert
    assert (code, len(transport.syncs), transport.calls, json.loads(out)["chgrp"]) == (
        0,
        1,
        [],
        None,
    )


def test_fetch_with_post_fetch_chgrp_moves_remote_output_to_the_group(gate_env):
    # Arrange
    with_profile(gate_env, post_fetch_chgrp="tsubame-users")
    transport = Transport(Result())
    # Act
    code, _, _ = fetch(gate_env, transport)
    record = gate_env.log_records()[-1]
    # Assert
    assert (code, transport.calls, record["chgrp"]) == (
        0,
        [("tsubame-test", "bash -lc 'chgrp -R -- tsubame-users runs/demo'")],
        {"group": "tsubame-users", "done": True},
    )


def test_chgrp_runs_only_after_a_successful_pull(gate_env):
    # Arrange
    with_profile(gate_env, post_fetch_chgrp="tsubame-users")
    transport = Transport(sync_code=12)
    # Act
    code, _, _ = fetch(gate_env, transport)
    # Assert
    assert (code, transport.calls) == (1, [])


def test_chgrp_failure_is_exit_1_and_logged(gate_env):
    # Arrange
    with_profile(gate_env, post_fetch_chgrp="tsubame-users")
    transport = Transport(Result(returncode=1))
    # Act
    code, _, _ = fetch(gate_env, transport)
    record = gate_env.log_records()[-1]
    # Assert
    assert (code, record["chgrp"]["done"], "chgrp" in record["error"]) == (
        1,
        False,
        True,
    )


@pytest.mark.parametrize("path", ["~/", "/", "/home", "/home/", "~/a b"])
def test_change_group_refuses_home_root_and_top_level(gate_env, path):
    # Arrange
    transport = Transport()
    client = transport.factory("tsubame", load_gate_config(gate_env.config))
    change = functools.partial(client.change_group, path, "tsubame-users")
    # Act
    # Assert: refused before any SSH call (the Transport raises on an extra call)
    with pytest.raises(ValueError, match="change_group|path"):
        change()


# ------------------------------------------------- group-name validation


@pytest.mark.parametrize("name", ["tsubame-users", "users", "_grp", "g1_x-2"])
def test_group_name_accepts_plain_unix_groups(name):
    # Arrange
    field = "group"
    # Act
    result = group_name(name, field)
    # Assert
    assert result == name


@pytest.mark.parametrize(
    "name",
    [
        "",
        "-R",
        "Tsubame",
        "1group",
        "a b",
        "grp;id",
        "$(id)",
        "`id`",
        "grp\n",
        "grp/x",
        "grp:x",
        "a" * 33,
        7,
        True,
        ["users"],
    ],
)
def test_bad_post_fetch_chgrp_refuses_the_whole_config(gate_env, name):
    # Arrange
    with_profile(gate_env, post_fetch_chgrp=name)
    load = functools.partial(load_gate_config, gate_env.config)
    # Act
    # Assert
    with pytest.raises(GateConfigError, match="post_fetch_chgrp"):
        load()


@pytest.mark.parametrize(
    "policy",
    [
        {"code_src": "~/x"},
        {"code_dst": "~/x"},
        {"code_src": "/tmp", "code_dst": "relative/dir"},
        {"code_src": "/tmp", "code_dst": "~"},
        {"code_src": "/tmp", "code_dst": "/"},
        {"code_src": "/tmp", "code_dst": "~/a b"},
        {"code_src": "/tmp", "code_dst": "host:/x"},
        {"code_src": "/tmp", "code_dst": "~/../etc"},
        {"code_src": "/tmp", "code_dst": "~/x", "code_excludes": ["a b"]},
        {"code_src": "/tmp", "code_dst": "~/x", "code_excludes": "data/"},
        {"code_src": "/tmp", "code_dst": "~/x", "code_delete": "yes"},
        {"code_src": "/tmp", "code_dst": "~/x", "unknown": 1},
    ],
)
def test_invalid_profile_policy_refuses_the_whole_config(gate_env, policy):
    # Arrange
    with_profile(gate_env, **policy)
    load = functools.partial(load_gate_config, gate_env.config)
    # Act
    # Assert
    with pytest.raises(GateConfigError, match="profiles.tsubame"):
        load()


def test_profiles_section_must_name_allowed_profiles_only(gate_env):
    # Arrange
    gate_env.write_config(profiles={"other": {"post_fetch_chgrp": "users"}})
    load = functools.partial(load_gate_config, gate_env.config)
    # Act
    # Assert
    with pytest.raises(GateConfigError, match="not in allowed_profiles"):
        load()


# --------------------------------------------- owner-only directory check


@pytest.mark.parametrize("which", ["handle", "spec", "fetch", "log", "code_src"])
@pytest.mark.parametrize("mode", [0o770, 0o702, 0o777])
def test_group_or_world_writable_allowlisted_dir_refuses_everything(
    gate_env, code_src, which, mode
):
    # Arrange
    with_profile(gate_env, code_src=str(code_src), **CODE)
    directory = {
        "handle": gate_env.handle_dir,
        "spec": gate_env.spec_dir,
        "fetch": gate_env.fetch_dir,
        "log": gate_env.log.parent,
        "code_src": code_src,
    }[which]
    directory.chmod(mode)
    transport = Transport()
    # Act
    code, out, err = gate(gate_env, "push-code --profile tsubame", transport)
    # Assert
    assert (code, out, transport.syncs, "writable" in err, gate_env.log.exists()) == (
        2,
        "",
        [],
        True,
        False,
    )


def test_owner_only_dirs_pass_the_check(gate_env, code_src):
    # Arrange
    with_profile(gate_env, code_src=str(code_src), **CODE)
    # Act
    config = load_gate_config(gate_env.config)
    # Assert
    assert config.profile_policy("tsubame").code_src == code_src


def test_allowlisted_path_that_is_a_file_is_refused(gate_env):
    # Arrange
    gate_env.fetch_dir.rmdir()
    gate_env.fetch_dir.write_text("")
    os.chmod(gate_env.fetch_dir, 0o600)
    load = functools.partial(load_gate_config, gate_env.config)
    # Act
    # Assert
    with pytest.raises(GateConfigError, match="not a directory"):
        load()
