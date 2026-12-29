"""compute choose / compute execute: pick a machine of a pool and use it."""

from __future__ import annotations

import json
from dataclasses import asdict

import click

from ..places import (
    LEVELS,
    Need,
    choose,
    load_pool,
    observe,
    pipe,
    priority_problem,
    run,
)
from ..places._pool import DATA_KINDS
from ._compute import _help, compute

_COUNT = click.IntRange(min=1)
_NEED = (
    click.option("--pool", required=True, help="Pool name in the HPC configuration."),
    click.option(
        "--cpus", type=_COUNT, default=1, show_default=True, help="CPUs needed."
    ),
    click.option(
        "--memory-mib",
        type=_COUNT,
        default=4096,
        show_default=True,
        help="Memory needed.",
    ),
    click.option(
        "--gpus",
        type=click.IntRange(min=0),
        default=0,
        show_default=True,
        help="Free GPUs needed.",
    ),
    click.option(
        "--minutes",
        type=_COUNT,
        default=30,
        show_default=True,
        help="Stop the command after this time.",
    ),
    click.option(
        "--data",
        type=click.Choice(DATA_KINDS),
        default="internal",
        show_default=True,
        help="Kind of data in the folder; clinical only where the pool allows it.",
    ),
    click.option(
        "--config",
        type=click.Path(exists=True, dir_okay=False),
        help="HPC configuration path.",
    ),
)


def _need_options(function):
    for option in reversed(_NEED):
        function = option(function)
    return function


def _show(choice):
    for host, why in choice.reasons:
        click.echo(f"{host}: {why}", err=True)
    if choice.busy:
        click.echo(
            "Every suitable machine is busy; this one is the least so.", err=True
        )


@compute.command(
    "choose",
    **_help(
        "Show which machine of a pool would be used, and why; runs nothing.",
        example="{prog} compute choose --pool own --cpus 8",
    ),
)
@_need_options
def compute_choose(pool, cpus, memory_mib, gpus, minutes, data, config):
    """Ask every machine for its real load and print the choice as JSON."""
    try:
        need = Need(cpus, memory_mib, gpus, minutes, data)
        chosen = load_pool(pool, path=config)
        choice = choose(chosen, need, observe(chosen.hosts))
    except (OSError, ValueError, TypeError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(
        json.dumps({**asdict(choice), "reasons": dict(choice.reasons)}, indent=2)
    )
    if choice.host is None:
        raise SystemExit(1)


@compute.command(
    "execute",
    **_help(
        "Run a command on the machine with most room; output and results come back.",
        example="{prog} compute execute --pool own --cpus 8 --collect out ./project -- 'python analysis.py'",
    ),
)
@_need_options
@click.option(
    "--collect",
    multiple=True,
    help="Folder inside FOLDER to bring back afterwards; may be repeated.",
)
@click.option(
    "--priority",
    type=click.Choice(tuple(LEVELS)),
    help="Who goes first when commands wait for a machine; without it: normal.",
)
@click.argument("folder", type=click.Path(exists=True, file_okay=False))
@click.argument("command", nargs=-1, required=True, type=click.UNPROCESSED)
def compute_execute(
    pool,
    cpus,
    memory_mib,
    gpus,
    minutes,
    data,
    config,
    collect,
    priority,
    folder,
    command,
):
    """Copy FOLDER to the chosen machine, run COMMAND there, exit with its code.

    Environments, caches, keys and .env files are not copied. A COMMAND of one
    word is read by bash.
    """
    problem = priority_problem() if priority else None
    if problem:
        click.echo(problem, err=True)
    try:
        result = run(
            load_pool(pool, path=config),
            Need(cpus, memory_mib, gpus, minutes, data),
            folder,
            command,
            collect=collect,
            priority=priority or "normal",
            on_choice=_show,
        )
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        raise click.ClickException(str(exc)) from exc
    if result.exit_code is None:
        raise click.ClickException("No machine of the pool can take this command")
    if result.left_behind:
        click.echo(
            f"The copy ~/{result.left_behind} on {result.choice.host} could not be removed.",
            err=True,
        )
    raise SystemExit(result.exit_code)


@compute.command(
    "pipe",
    **_help(
        "Send stdin through one command on a pool; stdout carries only the result.",
        description="Slurm does not encrypt the bytes between machines by default.",
        example="{prog} compute pipe --pool own --wait-s 60 --run-s 30 -- cat < in.bin > out.bin",
    ),
)
@_need_options
@click.option("--priority", type=click.Choice(tuple(LEVELS)))
@click.option(
    "--wait-s", type=float, required=True, help="Seconds to wait for the worker."
)
@click.option(
    "--run-s", type=float, required=True, help="Seconds from startup to completion."
)
@click.argument("command", nargs=-1, required=True, type=click.UNPROCESSED)
def compute_pipe(
    pool,
    cpus,
    memory_mib,
    gpus,
    minutes,
    data,
    config,
    priority,
    wait_s,
    run_s,
    command,
):
    """Read bytes once, then submit a single filter. Diagnostics go to stderr."""
    problem = priority_problem() if priority else None
    if problem:
        click.echo(problem, err=True)
    try:
        target = load_pool(pool, path=config)
        need = Need(cpus, memory_mib, gpus, minutes, data)
        result = pipe(
            command,
            click.get_binary_stream("stdin").read(),
            need,
            target,
            priority=priority or "normal",
            wait_s=wait_s,
            run_s=run_s,
        )
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        raise click.ClickException(str(exc)) from exc
    if result.error_tail:
        click.echo(result.error_tail.decode("ascii"), err=True)
    click.get_binary_stream("stdout").write(result.output)
