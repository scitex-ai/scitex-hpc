"""Each enforced limit, evaluated against synthetic ledger histories."""

from __future__ import annotations

from scitex_hpc.site_policy import Intent, load_policy
from scitex_hpc.site_policy._evaluate import evaluate

NOW = 1_800_000_000.0


def _events(kind, ages, **extra):
    return [
        dict({"t": NOW - a, "kind": kind, "decision": "allowed"}, **extra) for a in ages
    ]


def test_thirtieth_new_connection_in_an_hour_is_allowed():
    # Arrange
    policy = load_policy("tsubame4")
    history = _events("ssh", range(60, 60 + 29 * 60, 60))  # 29 within the hour
    # Act
    decision = evaluate(policy, Intent("tsubame4", new_connections=1), history, now=NOW)
    # Assert
    assert decision.allowed


def test_thirty_first_new_connection_is_refused_with_when_it_frees_up():
    # Arrange
    policy = load_policy("tsubame4")
    history = _events("ssh", [3500] + [100] * 29)
    # Act
    decision = evaluate(policy, Intent("tsubame4", new_connections=1), history, now=NOW)
    # Assert
    assert not decision.allowed and round(decision.retry_after_s) == 100


def test_connections_older_than_an_hour_do_not_count():
    # Arrange
    policy = load_policy("tsubame4")
    history = _events("ssh", [3601] * 40)
    # Act
    decision = evaluate(policy, Intent("tsubame4", new_connections=1), history, now=NOW)
    # Assert
    assert decision.allowed


def test_refused_attempts_do_not_consume_the_budget():
    # Arrange
    policy = load_policy("tsubame4")
    history = [{"t": NOW - 5, "kind": "ssh", "decision": "refused"}] * 50
    # Act
    decision = evaluate(policy, Intent("tsubame4", new_connections=1), history, now=NOW)
    # Assert
    assert decision.allowed


def test_reused_master_connections_are_not_limited():
    # Arrange
    policy = load_policy("tsubame4")
    history = _events("ssh", [10] * 30)
    # Act
    decision = evaluate(
        policy, Intent("tsubame4", reused_connections=5), history, now=NOW
    )
    # Assert
    assert decision.allowed


def test_second_status_poll_within_a_minute_is_refused():
    # Arrange
    policy = load_policy("tsubame4")
    history = _events("poll", [20], key="job-status")
    # Act
    decision = evaluate(
        policy, Intent("tsubame4", polls=["job-status"]), history, now=NOW
    )
    # Assert
    assert not decision.allowed and round(decision.retry_after_s) == 40


def test_poll_after_a_minute_is_allowed():
    # Arrange
    policy = load_policy("tsubame4")
    history = _events("poll", [61], key="job-status")
    # Act
    decision = evaluate(
        policy, Intent("tsubame4", polls=["job-status"]), history, now=NOW
    )
    # Assert
    assert decision.allowed


def test_hundredth_submission_in_five_minutes_is_refused():
    # Arrange
    policy = load_policy("tsubame4")
    history = [
        {"t": NOW - 3 - i * 2.5, "kind": "submit", "decision": "allowed", "fp": f"f{i}"}
        for i in range(99)
    ]
    # Act
    decision = evaluate(policy, Intent("tsubame4", submits=["new"]), history, now=NOW)
    # Assert
    assert not decision.allowed and "submit_max_per_window" in decision.reasons[0]


def test_submission_within_two_seconds_is_a_short_waitable_refusal():
    # Arrange
    policy = load_policy("tsubame4")
    history = _events("submit", [0.5], fp="a")
    # Act
    decision = evaluate(policy, Intent("tsubame4", submits=["b"]), history, now=NOW)
    # Assert
    assert not decision.allowed and decision.waitable and decision.retry_after_s <= 2


def test_queue_limit_is_enforced_when_the_count_is_known():
    # Arrange
    policy = load_policy("tsubame4")
    intent = Intent("tsubame4", submits=["a"], queued=2000)
    # Act
    decision = evaluate(policy, intent, [], now=NOW)
    # Assert
    assert not decision.allowed and "submit_max_queued" in decision.reasons[0]


def test_fourth_retry_of_an_identical_submission_is_refused():
    # Arrange
    policy = load_policy("tsubame4")
    history = _events("submit", [900, 600, 300, 100], fp="same")  # 1 try + 3 retries
    # Act
    decision = evaluate(policy, Intent("tsubame4", submits=["same"]), history, now=NOW)
    # Assert
    assert not decision.allowed and "max_retries_per_operation" in " ".join(
        decision.reasons
    )


def test_third_retry_is_still_allowed():
    # Arrange
    policy = load_policy("tsubame4")
    history = _events("submit", [900, 600, 300], fp="same")
    # Act
    decision = evaluate(policy, Intent("tsubame4", submits=["same"]), history, now=NOW)
    # Assert
    assert decision.allowed


def test_explicit_retry_counter_stops_at_three():
    # Arrange
    policy = load_policy("tsubame4")
    history = _events("retry", [30, 20, 10], key="fetch")
    # Act
    decision = evaluate(policy, Intent("tsubame4", retries=["fetch"]), history, now=NOW)
    # Assert
    assert not decision.allowed


def test_agent_launch_on_a_login_node_is_refused_with_the_handbook_section():
    # Arrange
    policy = load_policy("tsubame4")
    intent = Intent("tsubame4", forbidden=["ai_agent"])
    # Act
    decision = evaluate(policy, intent, [], now=NOW)
    # Assert
    assert not decision.allowed and "8.10" in decision.reasons[0]


def test_priority_option_without_approval_is_refused():
    # Arrange
    policy = load_policy("tsubame4")
    intent = Intent("tsubame4", submits=["a"], approvals_needed=["-p -4"])
    # Act
    decision = evaluate(policy, intent, [], now=NOW, approvals=[])
    # Assert
    assert (
        not decision.allowed
        and "scitex-hpc approve tsubame4 priority" in decision.reasons[0]
    )


def test_priority_option_with_an_approval_is_allowed_and_cites_it():
    # Arrange
    policy = load_policy("tsubame4")
    intent = Intent("tsubame4", submits=["a"], approvals_needed=["-p -4"])
    approval = [{"id": "abc", "by": "user", "ref": "mail", "expires": NOW + 10}]
    # Act
    decision = evaluate(policy, intent, [], now=NOW, approvals=approval)
    # Assert
    assert decision.allowed and decision.approval_id == "abc"


def test_unknown_spartan_limits_are_not_enforced():
    # Arrange
    policy = load_policy("spartan")
    history = _events("ssh", [1] * 500) + _events("poll", [1] * 50, key="job-status")
    intent = Intent("spartan", new_connections=1, polls=["job-status"], submits=["x"])
    # Act
    decision = evaluate(policy, intent, history, now=NOW)
    # Assert
    assert decision.allowed
