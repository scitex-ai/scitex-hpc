"""Root click group + ``main()`` entry point for scitex-hpc.

Click-based CLI satisfying the SciTeX universal-flag contract:

* top-level: ``-V/--version``, ``-h/--help``, ``--help-recursive``, ``--json``
* ``mcp list-tools`` and ``list-python-apis`` introspection commands
* config-path fallback documented in root help
"""

from __future__ import annotations

import sys
from typing import Sequence

import click

from .. import __version__

CONTEXT_SETTINGS = {"help_option_names": ["-h", "--help"]}

PROG_NAME = "scitex-hpc"
PKG = "scitex-hpc"


COMMAND_CATEGORIES = [
    ("Compute", ["compute"]),
    ("Site policy", ["policy", "approve", "hook"]),
    ("Leases", ["lease"]),
    ("CI runners", ["ci-runners"]),
    ("Login-node guard", ["sentinel"]),
    ("Tunnel supervisor", ["tunnel-supervisor"]),
    ("Decision info", ["walltime", "liveness"]),
    # §13 places `dev` under Service (doctrine 10a_command-categories.md).
    ("Service", ["dev"]),
    # `skills` left Introspection when it moved to `dev skills` — what remains
    # at top level is a hidden alias, and a hidden command in a category
    # renders an empty heading.
    ("Introspection", ["list-python-apis", "mcp"]),
    ("Shell", ["install-shell-completion", "print-shell-completion"]),
]


class CategorizedGroup(click.Group):
    """Click.Group that groups commands into named sections in --help."""

    def format_commands(self, ctx, formatter):
        commands = {}
        for name in self.list_commands(ctx):
            cmd = self.get_command(ctx, name)
            if cmd is not None and not cmd.hidden:
                commands[name] = cmd
        if not commands:
            return
        displayed = set()
        for category_name, category_commands in COMMAND_CATEGORIES:
            items = []
            for name in category_commands:
                if name in commands and name not in displayed:
                    cmd = commands[name]
                    items.append((name, cmd.get_short_help_str(limit=formatter.width)))
                    displayed.add(name)
            if items:
                with formatter.section(category_name):
                    formatter.write_dl(items)
        leftover = [
            (n, commands[n].get_short_help_str(limit=formatter.width))
            for n in sorted(commands.keys())
            if n not in displayed
        ]
        if leftover:
            with formatter.section("Other"):
                formatter.write_dl(leftover)


def _show_recursive_help(ctx: click.Context) -> None:
    click.echo(ctx.get_help())
    click.echo()
    group = ctx.command
    if isinstance(group, click.Group):
        for name in sorted(group.list_commands(ctx)):
            cmd = group.get_command(ctx, name)
            # Skip hidden commands (e.g. the deprecated `reservations`
            # alias) so recursive help documents each command once.
            if cmd is None or cmd.hidden:
                continue
            sub_ctx = click.Context(cmd, parent=ctx, info_name=name)
            click.echo("=" * 60)
            click.echo(f"Command: {name}")
            click.echo("=" * 60)
            click.echo(sub_ctx.get_help())
            click.echo()
            if isinstance(cmd, click.Group):
                for sub_name in sorted(cmd.list_commands(sub_ctx)):
                    sub_cmd = cmd.get_command(sub_ctx, sub_name)
                    sub_sub_ctx = click.Context(
                        sub_cmd, parent=sub_ctx, info_name=sub_name
                    )
                    click.echo("  " + "-" * 56)
                    click.echo(f"  Subcommand: {name} {sub_name}")
                    click.echo("  " + "-" * 56)
                    click.echo(sub_sub_ctx.get_help())
                    click.echo()


@click.group(
    cls=CategorizedGroup,
    invoke_without_command=True,
    context_settings=CONTEXT_SETTINGS,
)
@click.version_option(__version__, "-V", "--version", prog_name=PROG_NAME)
@click.help_option("-h", "--help")
@click.option(
    "--help-recursive",
    is_flag=True,
    help="Show help for all commands recursively.",
)
@click.option(
    "--json",
    "as_json",
    is_flag=True,
    help="Emit structured JSON output (propagates to subcommands that honour it).",
)
@click.pass_context
def cli(ctx: click.Context, help_recursive: bool, as_json: bool) -> None:
    """scitex-hpc - Generic SLURM dispatch + persistent reservations.

    \b
    Config is loaded with the SciTeX precedence chain:
      config.yaml -> $SCITEX_HPC_CONFIG -> ~/.scitex/hpc/config.yaml -> defaults
    """
    ctx.ensure_object(dict)
    ctx.obj["as_json"] = as_json
    if help_recursive:
        _show_recursive_help(ctx)
        ctx.exit(0)
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


# Wire subcommands. Imports are at the bottom to avoid circular imports.
from ._apis import list_python_apis as _list_python_apis  # noqa: E402
from ._ci_runners import ci_runners as _ci_runners_grp  # noqa: E402
from ._completion import attach_shell_completion  # noqa: E402
from . import _places  # noqa: E402, F401  (adds compute choose / execute)
from ._compute import compute as _compute  # noqa: E402
from ._deploy_audit import audit_deploys_cmd as _audit_deploys_cmd  # noqa: E402
from ._deprecated_group import deprecated_alias_group  # noqa: E402
from ._dev import dev as _dev_grp  # noqa: E402
from ._liveness import liveness as _liveness_grp  # noqa: E402
from ._login_guard import login_guard as _login_guard_grp  # noqa: E402
from ._mcp_commands import mcp_group as _mcp_group  # noqa: E402
from ._policy import approve_cmd as _approve_cmd  # noqa: E402
from ._policy import hook as _hook_grp  # noqa: E402
from ._policy import policy as _policy_grp  # noqa: E402
from ._quota import quota as _quota_grp  # noqa: E402
from ._reservations import lease as _lease_grp  # noqa: E402
from ._reservations import reservations as _reservations_alias  # noqa: E402
from ._skills import skills_group as _skills_group  # noqa: E402
from ._tunnel_supervisor import tunnel_supervisor as _tunnel_supervisor_grp  # noqa: E402
from ._walltime import walltime as _walltime_grp  # noqa: E402

cli.add_command(_lease_grp)
cli.add_command(_ci_runners_grp)
cli.add_command(_login_guard_grp)
cli.add_command(_tunnel_supervisor_grp)
cli.add_command(_quota_grp)
cli.add_command(_audit_deploys_cmd)
cli.add_command(_walltime_grp)
cli.add_command(_liveness_grp)
# Deprecated alias — same subcommands, emits a stderr notice (hidden
# from --help so `lease` is the single documented name).
cli.add_command(_reservations_alias)
cli.add_command(_list_python_apis)
cli.add_command(_mcp_group)
cli.add_command(_compute)
cli.add_command(_policy_grp)
cli.add_command(_approve_cmd)
cli.add_command(_hook_grp)

# §13 (operator directive, doctrine 20_dev-commands.md): self-maintenance
# surfaces mount under ONE `dev` group, so the top level reads as the domain
# — leases, CI runners, quota, walltime, liveness — not as this tool's own
# upkeep. `skills` moved to `dev skills`; the top-level spelling stays a
# hidden warn-forward alias for one minor-version cycle.
cli.add_command(_dev_grp)
cli.add_command(
    deprecated_alias_group(
        "skills", target=_skills_group, replacement="scitex-hpc dev skills"
    )
)
attach_shell_completion(cli, prog_name=PROG_NAME)


def main(argv: Sequence[str] | None = None) -> int:
    """Argv-style entry point.

    Delegates to the Click ``cli`` group with ``standalone_mode=False``
    so Click's ``SystemExit`` is surfaced as a return code instead of
    terminating the interpreter.
    """
    try:
        result = cli.main(
            args=list(argv) if argv is not None else None,
            prog_name=PROG_NAME,
            standalone_mode=False,
        )
    except SystemExit as e:
        code = e.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        return 1
    except click.exceptions.Exit as e:
        return int(e.exit_code)
    except click.ClickException as e:
        e.show()
        return e.exit_code
    if isinstance(result, int):
        return result
    return 0


# audit §4 — inject version into root --help (cli is the click Group;
# `main` here is a thin argv wrapper, so attach to cli.help).
try:
    from importlib.metadata import version as _v

    cli.help = f"scitex-hpc (v{_v('scitex-hpc')}) — " + (cli.help or "").lstrip()
except Exception:
    pass


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
