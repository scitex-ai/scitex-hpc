"""Pure scheduler command generation: no SSH, files, or submissions."""

from __future__ import annotations

import secrets
import shlex
from dataclasses import dataclass

from ._charge import Charge, tsubame_charge
from ._models import BatchRequest, HostProfile, identifier

# Grid Engine reads job-script lines that start with the ``-C`` prefix (default
# "#$") as qsub options. Every option is passed on the command line instead, so
# the script must carry no directives at all. The prefix cannot be empty: TSUBAME
# 4.0's Grid Engine rejects ``-C ''`` with a script on stdin ("Script length does
# not match declared length"), observed 2026-12-06. It is therefore drawn fresh
# for every plan, and the generated script is checked against it before the plan
# is returned, so the property is enforced rather than assumed.
GRID_ENGINE_DIRECTIVE_PREFIX_STEM = "#SCITEX_HPC_"


def grid_engine_directive_prefix() -> str:
    """Return a fresh, unpredictable ``qsub -C`` prefix for one submission."""
    return GRID_ENGINE_DIRECTIVE_PREFIX_STEM + secrets.token_hex(16)


def check_grid_engine_directives(
    script: str, prefix: str, expected: tuple[str, ...] = ()
) -> None:
    """Refuse a script whose directive lines differ from the planner's own.

    Any line containing ``prefix`` counts (not only lines starting with it), and
    every line break Python recognises splits lines, so the check is stricter
    than Grid Engine's own scan.
    """
    if not prefix or prefix.isspace():
        raise ValueError("Grid Engine directive prefix must be non-empty")
    found = tuple(line for line in script.splitlines() if prefix in line)
    if found != tuple(expected):
        raise ValueError(
            "Refusing to submit: the generated Grid Engine job script contains "
            "lines matching its directive prefix that the planner did not produce"
        )


def path_argument(path: str) -> str:
    # Preserve home expansion without evaluating characters in the path.
    return (
        '"$HOME"/' + shlex.quote(path[2:])
        if path.startswith("~/")
        else shlex.quote(path)
    )


def login_command(command: str) -> str:
    return "bash -lc " + shlex.quote(command)


@dataclass(frozen=True)
class SubmissionPlan:
    host: str
    scheduler: str
    name: str
    command: str
    requested: dict[str, int]
    planned: dict[str, int]
    warnings: tuple[str, ...]
    stdout_path: str
    stderr_path: str
    billing_account: str | None
    resource_type: str | None
    allocation_observed: bool = False
    dialect: str | None = None
    directive_prefix: str | None = None
    # What the site will charge; None where jobs cost nothing or the price is unknown.
    charge: Charge | None = None


def plan_job(
    profile: HostProfile,
    spec: BatchRequest,
    *,
    name: str,
    directive_prefix: str | None = None,
) -> SubmissionPlan:
    """Resolve a single-node batch plan without consuming cluster resources.

    ``directive_prefix`` overrides the freshly drawn Grid Engine prefix; it is
    still checked against the script, so an override cannot weaken the check.
    """
    identifier(name, "job name")
    if "$" in spec.working_directory or "%" in spec.working_directory:
        raise ValueError(
            "Scheduler log paths do not support '$' or '%' in working_directory"
        )
    if profile.scheduler == "grid-engine" and any(
        separator in spec.working_directory for separator in (",", ":")
    ):
        raise ValueError(
            "Grid Engine log paths do not support ',' or ':' in working_directory"
        )
    if (
        profile.max_walltime_seconds
        and spec.walltime_seconds > profile.max_walltime_seconds
    ):
        raise ValueError("requested walltime exceeds this profile's declared limit")
    requested = {key: getattr(spec, key) for key in ("cpus", "memory_mib", "gpus")}
    allocated = dict(requested)
    warnings = []
    priority_args = []
    if spec.priority is not None:
        if profile.priority_range is None:
            raise ValueError("this profile does not declare a priority_range")
        low, high = profile.priority_range
        if not low <= spec.priority <= high:
            raise ValueError(
                f"priority {spec.priority} is outside this profile's range {low}..{high}"
            )
        if profile.scheduler == "slurm":
            priority_args = [f"--nice={spec.priority}"]
        else:
            priority_args = ["-p", str(spec.priority)]
        if (
            profile.scheduler == "grid-engine"
            and profile.priority_default is not None
            and spec.priority > profile.priority_default
        ):
            warnings.append(
                "Priority above the site default; the site may charge more points for it."
            )
    prefix = None
    charge = None
    hours, remainder = divmod(spec.walltime_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    walltime = f"{hours:02}:{minutes:02}:{seconds:02}"
    base = spec.working_directory.rstrip("/") + "/.scitex-hpc/logs"
    if profile.scheduler == "slurm":
        days, day_hours = divmod(hours, 24)
        if days:
            walltime = f"{days}-{day_hours:02}:{minutes:02}:{seconds:02}"
        stdout, stderr = f"{base}/{name}-%j.out", f"{base}/{name}-%j.err"
        args = [
            "sbatch",
            "--parsable",
            "--nodes=1",
            "--ntasks=1",
            f"--job-name={name}",
            f"--cpus-per-task={spec.cpus}",
            f"--mem={spec.memory_mib}M",
            f"--time={walltime}",
        ]
        if profile.account:
            args.append(f"--account={profile.account}")
        if profile.partition:
            args.append(f"--partition={profile.partition}")
        if spec.gpus:
            args.append(f"--gpus={spec.gpus}")
        args += priority_args
    else:
        bundle = profile.bundle
        assert bundle is not None  # HostProfile validates the backend contract.
        allocated = {key: getattr(bundle, key) for key in requested}
        if any(requested[k] > allocated[k] for k in requested):
            raise ValueError(
                "request exceeds the explicitly selected Grid Engine resource bundle"
            )
        if allocated != requested:
            warnings.append(
                "The configured resource bundle allocates more than the requested minima; review usage and site charges."
            )
        priority = (
            spec.priority if spec.priority is not None else profile.priority_default
        )
        try:
            charge = tsubame_charge(
                bundle.resource_type, spec.walltime_seconds, priority=priority
            )
        except ValueError as unknown:
            warnings.append(f"The cost of this job is not known: {unknown}.")
        stdout, stderr = f"{base}/{name}.$JOB_ID.out", f"{base}/{name}.$JOB_ID.err"
        prefix = directive_prefix or grid_engine_directive_prefix()
        args = [
            "qsub",
            "-clear",
            "-terse",
            "-C",
            prefix,
            "-S",
            "/bin/bash",
            "-cwd",
            "-N",
            name,
            "-g",
            profile.account,
            "-l",
            f"{bundle.resource_type}=1",
            "-l",
            f"h_rt={walltime}",
            *priority_args,
        ]
    # Redirection paths may contain spaces; scheduler arguments are individually
    # quoted. No workload content is ever rendered into #SBATCH/#$ directives.
    script = (
        "#!/bin/bash\nset -o pipefail\ncd -- "
        + path_argument(spec.working_directory)
        + " || exit 125\n"
    )
    if profile.module_init:
        script += "source " + path_argument(profile.module_init) + " || exit 125\n"
    if profile.modules:
        script += "type module >/dev/null 2>&1 || exit 125\n"
        script += "module load " + shlex.join(profile.modules) + " || exit 125\n"
    script += "exec -- " + shlex.join(spec.argv) + "\n"
    if prefix is not None:
        # The planner emits no directive lines; all options are arguments above.
        check_grid_engine_directives(script, prefix, expected=())
    cwd, logs = path_argument(spec.working_directory), path_argument(base)
    output_flag, error_flag = (
        ("--output", "--error") if profile.scheduler == "slurm" else ("-o", "-e")
    )
    # Home-relative paths must be expanded by the remote login shell, before
    # passing them to the scheduler. JOB_ID and %j remain scheduler placeholders.
    submit = (
        shlex.join(args)
        + " "
        + output_flag
        + " "
        + path_argument(stdout)
        + " "
        + error_flag
        + " "
        + path_argument(stderr)
    )
    clear_environment = (
        'for scitex_hpc_var in "${!SBATCH_@}"; do unset "$scitex_hpc_var" || exit 125; done\n'
        if profile.scheduler == "slurm"
        else ""
    )
    command = login_command(
        clear_environment
        + f"mkdir -p -- {logs} && cd -- {cwd} && printf %s {shlex.quote(script)} | {submit}"
    )
    return SubmissionPlan(
        profile.host,
        profile.scheduler,
        name,
        command,
        requested,
        allocated,
        tuple(warnings),
        stdout,
        stderr,
        profile.account,
        profile.bundle.resource_type if profile.bundle else None,
        dialect=profile.dialect,
        directive_prefix=prefix,
        charge=charge,
    )
