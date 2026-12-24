"""Ledger-backed enforcement and the guards scitex-hpc calls before it acts.

:func:`acquire` evaluates an :class:`Intent` under the ledger lock and records
the outcome, so the check and the bookkeeping are one atomic step across every
process and agent of this user on this host. :func:`guard_remote`,
:func:`exec_remote` and :func:`guarded_runner` are what scitex-hpc itself calls
before it opens an SSH connection.
"""

from __future__ import annotations

import inspect
import os
import time
from typing import Optional

from ._commands import Analysis, Connection, analyze, approval_hits
from ._evaluate import HOUR, Decision, Intent, PolicyViolation, evaluate, times_of
from ._ledger import Ledger, LedgerBusy, actor, scheduler_lock
from ._probe import (
    agent_detected,
    local_site,
    master_alive,
    resolve_hostname,
    shared_connection_options,
)
from ._registry import SitePolicy, load_all, load_policy, match_site

__all__ = [
    "DEFAULT_WAIT_S",
    "acquire",
    "copy_from",
    "exec_remote",
    "guard_connection",
    "guard_remote",
    "guarded_runner",
    "guarded_syncer",
    "intents_for_analysis",
    "record_retry",
    "usage",
]

#: The package sleeps through a site's minimum submit interval when it is no
#: longer than this, instead of failing (TSUBAME: 2 s between qsub).
DEFAULT_WAIT_S = 10.0


def _events_for(intent: Intent, decision: Decision, via: str, now: float) -> list:
    base = {
        "t": now,
        "site": intent.site,
        "host": intent.host,
        "purpose": intent.purpose,
        "actor": actor(),
        "pid": os.getpid(),
        "via": via,
    }
    if not decision.allowed:
        return [
            dict(base, kind="refused", decision="refused", reasons=decision.reasons)
        ]
    out = [
        dict(base, kind="ssh", decision="allowed")
        for _ in range(intent.new_connections)
    ]
    out += [
        dict(base, kind="ssh_reuse", decision="allowed")
        for _ in range(intent.reused_connections)
    ]
    out += [
        dict(base, kind="poll", decision="allowed", key=k)
        for k in dict.fromkeys(intent.polls)
    ]
    out += [
        dict(
            base,
            kind="submit",
            decision="allowed",
            fp=fp,
            approval=decision.approval_id,
        )
        for fp in intent.submits
    ]
    out += [dict(base, kind="retry", decision="allowed", key=k) for k in intent.retries]
    return out


def acquire(
    intent: Intent,
    *,
    policy: Optional[SitePolicy] = None,
    record: bool = True,
    via: str = "package",
    wait_s: float = 0.0,
    lock_timeout_s: float = 5.0,
) -> Decision:
    """Check ``intent`` and, when ``record``, write the outcome atomically.

    With ``wait_s`` > 0 a refusal caused only by a short minimum interval is
    waited out (sleeping outside the lock) instead of returned.
    """
    policy = policy or load_policy(intent.site)
    ledger = Ledger(intent.site)
    deadline = time.monotonic() + wait_s
    while True:
        with ledger.locked(lock_timeout_s):
            now = time.time()
            events = ledger.events(since=now - 25 * HOUR)
            decision = evaluate(policy, intent, events, now=now)
            pause = decision.retry_after_s or 0.0
            can_wait = (
                not decision.allowed
                and decision.waitable
                and time.monotonic() + pause <= deadline
            )
            if record and not can_wait:
                ledger.append(_events_for(intent, decision, via, now))
        if not can_wait:
            return decision
        time.sleep(pause + 0.05)


KINDS = ("ssh", "poll", "submit", "retry")


def intent_for_kind(
    site: str,
    kind: str,
    *,
    purpose: str = "",
    key: Optional[str] = None,
    count: int = 1,
    queued: Optional[int] = None,
) -> Intent:
    """Build the Intent for ``count`` events of one ``kind`` (CLI and MCP)."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    intent = Intent(site, purpose=purpose or kind, queued=queued)
    if kind == "ssh":
        intent.new_connections = count
    elif kind == "poll":
        intent.polls = [key or "job-status"] * count
    elif kind == "submit":
        intent.submits = [key or f"manual-{time.time_ns()}-{i}" for i in range(count)]
    else:
        intent.retries = [key or purpose or "operation"] * count
    return intent


def record_retry(site: str, key: str, *, purpose: str = "") -> Decision:
    """Count one automatic retry of operation ``key``; refuse past the limit."""
    return acquire(Intent(site, purpose=purpose or key, retries=[key]))


def usage(site: str, *, now: Optional[float] = None) -> dict:
    """Current consumption against each enforced limit (read-only)."""
    policy = load_policy(site)
    now = time.time() if now is None else now
    events = Ledger(site).events(since=now - 25 * HOUR)
    rule = policy.rule("submit_max_per_window")
    window = float(rule.get("window_s") or 300)
    polls = [e for e in events if e.get("kind") == "poll"]
    return {
        "site": site,
        "ssh_new_connections_last_hour": len(times_of(events, "ssh", now - HOUR)),
        "ssh_new_connections_per_hour": policy.value("ssh_new_connections_per_hour"),
        "submits_in_window": len(times_of(events, "submit", now - window)),
        "submit_window_s": window,
        "submit_max_per_window": rule.get("value"),
        "last_poll_age_s": round(now - polls[-1]["t"], 1) if polls else None,
        "poll_min_interval_s": policy.value("poll_min_interval_s"),
        "refused_last_hour": sum(
            1 for e in events if e.get("kind") == "refused" and e["t"] >= now - HOUR
        ),
    }


def _site_for(connection: Connection, policies: list, resolver) -> Optional[SitePolicy]:
    site = match_site(connection.destination, policies)
    if site is not None:
        return site
    resolved = resolver(connection) if resolver else None
    if resolved and resolved != connection.destination:
        return match_site(connection.destination, policies, resolved)
    return None


def intents_for_analysis(
    analysis: Analysis,
    policies: list,
    *,
    resolver=None,
    is_reused=None,
    local: Optional[SitePolicy] = None,
    purpose: str = "",
) -> dict:
    """Group an analysed command into one Intent per site it touches."""
    intents: dict = {}

    def intent_for(policy: SitePolicy, host: str = "") -> Intent:
        if policy.site not in intents:
            intents[policy.site] = Intent(policy.site, host=host, purpose=purpose)
        return intents[policy.site]

    conn_site: dict = {}
    for index, connection in enumerate(analysis.connections):
        policy = _site_for(connection, policies, resolver)
        if policy is None:
            continue
        conn_site[index] = policy
        intent = intent_for(policy, connection.destination)
        if connection.control_only:
            continue
        if is_reused is not None and is_reused(connection):
            intent.reused_connections += 1
        else:
            intent.new_connections += 1

    for context, call in analysis.scheduler_calls:
        policy = conn_site.get(context) if context is not None else local
        if policy is None:
            continue
        intent = intent_for(policy)
        intent.scheduler_ops += 1
        if call.poll_key:
            intent.polls.append(call.poll_key)
        if call.is_submit:
            intent.submits.append(call.fingerprint())
        intent.approvals_needed += approval_hits(
            call, policy.approval_triggers("priority")
        )

    for context, category in analysis.forbidden:
        policy = conn_site.get(context)
        if policy is not None:
            intent_for(policy).forbidden.append(category)
    return intents


def guard_connection(
    host: str,
    *,
    tool: str = "ssh",
    remote_command: Optional[str] = None,
    purpose: str = "",
    queued: Optional[int] = None,
    wait_s: float = DEFAULT_WAIT_S,
    probe: bool = True,
    count_polls: bool = True,
    reused: Optional[bool] = None,
) -> Decision:
    """Check and record one connection scitex-hpc is about to make.

    Returns an allow Decision without touching the ledger when ``host`` is not
    a registered site. Raises :class:`PolicyViolation` on refusal, including
    when the ledger cannot be read in time (fail closed).

    ``count_polls=False`` is for the follow-up query of one logical status
    check (e.g. accounting after the queue said nothing), which is part of the
    same poll rather than a second one.

    ``reused`` states whether the caller really sends its command over an open
    shared connection. Without it the state of the master is asked, which is
    right only for a caller that runs plain ``ssh`` with the user's own config.
    """
    policies = load_all()
    analysis = Analysis(
        connections=[Connection(tool, host, remote_command=remote_command)]
    )
    if remote_command:
        analyze(remote_command, _context=0, _result=analysis)
    local = local_site(policies)
    if reused is not None:
        is_reused = lambda c: reused  # noqa: E731
    else:
        is_reused = (lambda c: master_alive(c.destination)) if probe else None
    intents = intents_for_analysis(
        analysis,
        policies,
        resolver=(lambda c: resolve_hostname(c.destination)) if probe else None,
        is_reused=is_reused,
        local=local,
        purpose=purpose or tool,
    )
    if local is not None and agent_detected():
        intents.setdefault(
            local.site, Intent(local.site, purpose=purpose)
        ).forbidden.append("ai_agent")
    decision = Decision("allow")
    for site, intent in intents.items():
        intent.queued = queued
        if not count_polls:
            intent.polls = []
        try:
            decision = acquire(intent, via="package", wait_s=wait_s)
        except LedgerBusy as exc:
            decision = Decision("deny", site, [f"cannot verify the policy: {exc}"])
        if not decision.allowed:
            raise PolicyViolation(decision)
    return decision


def guard_remote(host: str, command: str, **kwargs) -> Decision:
    """:func:`guard_connection` for ``ssh host command``."""
    return guard_connection(host, tool="ssh", remote_command=command, **kwargs)


def _serial_site(host: str, command: str) -> Optional[str]:
    policy = match_site(host, load_all()) or None
    if policy is None or not policy.value("scheduler_ops_serial", False):
        return None
    analysis = analyze(
        command, _context=0, _result=Analysis(connections=[Connection("ssh", host)])
    )
    return policy.site if analysis.scheduler_calls else None


def _shared_options(host: str, given=()) -> list:
    """Options for the shared connection to a registered site, else ``[]``.

    A caller who chose a ControlPath or ProxyCommand keeps that choice; a host
    outside every site is not looked at.
    """
    chosen = {str(o).split("=", 1)[0].strip().lower() for o in given}
    if chosen & {"controlpath", "controlmaster", "proxycommand"}:
        return []
    if _site_for(
        Connection("ssh", host),
        load_all(),
        lambda c: resolve_hostname(c.destination),
    ) is None:
        return []
    return shared_connection_options(host)


def guarded_runner(runner, *, probe: bool = True, count_polls: bool = True):
    """Wrap an ``exec_remote``-shaped callable with the policy check.

    Holds the site's scheduler lock around the call when the site requires
    strictly serial scheduler operations (TSUBAME 8.6).

    A runner with an ``ssh_opts`` parameter (``scitex_ssh.exec_remote``) opens
    a login of its own unless it is told otherwise. It is sent over the open
    shared connection when there is one that answers, and the ledger records
    what really happens: ``ssh_reuse`` then, ``ssh`` (a new login) otherwise.
    """
    takes_options = "ssh_opts" in inspect.signature(runner).parameters

    def run(host: str, command: str, *args, **kwargs):
        reused = None
        if takes_options:
            shared = _shared_options(host, kwargs.get("ssh_opts", ())) if probe else []
            reused = bool(shared)
            kwargs["ssh_opts"] = [*shared, *kwargs.get("ssh_opts", ())]
        guard_remote(
            host, command, probe=probe, count_polls=count_polls, reused=reused
        )
        site = _serial_site(host, command)
        if site is None:
            return runner(host, command, *args, **kwargs)
        with scheduler_lock(site):
            return runner(host, command, *args, **kwargs)

    run.__wrapped__ = runner
    return run


def guarded_syncer(syncer, *, probe: bool = True):
    """Wrap a ``scitex_ssh.sync_dir``-shaped callable with the policy check.

    As in :func:`guarded_runner`, a syncer with an ``ssh_opts`` parameter is
    sent over the open shared connection when one answers, and the ledger
    records what really happens: ``ssh_reuse`` then, ``ssh`` otherwise.
    """
    takes_options = "ssh_opts" in inspect.signature(syncer).parameters

    def run(host: str, local: str, remote: str, **kwargs):
        reused = None
        if takes_options:
            shared = _shared_options(host, kwargs.get("ssh_opts", ())) if probe else []
            reused = bool(shared)
            kwargs["ssh_opts"] = [*shared, *kwargs.get("ssh_opts", ())]
        guard_connection(
            host, tool="rsync", purpose="sync_dir", probe=probe, reused=reused
        )
        return syncer(host, local, remote, **kwargs)

    run.__wrapped__ = syncer
    return run


def exec_remote(host: str, command: str, *args, **kwargs):
    """Policy-checked drop-in for :func:`scitex_ssh.exec_remote`."""
    from scitex_ssh import exec_remote as _exec_remote

    return guarded_runner(_exec_remote)(host, command, *args, **kwargs)


def copy_from(host: str, src: str, dest: str, *, purpose: str = "copy_from"):
    """Policy-checked :func:`scitex_ssh.copy_from`, over the shared connection if one answers."""
    from scitex_ssh import copy_from as _copy_from

    shared = _shared_options(host)
    guard_connection(host, tool="scp", purpose=purpose, reused=bool(shared))
    return _copy_from(host, src, dest, ssh_opts=shared)
