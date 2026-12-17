"""Pure policy evaluation: (policy, intent, prior ledger events) -> Decision."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Optional

from ._approvals import active_approvals
from ._registry import SitePolicy

__all__ = ["HOUR", "Decision", "Intent", "PolicyViolation", "evaluate", "times_of"]

HOUR = 3600.0

FORBIDDEN_LABELS = {
    "ai_agent": "AI agents must not run on this site's login nodes",
    "resident_or_auto_restart": "resident, auto-restarting or detached programs are forbidden on login nodes",
    "parallel_build": "parallel builds are forbidden on login nodes; use a batch job",
    "ide_server": "IDE servers and notebooks are forbidden on login nodes",
    "cron": "cron is forbidden at this site",
    "tcp_server": "programs that open TCP ports are forbidden on login nodes",
    "ssh_out": "ssh out of the site's nodes is forbidden",
}


@dataclass
class Intent:
    """What one command is about to do at one site."""

    site: str
    host: str = ""
    purpose: str = ""
    new_connections: int = 0
    reused_connections: int = 0
    polls: list = field(default_factory=list)  # poll keys
    submits: list = field(default_factory=list)  # submission fingerprints
    retries: list = field(default_factory=list)  # explicit retry keys
    approvals_needed: list = field(default_factory=list)  # e.g. "-p -4"
    forbidden: list = field(default_factory=list)  # login-node categories
    scheduler_ops: int = 0
    queued: Optional[int] = None  # current queued+planned jobs, when known


@dataclass
class Decision:
    decision: str  # allow | deny | ask
    site: Optional[str] = None
    reasons: list = field(default_factory=list)
    retry_after_s: Optional[float] = None
    approval_id: Optional[str] = None
    waitable: bool = False  # every reason is a short wait

    @property
    def allowed(self) -> bool:
        return self.decision == "allow"

    def message(self) -> str:
        if self.allowed:
            return (
                f"scitex-hpc: allowed by the {self.site} policy"
                if self.site
                else "scitex-hpc: allowed"
            )
        if self.decision == "deny":
            head = f"scitex-hpc refused this under the {self.site} site policy"
        else:
            head = "scitex-hpc needs a human to confirm this"
        text = head + ":\n" + "\n".join(f"  - {r}" for r in self.reasons)
        if self.retry_after_s is not None:
            text += f"\nThe limit frees up in {int(self.retry_after_s + 0.999)} s; do not retry sooner."
        return text

    def as_dict(self) -> dict:
        return asdict(self)


class PolicyViolation(RuntimeError):
    """Raised by scitex-hpc when a site policy forbids the action."""

    def __init__(self, decision: Decision):
        super().__init__(decision.message())
        self.decision = decision


def times_of(events: list, kind: str, since: float, **match) -> list:
    """Sorted times of allowed ``kind`` events at or after ``since``."""
    return sorted(
        e["t"]
        for e in events
        if e.get("kind") == kind
        and e.get("decision", "allowed") == "allowed"
        and e["t"] >= since
        and all(e.get(k) == v for k, v in match.items())
    )


def _window_retry(times: list, adding: int, limit: int, window: float, now: float):
    """Seconds until enough events leave the window for ``adding`` more."""
    if adding > limit:
        return None
    index = len(times) + adding - limit - 1
    if index < 0 or index >= len(times):
        return None
    return max(0.0, times[index] + window - now)


class _Collector:
    def __init__(self, policy: SitePolicy):
        self.policy = policy
        self.reasons: list = []
        self.retry_after: list = []
        self.hard = False

    def refuse(self, rule: str, text: str, after=None, wait: bool = False) -> None:
        cite = self.policy.citation(rule)
        self.reasons.append(
            f"{text} (rule {rule}" + (f"; {cite}" if cite else "") + ")"
        )
        if after is not None:
            self.retry_after.append(after)
        if not wait:
            self.hard = True


def _check_forbidden(c: _Collector, intent: Intent) -> None:
    forbidden = set(c.policy.value("login_node_forbidden", []) or [])
    for category in dict.fromkeys(intent.forbidden):
        if category in forbidden:
            label = FORBIDDEN_LABELS.get(
                category, f"{category} is forbidden on login nodes"
            )
            c.refuse("login_node_forbidden", label)


def _check_ssh(c: _Collector, intent: Intent, events: list, now: float) -> None:
    limit = c.policy.value("ssh_new_connections_per_hour")
    if limit is None or not intent.new_connections:
        return
    times = times_of(events, "ssh", now - HOUR)
    if len(times) + intent.new_connections > limit:
        c.refuse(
            "ssh_new_connections_per_hour",
            f"{len(times)} new SSH connections in the last hour; the limit is {limit}. "
            "Reuse an open ControlMaster connection instead of opening new ones",
            _window_retry(times, intent.new_connections, limit, HOUR, now),
        )


def _check_polls(c: _Collector, intent: Intent, events: list, now: float) -> None:
    interval = c.policy.value("poll_min_interval_s")
    if interval is None:
        return
    for key in dict.fromkeys(intent.polls):
        times = times_of(events, "poll", now - interval, key=key)
        if times:
            c.refuse(
                "poll_min_interval_s",
                f"a {key} poll ran {now - times[-1]:.0f} s ago; at most one per {interval} s",
                times[-1] + interval - now,
            )


def _check_submits(c: _Collector, intent: Intent, events: list, now: float) -> None:
    if not intent.submits:
        return
    rule = c.policy.rule("submit_max_per_window")
    cap, window = rule.get("value"), float(rule.get("window_s") or 0)
    if cap is not None and window:
        times = times_of(events, "submit", now - window)
        if len(times) + len(intent.submits) > cap:
            c.refuse(
                "submit_max_per_window",
                f"{len(times)} submissions in the last {window:.0f} s; at most {cap}",
                _window_retry(times, len(intent.submits), cap, window, now),
            )
    gap = c.policy.value("submit_min_interval_s")
    if gap is not None:
        times = times_of(events, "submit", now - gap)
        if times:
            c.refuse(
                "submit_min_interval_s",
                f"the previous submission was {now - times[-1]:.1f} s ago; wait at least {gap} s",
                times[-1] + gap - now,
                wait=True,
            )
    queued_cap = c.policy.value("submit_max_queued")
    if queued_cap is not None and intent.queued is not None:
        if intent.queued + len(intent.submits) > queued_cap:
            c.refuse(
                "submit_max_queued",
                f"{intent.queued} jobs queued or planned; at most {queued_cap}",
            )


def _check_retries(c: _Collector, intent: Intent, events: list, now: float) -> None:
    retries = c.policy.value("max_retries_per_operation")
    if retries is None:
        return
    window = float(c.policy.rule("max_retries_per_operation").get("window_s") or HOUR)
    for fp in dict.fromkeys(intent.submits):
        done = len(times_of(events, "submit", now - window, fp=fp))
        if done > retries:
            c.refuse(
                "max_retries_per_operation",
                f"this identical submission already ran {done} times in the last "
                f"{window / 60:.0f} min (1 attempt + {retries} retries allowed); "
                "stop and find the cause instead of retrying",
            )
    for key in dict.fromkeys(intent.retries):
        done = len(times_of(events, "retry", now - window, key=key))
        if done + 1 > retries:
            c.refuse(
                "max_retries_per_operation",
                f"operation {key!r} was already retried {done} times; at most {retries}",
            )


def evaluate(
    policy: SitePolicy,
    intent: Intent,
    events: list,
    *,
    now: Optional[float] = None,
    approvals: Optional[list] = None,
) -> Decision:
    """Decide ``intent`` against ``policy`` given prior ledger ``events``."""
    now = time.time() if now is None else now
    c = _Collector(policy)
    _check_forbidden(c, intent)
    _check_ssh(c, intent, events, now)
    _check_polls(c, intent, events, now)
    _check_submits(c, intent, events, now)
    _check_retries(c, intent, events, now)
    approval_id = None
    if intent.approvals_needed:
        found = (
            approvals
            if approvals is not None
            else active_approvals(policy.site, "priority", now)
        )
        if found:
            approval_id = found[-1].get("id")
        else:
            c.refuse(
                "approval_required",
                f"{', '.join(dict.fromkeys(intent.approvals_needed))} needs the user's "
                "explicit approval. The user records it with: scitex-hpc approve "
                f"{policy.site} priority --by <name> --ref <evidence>",
            )
    if not c.reasons:
        return Decision("allow", policy.site, approval_id=approval_id)
    return Decision(
        "deny",
        policy.site,
        c.reasons,
        max(c.retry_after) if c.retry_after else None,
        waitable=not c.hard,
    )
