"""The site policy registry: shipped, cited rules and tighten-only overrides."""

from __future__ import annotations

import pytest

from scitex_hpc.site_policy import PolicyError, list_sites, load_policy
from scitex_hpc.site_policy._registry import match_site

from .conftest import make_repo, raised, write_policy


def test_both_shipped_sites_are_listed():
    # Arrange
    expected = {"tsubame4", "spartan"}
    # Act
    sites = set(list_sites())
    # Assert
    assert expected <= sites


@pytest.mark.parametrize(
    "rule, value",
    [
        ("ssh_new_connections_per_hour", 30),
        ("poll_min_interval_s", 60),
        ("max_retries_per_operation", 3),
        ("submit_max_per_window", 99),
        ("submit_min_interval_s", 2),
        ("submit_max_queued", 2000),
        ("login_node_max_runtime_s", 600),
        ("login_node_max_memory_gib", 10),
        ("third_party_use", "forbidden"),
    ],
)
def test_tsubame4_encodes_the_handbook_numbers(rule, value):
    # Arrange
    policy = load_policy("tsubame4")
    # Act
    actual = policy.value(rule)
    # Assert
    assert actual == value


def test_tsubame4_submit_window_is_five_minutes():
    # Arrange
    policy = load_policy("tsubame4")
    # Act
    window = policy.rule("submit_max_per_window")["window_s"]
    # Assert
    assert window == 300


@pytest.mark.parametrize("site", ["tsubame4", "spartan"])
def test_every_stated_rule_cites_a_declared_source(site):
    # Arrange
    policy = load_policy(site)
    stated = [n for n, r in policy.rules.items() if r.get("value") is not None]
    # Act
    uncited = [
        n
        for n in stated
        if policy.rule(n).get("source") not in policy.sources
        or not policy.sources[policy.rule(n)["source"]].get("url")
        or not policy.rule(n).get("section")
    ]
    # Assert
    assert stated and uncited == []


def test_spartan_marks_undocumented_limits_unknown_instead_of_guessing():
    # Arrange
    policy = load_policy("spartan")
    # Act
    unknown = set(policy.unknown_rules())
    # Assert
    assert {
        "ssh_new_connections_per_hour",
        "poll_min_interval_s",
        "max_retries_per_operation",
        "submit_max_per_window",
    } <= unknown


def test_unknown_rule_value_is_none_so_it_is_not_enforced():
    # Arrange
    policy = load_policy("spartan")
    # Act
    value = policy.value("ssh_new_connections_per_hour")
    # Assert
    assert value is None


def test_user_override_can_tighten_a_limit(isolated_state):
    # Arrange
    write_policy(
        isolated_state / "hpc" / "policies",
        "tsubame4",
        "rules:\n  ssh_new_connections_per_hour: {value: 25}\n",
    )
    # Act
    policy = load_policy("tsubame4")
    # Assert
    assert policy.value("ssh_new_connections_per_hour") == 25


def test_user_override_cannot_relax_a_limit_without_allow_relax(isolated_state):
    # Arrange
    write_policy(
        isolated_state / "hpc" / "policies",
        "tsubame4",
        "rules:\n  ssh_new_connections_per_hour: {value: 300}\n",
    )
    # Act
    caught = raised(PolicyError, lambda: load_policy("tsubame4"))
    # Assert
    assert "raises 30 to 300" in str(caught)


def test_user_override_may_relax_with_allow_relax(isolated_state):
    # Arrange
    write_policy(
        isolated_state / "hpc" / "policies",
        "tsubame4",
        "allow_relax: true\nrules:\n  poll_min_interval_s: {value: 30}\n",
    )
    # Act
    policy = load_policy("tsubame4")
    # Assert
    assert policy.value("poll_min_interval_s") == 30


def test_project_override_can_never_relax(tmp_path):
    # Arrange
    repo = make_repo(tmp_path / "repo")
    write_policy(
        repo / ".scitex" / "hpc" / "policies",
        "tsubame4",
        "allow_relax: true\nrules:\n  max_retries_per_operation: {value: 10}\n",
    )
    # Act
    caught = raised(PolicyError, lambda: load_policy("tsubame4", cwd=repo))
    # Assert
    assert "max_retries_per_operation" in str(caught)


def test_override_cannot_remove_an_approval_trigger(isolated_state):
    # Arrange
    write_policy(
        isolated_state / "hpc" / "policies",
        "tsubame4",
        "rules:\n  approval_required: {value: {priority: []}}\n",
    )
    # Act
    caught = raised(PolicyError, lambda: load_policy("tsubame4"))
    # Assert
    assert "approval trigger" in str(caught)


def test_project_override_tightens_on_top_of_user(tmp_path, isolated_state):
    # Arrange
    write_policy(
        isolated_state / "hpc" / "policies",
        "tsubame4",
        "rules:\n  ssh_new_connections_per_hour: 25\n",
    )
    repo = make_repo(tmp_path / "repo")
    write_policy(
        repo / ".scitex" / "hpc" / "policies",
        "tsubame4",
        "rules:\n  ssh_new_connections_per_hour: 10\n",
    )
    # Act
    policy = load_policy("tsubame4", cwd=repo)
    # Assert
    assert (
        policy.value("ssh_new_connections_per_hour") == 10 and len(policy.layers) == 3
    )


def test_an_override_file_can_define_a_new_site(isolated_state):
    # Arrange
    write_policy(
        isolated_state / "hpc" / "policies",
        "mycluster",
        "site: mycluster\nmatch: {aliases: [mc]}\nrules:\n  poll_min_interval_s: {value: 120}\n",
    )
    # Act
    policy = load_policy("mycluster")
    # Assert
    assert "mycluster" in list_sites() and policy.matches("mc")


@pytest.mark.parametrize(
    "destination, resolved, expected",
    [
        ("tsubame", None, "tsubame4"),
        ("login1.t4.gsic.titech.ac.jp", None, "tsubame4"),
        ("my-alias", "login.t4.gsic.titech.ac.jp", "tsubame4"),
        ("spartan", None, "spartan"),
        ("spartan.hpc.unimelb.edu.au", None, "spartan"),
        ("example.org", None, None),
    ],
)
def test_destinations_match_their_site(destination, resolved, expected):
    # Arrange
    policies = [load_policy(s) for s in ("tsubame4", "spartan")]
    # Act
    site = match_site(destination, policies, resolved)
    # Assert
    assert (site.site if site else None) == expected


def test_unknown_site_raises_with_the_known_sites():
    # Arrange
    name = "no-such-site"
    # Act
    caught = raised(PolicyError, lambda: load_policy(name))
    # Assert
    assert "tsubame4" in str(caught)
