"""SSH forced-command gate: a key that can run TSUBAME job actions, never a shell.

Installed in ``authorized_keys`` as ``command="scitex-hpc gate"``; sshd puts
the client's requested command in ``SSH_ORIGINAL_COMMAND``. The gate splits it
with ``shlex``, accepts one verb from a fixed table (submit, status, fetch,
cancel, push-code, tunnel, help), checks profiles and paths against ``gate.yaml``
allowlists, calls scitex-hpc Python code with typed values, and appends one
JSON line per invocation to a 0600 audit log. Missing or invalid config
refuses everything. See docs: "Installing the gate (forced command)".
"""

from ._config import (
    DEFAULT_TUNNEL_PORT,
    ENV_CONFIG,
    GateConfig,
    GateConfigError,
    ProfilePolicy,
    check_directory_permissions,
    default_config_path,
    load_gate_config,
)
from ._policy import (
    VERBS,
    AuthorizedRequest,
    GateRefusal,
    GateRequest,
    authorize,
    parse_command,
)
from ._run import EXIT_FAILED, EXIT_OK, EXIT_REFUSED, run_gate

__all__ = [
    "DEFAULT_TUNNEL_PORT",
    "ENV_CONFIG",
    "EXIT_FAILED",
    "EXIT_OK",
    "EXIT_REFUSED",
    "VERBS",
    "AuthorizedRequest",
    "GateConfig",
    "GateConfigError",
    "GateRefusal",
    "GateRequest",
    "ProfilePolicy",
    "authorize",
    "check_directory_permissions",
    "default_config_path",
    "load_gate_config",
    "parse_command",
    "run_gate",
]
