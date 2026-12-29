#!/usr/bin/env bash
# Outer apptainer-exec wrapper for scitex-hpc's self-hosted CI.
#
# Runs ON THE RUNNER (outside the SIF). Resolves the apptainer binary + SIF
# image, then `apptainer exec`s the SIF and hands off to an INNER script (run
# inside the container). Keeps every workflow job's YAML down to one line —
# `bash .github/ci/exec-in-sif.sh <inner-script> [args...]` — and concentrates
# all the SIF plumbing (binary resolution, ~-expansion, scratch, binds) in one
# version-controlled place.
#
# HOST-INDEPENDENT BY CONSTRUCTION. What one site has and another has not -- a
# ~/.env-3.11 directory, a shared project folder -- is used when it is there or
# named, and nothing of a site is written here. Measured 2026-08-05: a plain
# Linux runner carries apptainer at /usr/bin/apptainer and has neither.
#
# Optional env (repo Actions Variables — overrides, not requirements):
#   SCITEX_CI_APPTAINER   path to a specific apptainer binary
#                         (Spartan: ~/.env-3.11/bin/apptainer)
#   SCITEX_CI_SIF         path to the CI SIF image
#                         (default: ~/.scitex/dev/containers/ci-cpu.sif)
#   SCITEX_CI_SHARED_ROOT folder shared by the nodes of the site: apptainer's
#                         scratch goes below it and it is bound into the
#                         container. Unset: node-local temp, and a line says so.
# A workflow must hand the last one on, as Actions variables are no environment:
#   env:
#     SCITEX_CI_SHARED_ROOT: ${{ vars.SCITEX_CI_SHARED_ROOT }}
#
# Usage:
#   bash .github/ci/exec-in-sif.sh run-in-sif.sh 3.12
#
# Fail-loud (operator directive): a missing apptainer or SIF is a HARD error —
# never a silent fallback to a bare-runner install. What changed is WHERE we
# look, not whether we fail when it is absent.
set -euo pipefail

INNER="${1:?inner script name required (relative to .github/ci/)}"
shift || true

# ~-expand the Actions-Variable paths: a quoted "~/…" is NOT tilde-expanded by
# the shell, so substitute a leading ~ with $HOME ourselves.
expand_tilde() { printf '%s' "${1/#\~/$HOME}"; }

# The runner's job shell is --noprofile --norc (no Lmod), so a shim directory
# has to be put on PATH explicitly — but only if it actually exists here.
[ -d "$HOME/.env-3.11/bin" ] && export PATH="$HOME/.env-3.11/bin:$PATH"

# apptainer: the configured path wins WHEN USABLE, otherwise resolve from PATH.
# A configured-but-missing path is reported rather than silently ignored — it
# means the variable describes a different machine, which is worth knowing.
APPTAINER=""
if [ -n "${SCITEX_CI_APPTAINER:-}" ]; then
    CONFIGURED="$(expand_tilde "$SCITEX_CI_APPTAINER")"
    if [ -x "$CONFIGURED" ]; then
        APPTAINER="$CONFIGURED"
    else
        echo "::warning::SCITEX_CI_APPTAINER=$CONFIGURED is not executable on $(hostname -s); falling back to PATH"
    fi
fi
[ -n "$APPTAINER" ] || APPTAINER="$(command -v apptainer || true)"
[ -n "$APPTAINER" ] && [ -x "$APPTAINER" ] || {
    echo "::error::no apptainer found — set SCITEX_CI_APPTAINER to a valid path or install apptainer on this runner"
    exit 1
}

SIF="$(expand_tilde "${SCITEX_CI_SIF:-$HOME/.scitex/dev/containers/ci-cpu.sif}")"
[ -f "$SIF" ] || {
    echo "::error::CI SIF missing at $SIF — rebuild it: scitex-container apptainer build ci-cpu"
    exit 1
}

# apptainer scratch. The shared folder keeps HOME clean where HOME is
# inode-capped. It is bound too: $HOME/.scitex may be a symlink into it, and the
# bind is what makes that resolve inside the container. --pwd "$PWD" keeps the
# checkout as cwd.
BIND_ARGS=()
if [ -n "${SCITEX_CI_SHARED_ROOT:-}" ]; then
    SHARED_ROOT="$(expand_tilde "$SCITEX_CI_SHARED_ROOT")"
    [ -d "$SHARED_ROOT" ] || {
        echo "::error::SCITEX_CI_SHARED_ROOT=$SHARED_ROOT is no folder on $(hostname -s)"
        exit 1
    }
    export APPTAINER_TMPDIR="$SHARED_ROOT/ci/apptainer-tmp"
    BIND_ARGS=(--bind "$SHARED_ROOT")
else
    echo "SCITEX_CI_SHARED_ROOT not set: using node-local temp" >&2
    export APPTAINER_TMPDIR="${TMPDIR:-/tmp}/apptainer-tmp"
fi
mkdir -p "$APPTAINER_TMPDIR"

exec "$APPTAINER" exec --pwd "$PWD" "${BIND_ARGS[@]+"${BIND_ARGS[@]}"}" \
    "$SIF" bash ".github/ci/$INNER" "$@"
