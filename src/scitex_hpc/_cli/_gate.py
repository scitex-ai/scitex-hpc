"""``scitex-hpc gate``: the SSH forced-command entry point (see scitex_hpc.gate)."""

from __future__ import annotations

import os

import click

from ._compute import _help


@click.command(
    "gate",
    **_help(
        "SSH forced command: run one allowlisted job action from SSH_ORIGINAL_COMMAND.",
        example='{prog} gate --config ~/.scitex/hpc/gate.yaml   # via authorized_keys command="..."',
    ),
)
@click.option(
    "--config",
    type=click.Path(dir_okay=False),
    default=None,
    help="Gate policy file (default: $SCITEX_HPC_GATE_CONFIG, then ~/.scitex/hpc/gate.yaml).",
)
@click.pass_context
def gate(ctx, config):
    """Run one allowlisted action; refuse everything else with exit code 2.

    Meant for authorized_keys ``command="scitex-hpc gate"``, not for humans:
    the requested command is read from SSH_ORIGINAL_COMMAND, never from argv,
    and is never passed to a shell. Exit codes: 0 done, 1 failed, 2 refused.
    """
    from ..gate import run_gate

    ctx.exit(run_gate(os.environ.get("SSH_ORIGINAL_COMMAND"), config_path=config))
