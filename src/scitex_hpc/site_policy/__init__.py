"""HPC site usage policies, enforced mechanically.

A declarative policy per site (shipped YAML with a cited source for every
rule, overridable per user and per project), a host-wide ledger shared by
every process and agent of the user, and the checks scitex-hpc runs before
any ssh, poll, submit or retry it performs. ``scitex-hpc hook check`` applies
the same checks to commands an AI agent is about to run.

Python API::

    from scitex_hpc import site_policy as sp

    sp.load_policy("tsubame4").value("ssh_new_connections_per_hour")   # 30
    sp.acquire(sp.Intent("tsubame4", new_connections=1, purpose="tunnel"))
    sp.check_command("ssh tsubame 'qsub -p -4 job.sh'")                  # deny
    sp.approve("tsubame4", "priority", by="Y. Watanabe", ref="mail 2026-12-17")

The building blocks scitex-hpc itself uses (``exec_remote``,
``guarded_runner``, ``scheduler_lock``, the command analyser) live in the
private submodules and are not part of this public surface.
"""

from ._approvals import active_approvals, approve, revoke
from ._enforce import acquire, guard_connection, record_retry, usage
from ._evaluate import Decision, Intent, PolicyViolation
from ._hook import check_command
from ._ledger import Ledger, LedgerBusy
from ._registry import PolicyError, SitePolicy, list_sites, load_policy

__all__ = [
    "Decision",
    "Intent",
    "Ledger",
    "LedgerBusy",
    "PolicyError",
    "PolicyViolation",
    "SitePolicy",
    "acquire",
    "active_approvals",
    "approve",
    "check_command",
    "guard_connection",
    "list_sites",
    "load_policy",
    "record_retry",
    "revoke",
    "usage",
]
