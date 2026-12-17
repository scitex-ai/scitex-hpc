"""``scitex-hpc hook check``: an agent PreToolUse gate for HPC site policies.

Reads the pending tool call (Claude Code PreToolUse JSON on stdin, or
``--command``), finds every ssh/scp/sftp/rsync to a registered site and every
scheduler command run there, checks the site policy and the shared ledger,
records what will run, and answers allow / deny / ask.

Fail-safe rules:

* a command that mentions no HPC tool and no scitex-hpc state is passed
  through untouched and fast (no YAML, no subprocess);
* any internal error, unparsable command or busy ledger on a command that
  DOES mention an HPC tool answers ``ask`` (a human decides), never allow;
* an allowed command produces no output, so the agent's normal permission
  rules still apply (the hook never grants anything by itself).
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass
from typing import Optional

from ._commands import TRIGGER_RE, analyze

__all__ = ["HookResult", "check_command", "decide", "main"]

_STATE_RE = re.compile(r"\.scitex/hpc/(ledger|approvals|policies)\b")
#: Redirecting the state directories would give a command a private, empty
#: ledger, i.e. a fresh budget nobody else sees.
_STATE_ENV_RE = re.compile(
    r"(?<![\w])(SCITEX_DIR|SCITEX_HPC_LEDGER_DIR|SCITEX_HPC_APPROVALS_DIR|"
    r"SCITEX_HPC_LOCAL_SITE)="
)
_READ_ONLY = {
    "cat",
    "head",
    "tail",
    "less",
    "more",
    "wc",
    "jq",
    "ls",
    "grep",
    "rg",
    "stat",
    "file",
}
_FILE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}


@dataclass
class HookResult:
    decision: str  # allow | deny | ask | pass (not our business)
    reason: str = ""


def _mentions_state(command: str) -> bool:
    if _STATE_ENV_RE.search(command) and (
        TRIGGER_RE.search(command) or "scitex-hpc" in command or "scitex_hpc" in command
    ):
        return True
    if not _STATE_RE.search(command) and not (
        os.environ.get("SCITEX_HPC_LEDGER_DIR")
        and os.environ["SCITEX_HPC_LEDGER_DIR"] in command
    ):
        return False
    words = command.strip().split()
    head = os.path.basename(words[0]) if words else ""
    if head in _READ_ONLY and not re.search(r"[>|;&`$]", command):
        return False
    return not command.strip().startswith("scitex-hpc ")


def _guard_state_path(path: str) -> Optional[HookResult]:
    if path and _STATE_RE.search(os.path.expanduser(path).replace(os.sep, "/")):
        return HookResult(
            "ask",
            "This edits scitex-hpc's policy, ledger or approval records. Agents may not "
            "change their own limits or approvals; a human must confirm.",
        )
    return None


def decide(
    payload: dict,
    *,
    record: bool = True,
    probe: bool = True,
) -> HookResult:
    """Decide one tool call. Never raises."""
    tool = payload.get("tool_name") or "Bash"
    tool_input = payload.get("tool_input") or {}
    if tool in _FILE_TOOLS:
        return _guard_state_path(
            str(tool_input.get("file_path") or tool_input.get("notebook_path") or "")
        ) or HookResult("pass")
    if tool != "Bash":
        return HookResult("pass")
    command = str(tool_input.get("command") or "")
    triggered = bool(TRIGGER_RE.search(command))
    try:
        return _decide_bash(command, triggered, record=record, probe=probe)
    except Exception as exc:  # fail safe: a human decides
        if triggered or "scitex-hpc" in command:
            return HookResult(
                "ask",
                f"scitex-hpc hook could not check this command ({type(exc).__name__}: {exc}).",
            )
        return HookResult("pass")


def _decide_bash(
    command: str, triggered: bool, *, record: bool, probe: bool
) -> HookResult:
    from ._probe import local_site
    from ._registry import load_all

    policies = load_all()
    local = local_site(policies)
    if local is not None and "ai_agent" in (
        local.value("login_node_forbidden", []) or []
    ):
        return HookResult(
            "deny",
            f"This agent is running on a {local.site} login node, where AI agents must not run "
            f"(rule login_node_forbidden; {local.citation('login_node_forbidden')}). "
            "Stop and run the agent off the site.",
        )
    if _mentions_state(command):
        return HookResult(
            "ask",
            "This command touches scitex-hpc's ledger, approvals or policies. Agents may not "
            "change their own limits or approvals; a human must confirm.",
        )
    if not triggered and "approve" not in command:
        return HookResult("pass")
    analysis = analyze(command)
    if analysis.approve_invocations:
        return HookResult(
            "ask",
            "Recording a user approval for a priority option must come from the user. "
            "Confirm only if the user really approved it.",
        )
    if analysis.unsure:
        return HookResult(
            "ask", f"scitex-hpc could not analyse this HPC command: {analysis.unsure}."
        )
    if not triggered:
        return HookResult("pass")

    from ._enforce import acquire, intents_for_analysis
    from ._ledger import LedgerBusy
    from ._probe import master_alive, resolve_hostname

    intents = intents_for_analysis(
        analysis,
        policies,
        resolver=(lambda c: resolve_hostname(c.destination, c.ssh_options))
        if probe
        else None,
        is_reused=(lambda c: master_alive(c.destination, c.ssh_options))
        if probe
        else None,
        local=local,
        purpose="agent: " + command[:120],
    )
    if not intents:
        return HookResult("pass")
    denials = []
    for site, intent in intents.items():
        try:
            decision = acquire(intent, via="hook", record=record)
        except LedgerBusy as exc:
            return HookResult(
                "ask", f"scitex-hpc could not read the {site} ledger in time ({exc})."
            )
        if not decision.allowed:
            denials.append(decision.message())
    if denials:
        return HookResult("deny", "\n".join(denials))
    return HookResult("allow", "within " + ", ".join(sorted(intents)) + " policy")


def check_command(command: str, *, record: bool = False) -> dict:
    """Would the agent hook allow ``command``? Returns ``{decision, reason}``.

    ``decision`` is ``allow`` (within every touched site's policy), ``pass``
    (touches no registered site), ``deny`` or ``ask``. By default this only
    checks; ``record=True`` also books the usage, as the hook does.
    """
    result = decide(
        {"tool_name": "Bash", "tool_input": {"command": command}}, record=record
    )
    return {"decision": result.decision, "reason": result.reason}


def _out(text: str) -> None:
    import scitex_logging as slogging  # imported only when there is output

    slogging.getPlainConsole(__name__).emit(text)


def _emit(result: HookResult, fmt: str) -> int:
    if fmt == "plain":
        if result.decision in ("allow", "pass"):
            _out(result.decision)
            return 0
        _out(f"{result.decision}: {result.reason}")
        return 2 if result.decision == "deny" else 3
    if fmt == "json":
        _out(json.dumps({"decision": result.decision, "reason": result.reason}))
        return 0
    # Claude Code PreToolUse. Allow/pass print nothing: the hook never grants
    # a permission the agent would not otherwise have.
    if result.decision in ("deny", "ask"):
        _out(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": result.decision,
                        "permissionDecisionReason": result.reason,
                    }
                }
            )
        )
    return 0


def main(argv: Optional[list] = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="scitex-hpc hook check")
    parser.add_argument(
        "--command", help="check this shell command instead of reading JSON on stdin"
    )
    parser.add_argument(
        "--format", choices=("claude", "plain", "json"), default="claude"
    )
    parser.add_argument(
        "--no-record", action="store_true", help="check only; do not write the ledger"
    )
    args = parser.parse_args(argv)
    if args.command is not None:
        payload = {"tool_name": "Bash", "tool_input": {"command": args.command}}
    else:
        try:
            payload = json.loads(sys.stdin.read() or "{}")
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
    return _emit(decide(payload, record=not args.no_record), args.format)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
