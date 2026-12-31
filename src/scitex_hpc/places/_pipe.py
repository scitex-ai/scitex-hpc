"""Place a filter on a pool without a run folder."""

from __future__ import annotations

import math
import shlex
import time
from collections.abc import Sequence
from contextlib import ExitStack, contextmanager
from pathlib import Path

from ._choose import Need, choose
from ._observe import observe
from ._pool import Pool
from ._priority import DEFAULT_LEVEL, LEVELS
from ._run import _slurm_options
from ._transport import PipeError, PipeResult, transfer


@contextmanager
def _submission(host, argv, deadline):
    """A local scheduler submission, not another login. Never record stdin."""
    from ..site_policy._commands import analyze
    from ..site_policy._enforce import acquire, intents_for_analysis
    from ..site_policy._evaluate import PolicyViolation
    from ..site_policy._ledger import scheduler_lock
    from ..site_policy._probe import agent_detected, local_site
    from ..site_policy._registry import load_all, match_site

    policies = load_all()
    analysis = analyze(shlex.join(argv))
    if analysis.unsure or not analysis.scheduler_calls:
        raise RuntimeError("cannot verify the site policy for this submission")
    local = local_site(policies)
    sites = {p.site: p for p in (local, match_site(host, policies)) if p is not None}
    with ExitStack() as locks:
        for name, site in sorted(sites.items()):
            if site.value("scheduler_ops_serial", False):
                locks.enter_context(
                    scheduler_lock(name, timeout_s=_remaining(deadline))
                )
        for name, site in sites.items():
            intents = intents_for_analysis(
                analysis, policies, local=site, purpose="places.pipe"
            )
            intent = intents[name]
            if site == local and agent_detected():
                intent.forbidden.append("ai_agent")
            decision = acquire(intent, lock_timeout_s=_remaining(deadline))
            if not decision.allowed:
                raise PolicyViolation(decision)
        _remaining(deadline)
        yield


def _remaining(deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError("no free machine before wait_s")
    return left


def pipe(
    command: Sequence[str] | str,
    data: bytes,
    need: Need,
    pool: Pool,
    *,
    wait_s: float,
    run_s: float,
    priority: str = DEFAULT_LEVEL,
    observer=observe,
    launcher=None,
) -> PipeResult:
    """Run a stream filter. Only argv and byte counts are job arguments.

    One string is a shell command as in run(). Several words are literal.
    The filter must read stdin and finish before the smaller of run_s and
    the requested wall time. stderr is represented by a byte count only.
    The caller owns output. No data is copied into a run directory.

    Slurm carries stdin and stdout between machines without encryption unless
    the cluster has TLS switched on. Encrypt confidential data before the call,
    or use it only on a network where that is acceptable.
    """
    if not isinstance(data, bytes):
        raise TypeError("data must be bytes")
    if priority not in LEVELS:
        raise ValueError(f"priority must be one of {', '.join(LEVELS)}")
    if any(not math.isfinite(s) or s <= 0 for s in (wait_s, run_s)):
        raise ValueError("wait_s and run_s must be positive finite seconds")
    words = [command] if isinstance(command, str) else list(command)
    if (
        not words
        or not words[0]
        or not all(isinstance(w, str) and "\0" not in w for w in words)
    ):
        raise ValueError("a command is required")
    if len(words) == 1:
        words = ["/bin/bash", "-c", words[0]]

    deadline = time.monotonic() + wait_s
    choice = choose(pool, need, observer(pool.hosts))
    if choice.host is None:
        raise PipeError("no free machine in this pool", choice)
    limit = min(run_s, need.minutes * 60)
    task = Path(__file__).with_name("_pipe_worker.py").read_text(encoding="utf-8")
    argv = [
        *_slurm_options(pool, need, choice.host, "pipe", priority),
        "--quit-on-interrupt",
        "--kill-on-bad-exit=1",
        f"--immediate={math.ceil(_remaining(deadline))}",
        "/usr/bin/python3",
        "-I",
        "-B",
        "-S",
        "-c",
        task,
        str(len(data)),
        str(limit),
        *words,
    ]
    with _submission(choice.host, argv, deadline):
        task_argv = launcher(argv) if launcher else argv
        return transfer(choice, task_argv, data, deadline, limit)
