"""HPC batch dispatch and persistent Slurm allocations for SciTeX.

``scheduler`` provides a scheduler-neutral single-node batch interface for
Slurm and the TSUBAME Grid Engine dialect. The following compatibility exports remain Slurm-specific.

Dispatch verbs exported from ``scitex_hpc``.

- ``JobConfig`` is the config struct shared by every dispatch verb.
- ``srun`` runs a blocking interactive job via srun.
- ``sbatch`` submits an async batch job and returns the job ID.
- ``sync`` rsyncs a project tree to the HPC host.
- ``poll_job`` checks sacct status for a job ID.
- ``job_stats`` returns a per-job (and per-array-task) resource report.
- ``fetch_result`` scps the full output of a sbatch job.
- ``job_liveness`` decides ALIVE / DEAD / UNKNOWN for a SLURM job, with
  evidence — the authoritative dead-signal instrument. DEAD requires
  positive evidence from two tools; any query failure is UNKNOWN, never
  DEAD, because a false DEAD would let a consumer tombstone a live agent.

HPC-awareness helpers (Phase 1 of the HPC-aware Apptainer story).
Pairs with the inside-SIF apptainer bundle in
scitex-agent-container#239 (operator decision 2026-05-28, Telegram
msgs 6705 and 6709).

- ``detect_module_system`` returns ``'lmod'``, ``'tcl'``, or ``None``.
- ``module_load`` runs ``module load X`` and returns the env-var diff.
- ``load_apptainer`` resolves the apptainer binary via Lmod if needed.

No cluster names are baked in.
Defaults resolve via cascade — explicit ``JobConfig(...)``,
``SCITEX_HPC_*`` env vars, ``~/.scitex/{hpc,dev}/config.yaml``
(``hpc.defaults.*``), then cluster-agnostic fallbacks.
Set your ``host`` / ``partition`` once in user config and forget.

Scientific workloads belong on allocated compute nodes. Legacy dispatch uses
srun/sbatch; scheduler-neutral batch work uses its configured scheduler.
"""

from __future__ import annotations

try:
    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import version as _v

    try:
        __version__ = _v("scitex-hpc")
    except PackageNotFoundError:
        __version__ = "0.0.0+local"
    del _v, PackageNotFoundError
except ImportError:  # pragma: no cover — only on ancient Pythons
    __version__ = "0.0.0+local"
# Exports resolve lazily (PEP 562) so light entry points -- above all the
# agent hook, which runs before every shell command an agent issues -- do not
# pay for pydantic, scitex-ssh and the scheduler stack they never touch.
_EXPORTS = {
    "scheduler": (".scheduler", None),
    "site_policy": (".site_policy", None),
    "HPC_DEFAULTS": ("._config", "HPC_DEFAULTS"),
    "JobConfig": ("._config", "JobConfig"),
    "AssociationPolicyEvidence": ("._customer_policy", "AssociationPolicyEvidence"),
    "CustomerPolicyEvidence": ("._customer_policy", "CustomerPolicyEvidence"),
    "CustomerPolicyRequirements": ("._customer_policy", "CustomerPolicyRequirements"),
    "JobAllocationEvidence": ("._customer_policy", "JobAllocationEvidence"),
    "QosPolicyEvidence": ("._customer_policy", "QosPolicyEvidence"),
    "TresValue": ("._customer_policy", "TresValue"),
    "validate_customer_policy": ("._customer_policy", "validate_customer_policy"),
    "sbatch": ("._dispatch", "sbatch"),
    "srun": ("._dispatch", "srun"),
    "job_stats": ("._job_stats", "job_stats"),
    "LivenessResult": ("._liveness", "LivenessResult"),
    "job_liveness": ("._liveness", "job_liveness"),
    "detect_module_system": ("._modules", "detect_module_system"),
    "load_apptainer": ("._modules", "load_apptainer"),
    "module_load": ("._modules", "module_load"),
    "Reservation": ("._reservation", "Reservation"),
    "fetch_result": ("._results", "fetch_result"),
    "poll_job": ("._results", "poll_job"),
    "sync": ("._sync", "sync"),
    "compute_cancel": (".scheduler", "compute_cancel"),
    "compute_plan": (".scheduler", "compute_plan"),
    "compute_status": (".scheduler", "compute_status"),
    "compute_submit": (".scheduler", "compute_submit"),
}


def __getattr__(name):
    try:
        module_name, attr = _EXPORTS[name]
    except KeyError:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from None
    import importlib

    module = importlib.import_module(module_name, __name__)
    value = module if attr is None else getattr(module, attr)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(_EXPORTS))


__all__ = [
    "__version__",
    "HPC_DEFAULTS",
    "AssociationPolicyEvidence",
    "CustomerPolicyEvidence",
    "CustomerPolicyRequirements",
    "JobConfig",
    "JobAllocationEvidence",
    "QosPolicyEvidence",
    "LivenessResult",
    "Reservation",
    "detect_module_system",
    "fetch_result",
    "job_liveness",
    "job_stats",
    "load_apptainer",
    "module_load",
    "poll_job",
    "sbatch",
    "srun",
    "sync",
    "scheduler",
    "site_policy",
    "compute_plan",
    "compute_submit",
    "compute_status",
    "compute_cancel",
    "TresValue",
    "validate_customer_policy",
]
