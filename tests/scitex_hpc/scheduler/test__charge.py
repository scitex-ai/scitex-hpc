"""Expected points are worked out by hand from the site's published formula."""

import json
from dataclasses import asdict

import pytest

from scitex_hpc.scheduler import (
    BatchRequest,
    ComputeClient,
    HostProfile,
    ResourceBundle,
)
from scitex_hpc.scheduler._charge import tsubame_charge, tsubame_points

HOUR = 3600


def plan_of(resource_type, *, seconds=HOUR, priority=None):
    profile = HostProfile(
        "example",
        "grid-engine",
        account="test",
        dialect="tsubame",
        bundle=ResourceBundle(resource_type, 8, 8192),
        priority_range=(-5, -3),
        priority_default=-5,
    )
    request = BatchRequest(
        ("hostname",), "/work", walltime_seconds=seconds, priority=priority
    )
    return ComputeClient(profile).plan(request)


@pytest.mark.parametrize(
    "resource_type,booked,ran,priority,expected",
    [
        ("node_f", HOUR, HOUR, None, 0.8),  # 1 x 1 x (0.7 + 0.1)
        ("cpu_8", HOUR, HOUR, -5, 0.024),  # 0.03 x 0.8
        ("gpu_1", 4 * HOUR, 4 * HOUR, -4, 1.28),  # 0.2 x 2 x 3.2
        ("gpu_1", 4 * HOUR, 4 * HOUR, -3, 2.56),
        ("node_f", HOUR, 300, None, 0.1583),  # (210 + 360) / 3600 = 0.15833...
    ],
)
def test_points_follow_the_published_formula(
    resource_type, booked, ran, priority, expected
):
    # Arrange
    job = (resource_type, booked, ran)
    # Act
    points = tsubame_points(*job, priority=priority)
    # Assert
    assert points == expected


def test_a_job_that_ends_at_once_is_charged_300_seconds():
    # Arrange
    job = ("node_f", HOUR)
    # Act
    points = tsubame_points(*job, 1)
    # Assert
    assert points == tsubame_points(*job, 300)


def test_charge_gives_the_range_known_before_submission():
    # Arrange
    job = ("gpu_1", 4 * HOUR)
    # Act
    charge = tsubame_charge(*job, priority=-4)
    # Assert
    assert (charge.least, charge.most) == (0.1833, 1.28)


def test_an_unknown_priority_is_refused_not_guessed():
    # Arrange
    priority = 0
    # Act
    estimate = tsubame_charge
    # Assert
    with pytest.raises(ValueError, match="no factor for 0"):
        estimate("gpu_1", HOUR, priority=priority)


def test_the_plan_shows_the_cost_as_json():
    # Arrange
    plan = plan_of("cpu_8")
    # Act
    shown = json.loads(json.dumps(asdict(plan)))["charge"]
    # Assert
    assert (shown["least"], shown["most"]) == (0.0047, 0.024)


def test_a_raised_priority_shows_in_the_plan():
    # Arrange
    normal = plan_of("cpu_8").charge.most
    # Act
    raised = plan_of("cpu_8", priority=-3).charge.most
    # Assert
    assert raised == 4 * normal


def test_a_resource_type_without_a_price_is_told():
    # Arrange
    resource_type = "other"
    # Act
    plan = plan_of(resource_type)
    # Assert
    assert (plan.charge, "cost of this job is not known" in plan.warnings[-1]) == (
        None,
        True,
    )


def test_a_slurm_plan_has_no_charge():
    # Arrange
    client = ComputeClient(HostProfile("example", "slurm"))
    # Act
    plan = client.plan(BatchRequest(("hostname",), "/work"))
    # Assert
    assert plan.charge is None
