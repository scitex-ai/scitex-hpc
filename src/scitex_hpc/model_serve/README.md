# `model_serve` — measurements of served models

Only `experiments/` is left here: canary runs and the capacity report.

Serving itself is done by `scitex-genai serve` (package `scitex-genai`). It
replaces `serve-model.sh`, `serve-pair.sh`, their `models.d/*.conf` and
`scripts/qwen_tunnel.sh`. The last scitex-hpc release with those files is
**0.11.1** (commit `73d84af`); runs made with them can be looked up there.
