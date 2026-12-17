"""``scitex-hpc policy`` / ``approve`` / ``hook``: HPC site usage policies.

* ``policy list|show|show-usage|acquire|show-ledger`` -- read the registry, see what has
  been used, and take one slot under a site limit from a shell script;
* ``policy approvals list|revoke`` -- the recorded user approvals;
* ``approve SITE priority --by WHO --ref EVIDENCE`` -- record one;
* ``hook check|show-snippet`` -- the agent PreToolUse gate and its settings.json.
"""

from __future__ import annotations

import json as _json
import sys
import time

import click

from ..site_policy import (
    Ledger,
    LedgerBusy,
    PolicyError,
    acquire,
    active_approvals,
    approve,
    list_sites,
    load_policy,
    revoke,
    usage,
)
from ..site_policy._enforce import intent_for_kind

HOOK_SNIPPET = {
    "hooks": {
        "PreToolUse": [
            {
                "matcher": "Bash|Write|Edit|MultiEdit|NotebookEdit",
                "hooks": [
                    {
                        "type": "command",
                        "command": "scitex-hpc hook check",
                        "timeout": 15,
                    }
                ],
            }
        ]
    }
}


def _load(site: str):
    try:
        return load_policy(site)
    except PolicyError as exc:
        raise click.ClickException(str(exc)) from exc


@click.group("policy")
def policy() -> None:
    """HPC site usage policies: registry, usage ledger, approvals.

    \b
    Shipped policies cite their source for every rule; override them in
      ~/.scitex/hpc/policies/<site>.yaml  or  <repo>/.scitex/hpc/policies/<site>.yaml
    The ledger (~/.scitex/hpc/ledger/) is shared by every process and agent
    of this user on this host.
    """


@policy.command("list")
@click.option("--json", "as_json", is_flag=True, help="Emit JSON.")
def list_cmd(as_json: bool) -> None:
    """List the known sites and how many of their rules are unknown.

    \b
    Example:
      $ scitex-hpc policy list
    """
    rows = []
    for site in list_sites():
        p = _load(site)
        rows.append(
            {
                "site": site,
                "title": p.title,
                "unknown": len(p.unknown_rules()),
                "layers": list(p.layers),
            }
        )
    if as_json:
        click.echo(_json.dumps(rows, indent=2))
        return
    for r in rows:
        click.echo(f"{r['site']:<12} {r['title']}  ({r['unknown']} unknown rules)")


@policy.command("show")
@click.argument("site")
@click.option("--json", "as_json", is_flag=True, help="Emit the merged policy as JSON.")
def show_cmd(site: str, as_json: bool) -> None:
    """Show a site's merged policy: each rule, its value and its source.

    \b
    Example:
      $ scitex-hpc policy show tsubame4
    """
    p = _load(site)
    if as_json:
        click.echo(_json.dumps(p.as_dict(), indent=2, ensure_ascii=False))
        return
    click.echo(f"{p.site}: {p.title}")
    click.echo("layers: " + ", ".join(p.layers))
    for name in sorted(p.rules):
        rule = p.rule(name)
        value = rule.get("value")
        shown = (
            "UNKNOWN (not enforced)"
            if value is None
            else _json.dumps(value, ensure_ascii=False)
        )
        if name == "submit_max_per_window" and value is not None:
            shown += f" per {rule.get('window_s')} s"
        click.echo(f"  {name}: {shown}")
        cite = p.citation(name)
        if cite:
            click.echo(f"      source: {cite}")
    for note in p.notes:
        click.echo(f"  note: {note}")


@policy.command("show-usage")
@click.argument("site")
@click.option(
    "--field",
    default=None,
    help="Print one field only (e.g. ssh_new_connections_last_hour).",
)
@click.option("--json", "as_json", is_flag=True, help="Emit JSON.")
def usage_cmd(site: str, field: str, as_json: bool) -> None:
    """Show this host's current use against the site's limits.

    \b
    Example:
      $ scitex-hpc policy show-usage tsubame4 --field ssh_new_connections_last_hour
    """
    _load(site)
    report = usage(site)
    if field:
        if field not in report:
            raise click.ClickException(
                f"no field {field!r}; fields: {', '.join(report)}"
            )
        click.echo(report[field])
        return
    if as_json:
        click.echo(_json.dumps(report, indent=2))
        return
    for key, value in report.items():
        click.echo(f"  {key}: {value}")


@policy.command("acquire")
@click.argument("site")
@click.option(
    "--kind",
    type=click.Choice(["ssh", "poll", "submit", "retry"]),
    required=True,
    help="ssh = one NEW connection; poll/submit/retry as named.",
)
@click.option("--purpose", default="", help="Why (recorded in the ledger).")
@click.option(
    "--key", default=None, help="Poll key, submission fingerprint or retry key."
)
@click.option("--count", "n", type=int, default=1, show_default=True, help="How many.")
@click.option(
    "--queued", type=int, default=None, help="Jobs already queued or planned (submit)."
)
@click.option(
    "--wait",
    "wait_s",
    type=float,
    default=0.0,
    help="Wait up to N s for a short interval.",
)
@click.option("--dry-run", is_flag=True, help="Check only; record nothing.")
def acquire_cmd(site, kind, purpose, key, n, queued, wait_s, dry_run) -> None:
    """Take a slot under a site limit; exit 0 = allowed (recorded), 1 = refused.

    For shell scripts that open connections or poll on their own. The refusal
    reason goes to stderr.

    \b
    Example:
      $ scitex-hpc policy acquire tsubame4 --kind ssh --purpose tunnel || exit 1
    """
    policy_obj = _load(site)
    intent = intent_for_kind(
        site, kind, purpose=purpose, key=key, count=n, queued=queued
    )
    try:
        decision = acquire(
            intent, policy=policy_obj, record=not dry_run, via="cli", wait_s=wait_s
        )
    except LedgerBusy as exc:
        click.echo(f"scitex-hpc: cannot verify the {site} policy: {exc}", err=True)
        sys.exit(1)
    if decision.allowed:
        click.echo(decision.message())
        sys.exit(0)
    click.echo(decision.message(), err=True)
    sys.exit(1)


@policy.command("show-ledger")
@click.argument("site")
@click.option(
    "--tail", type=int, default=20, show_default=True, help="Show the last N entries."
)
@click.option("--json", "as_json", is_flag=True, help="Emit JSON lines.")
def ledger_cmd(site: str, tail: int, as_json: bool) -> None:
    """Show the most recent ledger entries for a site.

    \b
    Example:
      $ scitex-hpc policy show-ledger tsubame4 --tail 5
    """
    events = Ledger(site).events()[-tail:]
    for e in events:
        if as_json:
            click.echo(_json.dumps(e, sort_keys=True))
            continue
        when = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(e["t"]))
        extra = e.get("key") or e.get("fp") or ""
        click.echo(
            f"{when} {e.get('kind', '?'):<9} {e.get('actor', '')} {e.get('via', '')} {extra} {e.get('purpose', '')}".rstrip()
        )


@policy.group("approvals")
def approvals_grp() -> None:
    """Recorded user approvals (priority options)."""


@approvals_grp.command("list")
@click.argument("site")
@click.option("--json", "as_json", is_flag=True, help="Emit JSON.")
def approvals_list_cmd(site: str, as_json: bool) -> None:
    """List a site's active approvals.

    \b
    Example:
      $ scitex-hpc policy approvals list tsubame4
    """
    records = active_approvals(site, "priority")
    if as_json:
        click.echo(_json.dumps(records, indent=2))
        return
    if not records:
        click.echo(f"no active approvals for {site}")
    for r in records:
        left = (r["expires"] - time.time()) / 3600
        click.echo(
            f"{r['id']}  {r['scope']}  by {r['by']}  ref {r['ref']}  ({left:.1f} h left)"
        )


@approvals_grp.command("revoke")
@click.argument("site")
@click.option(
    "--id", "approval_id", default=None, help="Revoke one approval; default all."
)
@click.option(
    "--dry-run", is_flag=True, help="Show what would be revoked; change nothing."
)
@click.option("-y", "--yes", is_flag=True, help="Do not ask for confirmation.")
def approvals_revoke_cmd(site: str, approval_id: str, dry_run: bool, yes: bool) -> None:
    """Expire approvals now.

    \b
    Example:
      $ scitex-hpc policy approvals revoke tsubame4 --yes
    """
    targets = [
        r
        for r in active_approvals(site, "priority")
        if approval_id is None or r.get("id") == approval_id
    ]
    if dry_run:
        for r in targets:
            click.echo(f"would revoke {r['id']} (by {r['by']}, ref {r['ref']})")
        return
    if targets and not yes:
        raise click.ClickException(
            f"this would revoke {len(targets)} approval(s) for {site}; "
            "re-run with --yes (or --dry-run to list them)"
        )
    click.echo(f"revoked {revoke(site, approval_id)} approval(s)")


@click.command("approve")
@click.argument("site")
@click.argument("scope", type=click.Choice(["priority"]))
@click.option(
    "--by",
    "by",
    required=True,
    help="The person who approved (the user, not an agent).",
)
@click.option(
    "--ref", "ref", required=True, help="Evidence: mail id, message link, ticket."
)
@click.option("--hours", type=float, default=24.0, show_default=True, help="Validity.")
@click.option("--note", default="", help="Free text.")
def approve_cmd(
    site: str, scope: str, by: str, ref: str, hours: float, note: str
) -> None:
    """Record the user's explicit approval for a site's priority options.

    TSUBAME4 (8.7): -p -4/-3, -q prior and -ar need the user's explicit
    instruction. The agent hook asks a human before an agent may run this.

    \b
    Example:
      $ scitex-hpc approve tsubame4 priority --by "Y. Watanabe" \\
          --ref "mail 2026-12-17 'rerun with -p -4'"
    """
    p = _load(site)
    if not p.approval_triggers(scope):
        raise click.ClickException(
            f"{site} declares no {scope} options that need approval"
        )
    try:
        record = approve(site, scope, by=by, ref=ref, hours=hours, note=note)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"approved {scope} at {site} for {hours:g} h (id {record['id']})")


@click.group("hook")
def hook() -> None:
    """Agent hook: check a pending shell command against site policies."""


@hook.command("check", context_settings={"ignore_unknown_options": True})
@click.option(
    "--command",
    "command",
    default=None,
    help="Check this command instead of reading JSON on stdin.",
)
@click.option(
    "--format",
    "fmt",
    type=click.Choice(["claude", "plain", "json"]),
    default="claude",
    show_default=True,
)
@click.option("--no-record", is_flag=True, help="Check only; do not write the ledger.")
def hook_check_cmd(command: str, fmt: str, no_record: bool) -> None:
    """Decide a pending tool call: allow (silent), deny or ask.

    Reads Claude Code PreToolUse JSON on stdin. With --format plain the exit
    code is 0 allow, 2 deny, 3 ask (for other agents). The installed
    ``scitex-hpc hook check`` takes a fast path that skips this CLI tree.

    \b
    Example:
      $ scitex-hpc hook check --format plain --command "ssh tsubame qstat"
    """
    from ..site_policy._hook import main as hook_main

    args = ["--format", fmt]
    if command is not None:
        args += ["--command", command]
    if no_record:
        args.append("--no-record")
    sys.exit(hook_main(args))


@hook.command("show-snippet")
@click.option("--json", "as_json", is_flag=True, help="Emit only the JSON snippet.")
def hook_snippet_cmd(as_json: bool) -> None:
    """Print the settings.json snippet that installs the hook in Claude Code.

    \b
    Example:
      $ scitex-hpc hook show-snippet --json
    """
    snippet = _json.dumps(HOOK_SNIPPET, indent=2)
    if as_json:
        click.echo(snippet)
        return
    click.echo(
        "Merge into ~/.claude/settings.json (or a project's .claude/settings.json):"
    )
    click.echo(snippet)
    click.echo(
        "Strict variant (block when scitex-hpc is missing): "
        '"command": "scitex-hpc hook check || exit 2"'
    )
