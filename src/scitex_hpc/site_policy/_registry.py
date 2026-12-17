"""Site policy registry: built-in YAML per site, plus user and project overrides.

Layers, lowest to highest precedence::

    scitex_hpc/site_policy/policies/<site>.yaml        (shipped, cited)
    ~/.scitex/hpc/policies/<site>.yaml                 (user)
    <git-root>/.scitex/hpc/policies/<site>.yaml        (project)

An override can make a limit STRICTER freely. Relaxing a shipped limit (a
larger maximum, a shorter minimum interval, removing a list entry, unsetting a
value) is refused unless the USER-scope file says ``allow_relax: true``; a
project file can never relax, because a repository is exactly where an agent
could write one. Override files may also define a new site.
"""

from __future__ import annotations

import copy
import fnmatch
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import yaml

__all__ = [
    "MAX_RULES",
    "MIN_RULES",
    "PolicyError",
    "SitePolicy",
    "builtin_dir",
    "list_sites",
    "load_policy",
    "load_all",
    "override_dirs",
]

#: Rules whose value is an upper bound (smaller is stricter).
MAX_RULES = frozenset(
    {
        "ssh_new_connections_per_hour",
        "max_retries_per_operation",
        "submit_max_per_window",
        "submit_max_queued",
        "login_node_max_runtime_s",
        "login_node_max_memory_gib",
        "login_node_max_processes",
        "login_node_max_processes_plus_threads",
    }
)
#: Rules whose value is a lower bound (larger is stricter).
MIN_RULES = frozenset({"poll_min_interval_s", "submit_min_interval_s"})
#: Rules whose value is a list; entries can be added, not removed.
LIST_RULES = frozenset({"login_node_forbidden"})


class PolicyError(ValueError):
    """A policy file is malformed or an override tries to relax a limit."""


def builtin_dir() -> Path:
    return Path(__file__).resolve().parent / "policies"


def _scitex_dir() -> Path:
    return Path(os.environ.get("SCITEX_DIR", str(Path.home() / ".scitex")))


def _project_root(start: Path | None = None) -> Path | None:
    start = (start or Path.cwd()).resolve()
    for candidate in [start, *start.parents]:
        if (candidate / ".git").exists():
            return candidate
    return None


def override_dirs(cwd: Path | None = None) -> list[tuple[str, Path]]:
    """(scope, directory) pairs in increasing precedence."""
    dirs = [("user", _scitex_dir() / "hpc" / "policies")]
    root = _project_root(cwd)
    if root is not None:
        dirs.append(("project", root / ".scitex" / "hpc" / "policies"))
    return dirs


@dataclass
class SitePolicy:
    """One site's merged policy. ``rules`` maps a rule name to its mapping."""

    site: str
    title: str = ""
    scheduler: str | None = None
    sources: dict = field(default_factory=dict)
    hostnames: tuple = ()
    aliases: tuple = ()
    rules: dict = field(default_factory=dict)
    notes: tuple = ()
    layers: tuple = ()  # files that contributed, lowest precedence first

    # -- rule access -------------------------------------------------------
    def rule(self, name: str) -> dict:
        value = self.rules.get(name)
        return value if isinstance(value, dict) else {}

    def value(self, name: str, default: Any = None) -> Any:
        """The enforced value of a rule, or ``default`` when it is unknown."""
        value = self.rule(name).get("value")
        return default if value is None else value

    def citation(self, name: str) -> str:
        rule = self.rule(name)
        source = self.sources.get(rule.get("source"), {})
        url = source.get("url") or ""
        section = rule.get("section") or ""
        return " ".join(
            part for part in (url, f"[{section}]" if section else "") if part
        )

    def unknown_rules(self) -> list[str]:
        return sorted(
            n
            for n, r in self.rules.items()
            if isinstance(r, dict) and r.get("value") is None
        )

    def approval_triggers(self, scope: str = "priority") -> list[dict]:
        value = self.value("approval_required", {}) or {}
        triggers = value.get(scope) or []
        return [t for t in triggers if isinstance(t, dict)]

    # -- host matching -----------------------------------------------------
    def matches(self, destination: str, resolved: str | None = None) -> bool:
        dest = destination.lower()
        names = {dest}
        if resolved:
            names.add(resolved.lower())
        if any(fnmatch.fnmatchcase(dest, p.lower()) for p in self.aliases):
            return True
        return any(
            fnmatch.fnmatchcase(name, p.lower())
            for name in names
            for p in self.hostnames
        )

    def as_dict(self) -> dict:
        return {
            "site": self.site,
            "title": self.title,
            "scheduler": self.scheduler,
            "match": {"hostnames": list(self.hostnames), "aliases": list(self.aliases)},
            "sources": self.sources,
            "rules": self.rules,
            "unknown": self.unknown_rules(),
            "notes": list(self.notes),
            "layers": list(self.layers),
        }


def _read(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise PolicyError(f"{path}: not valid YAML: {exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise PolicyError(f"{path}: a policy file must be a mapping")
    return data


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    raise PolicyError(f"expected a number, got {value!r}")


def _check_relax(name: str, old: dict, new: dict, where: str) -> str | None:
    """Return a description when ``new`` relaxes ``old`` for rule ``name``."""
    if old.get("value") is None:
        return None
    if "value" in new and new["value"] is None:
        return f"{where}: rule {name!r} unsets a shipped value"
    if "value" not in new and "window_s" not in new:
        return None
    if name in MAX_RULES and "value" in new:
        if _number(new["value"]) > _number(old["value"]):
            return f"{where}: rule {name!r} raises {old['value']} to {new['value']}"
    if name in MIN_RULES and "value" in new:
        if _number(new["value"]) < _number(old["value"]):
            return f"{where}: rule {name!r} lowers {old['value']} to {new['value']}"
    if name == "submit_max_per_window" and "window_s" in new:
        if _number(new["window_s"]) < _number(old.get("window_s", 0)):
            return f"{where}: rule {name!r} shortens its window"
    if name in LIST_RULES and "value" in new:
        missing = set(old["value"]) - set(new["value"] or [])
        if missing:
            return f"{where}: rule {name!r} removes {sorted(missing)}"
    if name == "third_party_use" and new.get("value") != old.get("value"):
        return f"{where}: rule {name!r} changes {old['value']!r}"
    if name == "scheduler_ops_serial" and old.get("value") and not new.get("value"):
        return f"{where}: rule {name!r} disables serial scheduler operations"
    if name == "approval_required" and "value" in new:
        old_t = (old.get("value") or {}).get("priority") or []
        new_t = (new.get("value") or {}).get("priority") or []
        if any(t not in new_t for t in old_t):
            return f"{where}: rule {name!r} removes an approval trigger"
    return None


def _merge(base: dict, layer: dict, *, where: str, may_relax: bool) -> dict:
    merged = copy.deepcopy(base)
    for key in ("site", "title", "scheduler", "schema"):
        if key in layer:
            merged[key] = layer[key]
    for key in ("sources",):
        merged.setdefault(key, {}).update(layer.get(key) or {})
    if "match" in layer:
        m = merged.setdefault("match", {})
        for k in ("hostnames", "aliases"):
            extra = (layer["match"] or {}).get(k) or []
            m[k] = list(dict.fromkeys(list(m.get(k) or []) + list(extra)))
    if "notes" in layer:
        merged["notes"] = list(merged.get("notes") or []) + list(layer["notes"] or [])
    rules = merged.setdefault("rules", {})
    for name, new in (layer.get("rules") or {}).items():
        if not isinstance(new, dict):
            new = {"value": new}  # shorthand: `rule_name: 25`
        old = rules.get(name) or {}
        problem = _check_relax(name, old, new, where)
        if problem and not may_relax:
            raise PolicyError(
                problem
                + ". Overrides may only tighten a shipped limit; to relax one, set "
                "`allow_relax: true` in the user-scope file (~/.scitex/hpc/policies/)."
            )
        combined = dict(old)
        combined.update(new)
        combined.setdefault("source", old.get("source"))
        combined["overridden_by"] = where
        if new.get("value") is not None:
            combined.pop("status", None)
        rules[name] = combined
    return merged


def _layers_for(site: str, cwd: Path | None) -> list[tuple[str, Path]]:
    layers = []
    builtin = builtin_dir() / f"{site}.yaml"
    if builtin.is_file():
        layers.append(("builtin", builtin))
    for scope, directory in override_dirs(cwd):
        candidate = directory / f"{site}.yaml"
        if candidate.is_file():
            layers.append((scope, candidate))
    return layers


def list_sites(cwd: Path | None = None) -> list[str]:
    sites = {p.stem for p in builtin_dir().glob("*.yaml")}
    for _, directory in override_dirs(cwd):
        if directory.is_dir():
            sites.update(p.stem for p in directory.glob("*.yaml"))
    return sorted(sites)


def load_policy(site: str, *, cwd: Path | None = None) -> SitePolicy:
    """Merge every layer for ``site``; raise PolicyError if it does not exist."""
    layers = _layers_for(site, cwd)
    if not layers:
        raise PolicyError(
            f"no policy for site {site!r}; known sites: {', '.join(list_sites(cwd))}"
        )
    data: dict = {}
    for scope, path in layers:
        layer = _read(path)
        if scope == "builtin":
            data = layer
            continue
        may_relax = scope == "user" and bool(layer.get("allow_relax"))
        data = _merge(
            data, layer, where=f"{scope} override {path}", may_relax=may_relax
        )
    name = data.get("site", site)
    if name != site:
        raise PolicyError(
            f"{layers[-1][1]}: declares site {name!r} but is named {site}.yaml"
        )
    match = data.get("match") or {}
    return SitePolicy(
        site=site,
        title=data.get("title", ""),
        scheduler=data.get("scheduler"),
        sources=data.get("sources") or {},
        hostnames=tuple(match.get("hostnames") or ()),
        aliases=tuple(match.get("aliases") or ()),
        rules=data.get("rules") or {},
        notes=tuple(data.get("notes") or ()),
        layers=tuple(f"{scope}:{path}" for scope, path in layers),
    )


def load_all(cwd: Path | None = None) -> list[SitePolicy]:
    return [load_policy(site, cwd=cwd) for site in list_sites(cwd)]


def match_site(
    destination: str, policies: Iterable[SitePolicy], resolved: str | None = None
) -> SitePolicy | None:
    for policy in policies:
        if policy.matches(destination, resolved):
            return policy
    return None
