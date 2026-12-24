"""Which machine is chosen, and what is said about the others."""

import pytest

from scitex_hpc.places import Need, Observation, Pool, choose

POOL = Pool("own", ("small", "idle", "full"))
SEEN = (
    Observation("small", cpus=12, load=3, memory_mib=16000),
    Observation("idle", cpus=32, load=4, memory_mib=64000, gpus=2, gpus_free=1),
    Observation("full", cpus=32, load=81, memory_mib=64000, gpus=1, gpus_free=0),
)


def test_the_machine_with_most_free_cpus_is_chosen():
    # Arrange
    need = Need(cpus=8)
    # Act
    choice = choose(POOL, need, SEEN)
    # Assert
    assert (choice.host, choice.busy) == ("idle", False)


def test_the_least_loaded_machine_is_taken_when_all_are_busy():
    # Arrange
    need = Need(cpus=30)
    # Act
    choice = choose(POOL, need, SEEN)
    # Assert
    assert (choice.host, choice.busy) == ("idle", True)


@pytest.mark.parametrize(
    "need, host, word",
    [
        (Need(gpus=1), "full", "GPUs free"),
        (Need(memory_mib=32000), "small", "MiB of memory"),
        (Need(cpus=16), "small", "12 CPUs"),
    ],
)
def test_an_unsuitable_machine_is_left_out_with_its_reason(need, host, word):
    # Arrange
    expected = "idle"
    # Act
    choice = choose(POOL, need, SEEN)
    # Assert
    assert choice.host == expected and word in dict(choice.reasons)[host]


def test_clinical_data_goes_nowhere_unless_the_pool_allows_it():
    # Arrange
    need = Need(data="clinical")
    # Act
    choice = choose(POOL, need, SEEN)
    # Assert
    assert choice.host is None and "may not go" in choice.reasons[0][1]


def test_a_silent_machine_is_reported_and_not_chosen():
    # Arrange
    seen = (Observation("small", problem="did not answer (ssh 255)"),)
    # Act
    choice = choose(POOL, Need(), seen)
    # Assert
    assert (choice.host, choice.reasons) == (
        None,
        (("small", "did not answer (ssh 255)"),),
    )


def test_a_machine_with_a_busy_disk_is_left_out_although_its_cpus_are_free():
    # Arrange
    seen = (
        Observation("small", cpus=12, load=3, memory_mib=16000, disk_stall=1.2),
        Observation("idle", cpus=32, load=4, memory_mib=64000, disk_stall=47),
    )
    # Act
    choice = choose(POOL, Need(cpus=8), seen)
    # Assert
    assert (choice.host, choice.busy, dict(choice.reasons)["idle"]) == (
        "small",
        False,
        "disk busy (work stood still 47 % of the last minute), left out",
    )


def test_a_loaded_machine_is_preferred_to_one_with_a_busy_disk():
    # Arrange
    seen = (
        Observation("small", cpus=12, load=20, memory_mib=16000, disk_stall=1.2),
        Observation("idle", cpus=32, load=4, memory_mib=64000, disk_stall=47),
    )
    # Act
    choice = choose(POOL, Need(cpus=8), seen)
    # Assert
    assert (choice.host, choice.busy) == ("small", True)


def test_some_memory_must_stay_free_beside_the_command():
    # Arrange
    seen = (Observation("small", cpus=12, load=3, memory_mib=16000),)
    # Act
    choice = choose(POOL, Need(memory_mib=14000), seen)
    # Assert
    assert choice.host is None and "to spare" in choice.reasons[0][1]
