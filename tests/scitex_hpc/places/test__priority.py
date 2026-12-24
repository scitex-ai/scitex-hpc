"""The settings are given as Slurm prints them (``scontrol show config``, 23.11)."""

import pytest

from scitex_hpc.places import priority_problem

ALL_ZERO = """\
PriorityType            = priority/multifactor
PriorityWeightAge       = 0
PriorityWeightAssoc     = 0
PriorityWeightPartition = 0
PriorityWeightTRES      = (null)
"""


def unreadable():
    raise FileNotFoundError("scontrol")


def test_slurm_without_weights_is_told_in_one_line():
    # Arrange
    config = ALL_ZERO
    # Act
    problem = priority_problem(lambda: config)
    # Assert
    assert ("does not keep the levels apart" in problem, "\n" in problem) == (
        True,
        False,
    )


def test_a_weight_smaller_than_the_steps_is_not_enough():
    # Arrange
    config = ALL_ZERO.replace("Partition = 0", "Partition = 100")
    # Act
    problem = priority_problem(lambda: config)
    # Assert
    assert "add up to 100" in problem


def test_a_large_weight_is_enough():
    # Arrange
    config = ALL_ZERO.replace("Partition = 0", "Partition = 10000")
    # Act
    problem = priority_problem(lambda: config)
    # Assert
    assert problem is None


@pytest.mark.parametrize("read", [unreadable, lambda: ""])
def test_settings_that_cannot_be_read_are_told(read):
    # Arrange
    source = read
    # Act
    problem = priority_problem(source)
    # Assert
    assert "not known" in problem
