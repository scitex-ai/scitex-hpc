"""Parser and authorization: every verb, injection attempts, traversal, allowlists."""

from __future__ import annotations

import os

import pytest

from scitex_hpc.gate import (
    GateRefusal,
    authorize,
    load_gate_config,
    parse_command,
)


def refusal_of(function, *args):
    """Return the GateRefusal reason, or None when the call was accepted."""
    try:
        function(*args)
    except GateRefusal as exc:
        return exc.reason
    return None


def authorize_raw(raw, env):
    return authorize(parse_command(raw), load_gate_config(env.config))


@pytest.mark.parametrize(
    "raw, verb, options",
    [
        (
            "submit --profile tsubame --spec job.json",
            "submit",
            {"--profile": "tsubame", "--spec": "job.json"},
        ),
        (
            "submit --profile tsubame --spec -",
            "submit",
            {"--profile": "tsubame", "--spec": "-"},
        ),
        (
            "status --profile tsubame --job-handle tsubame-4242",
            "status",
            {"--profile": "tsubame", "--job-handle": "tsubame-4242"},
        ),
        (
            "fetch --profile tsubame --job-handle tsubame-4242",
            "fetch",
            {"--profile": "tsubame", "--job-handle": "tsubame-4242"},
        ),
        (
            "fetch --profile tsubame --job-handle tsubame-4242 --dest out/run1",
            "fetch",
            {
                "--profile": "tsubame",
                "--job-handle": "tsubame-4242",
                "--dest": "out/run1",
            },
        ),
        (
            "cancel --job-handle tsubame-4242 --profile tsubame",
            "cancel",
            {"--profile": "tsubame", "--job-handle": "tsubame-4242"},
        ),
        ("tunnel", "tunnel", {}),
        ("help", "help", {}),
        ("  help  ", "help", {}),
        (
            "status --profile 'tsubame' --job-handle \"tsubame-4242\"",
            "status",
            {"--profile": "tsubame", "--job-handle": "tsubame-4242"},
        ),
    ],
)
def test_allowed_verbs_parse_to_exact_options(raw, verb, options):
    # Arrange
    command = raw
    # Act
    request = parse_command(command)
    # Assert
    assert (request.verb, request.options) == (verb, options)


INJECTIONS = [
    "status --profile tsubame --job-handle x; rm -rf ~",
    "status --profile tsubame --job-handle x;rm -rf ~",
    "help; bash",
    "help && bash",
    "help || bash",
    "help | sh",
    "help & bash",
    "status --profile $(id) --job-handle x",
    "status --profile tsubame --job-handle `id`",
    "status --profile ${HOME} --job-handle x",
    "help\nbash",
    "help\rbash",
    "help\x00bash",
    "status --profile 'tsubame --job-handle x",  # unbalanced quote
    'status --profile "tsu bame" --job-handle x',  # whitespace in a value
    "status --profile tsubame --job-handle 'x;id'",
    "status --profile tsubame --job-handle x > /tmp/out",
    "status --profile tsubame --job-handle x < /etc/passwd",
    "status --profile=tsubame --job-handle x",
    "submit --profile tsubame --spec job.json*",
    "help #comment",
    "bash",
    "sh -c id",
    "scitex-hpc compute submit --profile tsubame --spec job.json --yes",
    "rsync --server -e.LsfxC . /",
    "scp -t /tmp",
    "internal-sftp",
]


@pytest.mark.parametrize("raw", INJECTIONS)
def test_injection_and_foreign_commands_are_refused(raw):
    # Arrange
    command = raw
    # Act
    reason = refusal_of(parse_command, command)
    # Assert
    assert reason is not None


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_empty_command_is_refused_as_interactive_login(raw):
    # Arrange
    command = raw
    # Act
    reason = refusal_of(parse_command, command) or ""
    # Assert
    assert "interactive login is not permitted" in reason


@pytest.mark.parametrize(
    "raw",
    [
        "status --profile tsubame",  # missing handle
        "status --profile tsubame --job-handle",  # missing value
        "status --profile tsubame --job-handle --profile",  # value is an option
        "status --profile tsubame --profile tsubame --job-handle x",  # duplicate
        "status --profile tsubame --job-handle x extra",  # positional
        "tunnel --port 22",  # tunnel takes no options
        "help me",
        "submit --profile tsubame --spec job.json --yes",
        "status --profile tsubame --job-handle x --dest y",  # --dest only on fetch
        "STATUS --profile tsubame --job-handle x",  # verbs are case-sensitive
    ],
)
def test_malformed_option_lists_are_refused(raw):
    # Arrange
    command = raw
    # Act
    reason = refusal_of(parse_command, command)
    # Assert
    assert reason is not None


@pytest.mark.parametrize(
    "raw",
    [
        "status --profile tsubame --job-handle " + "a" * 1025,
        "help " + "x " * 3000,
        "status " + " ".join(["--profile", "tsubame"] * 7),
    ],
    ids=["long-token", "long-command", "too-many-tokens"],
)
def test_over_long_arguments_are_refused(raw):
    # Arrange
    command = raw
    # Act
    reason = refusal_of(parse_command, command)
    # Assert
    assert reason is not None


def test_disallowed_profile_is_refused(gate_env):
    # Arrange
    gate_env.add_handle()
    # Act
    reason = refusal_of(
        authorize_raw, "status --profile other --job-handle tsubame-4242", gate_env
    )
    # Assert
    assert "allowlist" in (reason or "")


def test_allowed_requests_resolve_inside_allowlisted_dirs(gate_env):
    # Arrange
    name = gate_env.add_handle()
    # Act
    submit = authorize_raw("submit --profile tsubame --spec job.json", gate_env)
    status = authorize_raw(f"status --profile tsubame --job-handle {name}", gate_env)
    fetch = authorize_raw(f"fetch --profile tsubame --job-handle {name}", gate_env)
    stdin = authorize_raw("submit --profile tsubame --spec -", gate_env)
    # Assert
    assert (submit.spec_path, status.handle_path, fetch.dest, stdin.stdin_spec) == (
        gate_env.spec_dir / "job.json",
        gate_env.handle_dir / f"{name}.json",
        gate_env.fetch_dir / name,
        True,
    )


@pytest.mark.parametrize(
    "raw",
    [
        "submit --profile tsubame --spec ../hpc.yaml",
        "submit --profile tsubame --spec sub/../job.json",  # '..' even landing inside
        "submit --profile tsubame --spec /etc/passwd",
        "submit --profile tsubame --spec escape.json",  # symlink to outside
        "submit --profile tsubame --spec missing.json",
        "status --profile tsubame --job-handle ../hpc",
        "status --profile tsubame --job-handle /etc/passwd",
        "status --profile tsubame --job-handle nosuch",
        "status --profile tsubame --job-handle evil",  # symlink to outside
        "fetch --profile tsubame --job-handle tsubame-4242 --dest ../../tmp",
        "fetch --profile tsubame --job-handle tsubame-4242 --dest /tmp/out",
        "fetch --profile tsubame --job-handle tsubame-4242 --dest link/out",
        "fetch --profile tsubame --job-handle tsubame-4242 --dest .",  # the root
    ],
)
def test_paths_outside_allowlisted_dirs_are_refused(gate_env, raw):
    # Arrange
    gate_env.add_handle()
    outside = gate_env.root / "outside"
    outside.mkdir()
    (outside / "secret.json").write_text("{}")
    os.symlink(outside / "secret.json", gate_env.spec_dir / "escape.json")
    os.symlink(outside / "secret.json", gate_env.handle_dir / "evil.json")
    os.symlink(outside, gate_env.fetch_dir / "link")
    # Act
    reason = refusal_of(authorize_raw, raw, gate_env)
    # Assert
    assert reason is not None


def test_stdin_spec_is_refused_unless_enabled(gate_env):
    # Arrange
    gate_env.write_config(allow_stdin_spec=False)
    # Act
    reason = refusal_of(authorize_raw, "submit --profile tsubame --spec -", gate_env)
    # Assert
    assert "stdin" in (reason or "")


def test_fetch_is_refused_without_fetch_dirs(gate_env):
    # Arrange
    gate_env.add_handle()
    gate_env.write_config(fetch_dirs=None)
    # Act
    reason = refusal_of(
        authorize_raw, "fetch --profile tsubame --job-handle tsubame-4242", gate_env
    )
    # Assert
    assert "fetch_dirs" in (reason or "")
