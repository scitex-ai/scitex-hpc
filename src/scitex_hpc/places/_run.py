"""Send a folder and a command to the chosen machine through Slurm, bring results back."""

from __future__ import annotations

import re
import shlex
import subprocess
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath

from scitex_ssh import exec_remote, sync_dir

from ..site_policy._enforce import guarded_runner, guarded_syncer
from ._choose import Choice, Need, choose
from ._observe import observe
from ._pool import Pool
from ._priority import DEFAULT_LEVEL, LEVELS

# Never sent: environments (they do not work elsewhere), caches, and secrets.
# "+ " is rsync's sign for "send this one"; it must stand before the pattern that would drop it.
LEFT_OUT = (
    ".venv*", "venv", "node_modules", "__pycache__", ".pytest_cache", ".worktrees",
    "+ .env.example", ".env", ".env.*", "GITIGNORED", "secrets", "*.key", "*.pem",
)  # fmt: skip
RUNS = ".cache/scitex-hpc/runs"
# Removing an environment with many files takes minutes when the disk is busy.
REMOTE_STEP_WITHIN_S = 600
# HOME is read on the machine itself; nothing of the caller's environment is used.
START = (
    'export HOME="$(getent passwd "$(id -un)" | cut -d: -f6)" && cd "$HOME/{work}" && '
    'export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin" TMPDIR="$HOME/{tmp}" && '
    "exec nice -n 10 {command}"
)


@dataclass(frozen=True)
class RunResult:
    choice: Choice
    exit_code: int | None
    collected: tuple[str, ...] = ()
    # The copy on the machine when it could not be removed, relative to the home there.
    left_behind: str | None = None


def _ssh(host: str, command: str):
    return exec_remote(
        host,
        command,
        ssh_opts=("-o", "BatchMode=yes", "-o", "ConnectTimeout=10"),
        timeout=REMOTE_STEP_WITHIN_S,
    )


def _removed(ask, host: str, run_id: str) -> bool:
    """Remove the copy; a failure is told, it must not replace the command's own result."""
    try:
        # run_id is made in run() from hex digits only, so the path is always ours.
        return ask(host, f"rm -rf -- {RUNS}/{run_id}").returncode == 0
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return False


def _inside(path: str) -> str:
    parts = PurePosixPath(path).parts
    if not parts or path.startswith(("/", "~", "-")) or ".." in parts or re.search(r"\s", path):
        raise ValueError(f"{path!r} must be a folder inside the sent folder")
    return str(PurePosixPath(path))


def _slurm_options(pool, need, host, label, priority) -> list[str]:
    return [
        "srun", "--quiet", "--ntasks=1", f"--cpus-per-task={need.cpus}",
        f"--mem={need.memory_mib}M", f"--time={need.minutes}", f"--nodelist={host}",
        f"--nice={LEVELS[priority]}",
        *([f"--partition={pool.partition}"] if pool.partition else []),
        *([f"--gres=gpu:{need.gpus}"] if need.gpus else []),
        "--export=NONE", "--chdir=/", f"--job-name={label}",
    ]  # fmt: skip


def slurm_command(
    pool: Pool,
    need: Need,
    host: str,
    run_id: str,
    command: Sequence[str],
    label: str,
    priority: str = DEFAULT_LEVEL,
) -> list[str]:
    base = f"{RUNS}/{run_id}"
    # One string goes to a shell, several words are taken literally.
    words = ["bash", "-c", command[0]] if len(command) == 1 else list(command)
    start = START.format(work=f"{base}/work", tmp=f"{base}/tmp", command=shlex.join(words))
    return [*_slurm_options(pool, need, host, label, priority), "/bin/bash", "-c", start]


def run(
    pool: Pool,
    need: Need,
    folder: str | Path,
    command: Sequence[str],
    *,
    collect: Sequence[str] = (),
    priority: str = DEFAULT_LEVEL,
    runner=None,
    syncer=None,
    launcher=None,
    on_choice=None,
) -> RunResult:
    """Choose, send, run, bring back the folders in ``collect``, remove the copy.

    Results are brought back also when the command fails: its reports are needed
    then most of all. The copy on the machine is removed; if that fails, the result
    names it in ``left_behind``.

    ``priority`` orders commands that wait for the same machine: urgent, normal, night.
    A running command is never stopped for another. See ``priority_problem``.
    """
    source = Path(folder).expanduser().resolve()
    if not source.is_dir():
        raise ValueError(f"No such folder: {source}")
    if priority not in LEVELS:
        raise ValueError(f"priority must be one of {', '.join(LEVELS)}")
    if not command or not all(isinstance(word, str) and word for word in command):
        raise ValueError("A command is needed")
    wanted = tuple(_inside(path) for path in collect)
    choice = choose(pool, need, observe(pool.hosts, runner=runner))
    if on_choice is not None:
        on_choice(choice)
    if choice.host is None:
        return RunResult(choice, None)
    host, run_id = choice.host, uuid.uuid4().hex[:16]
    ask = guarded_runner(runner if runner is not None else _ssh)
    sync = guarded_syncer(syncer if syncer is not None else sync_dir)
    launch = launcher if launcher is not None else subprocess.run
    base = f"{RUNS}/{run_id}"
    label = re.sub(r"[^A-Za-z0-9_.-]", "-", source.name)[:24] or "run"
    if ask(host, f"mkdir -p -m 700 {base}/work {base}/tmp").returncode:
        raise RuntimeError(f"{host} could not make a folder for the run")
    try:
        sent = sync(host, f"{source}/", f"{base}/work/", direction="push", exclude=LEFT_OUT)
        if sent.returncode:
            raise RuntimeError(f"The folder did not reach {host}")
        code = launch(
            slurm_command(pool, need, host, run_id, command, label, priority),
            stdin=subprocess.DEVNULL,
        ).returncode
        missing = []
        for path in wanted:
            target = source / path
            new = not target.exists()
            target.parent.mkdir(parents=True, exist_ok=True)
            back = sync(host, f"{target}/", f"{base}/work/{path}/", direction="pull")
            if back.returncode:
                missing.append(path)
                # rsync makes the folder before it notices that nothing comes.
                if new and target.is_dir() and not any(target.iterdir()):
                    target.rmdir()
        if missing:
            raise RuntimeError(
                f"The command ended with {code}, but these did not come back: {', '.join(missing)}"
            )
        result = RunResult(choice, code, wanted)
    finally:
        removed = _removed(ask, host, run_id)
    return result if removed else replace(result, left_behind=base)
