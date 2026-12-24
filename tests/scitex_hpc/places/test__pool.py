"""Pools in the HPC configuration file."""

import pytest

from scitex_hpc.places import Pool, load_pool


def test_a_pool_is_read_from_the_configuration(tmp_path):
    # Arrange
    path = tmp_path / "config.yaml"
    path.write_text("pools:\n  own:\n    hosts: [one, two]\n")
    # Act
    pool = load_pool("own", path=path)
    # Assert
    assert pool == Pool("own", ("one", "two"), ("public", "internal"))


@pytest.mark.parametrize(
    "text",
    [
        "{}",
        "pools: {own: {hosts: one}}",
        "pools: {own: {hosts: []}}",
        "pools: {own: {hosts: [one], data: [all]}}",
        "pools: {own: {hosts: ['-oProxyCommand=x']}}",
    ],
)
def test_a_wrong_pool_is_refused(tmp_path, text):
    # Arrange
    path = tmp_path / "config.yaml"
    path.write_text(text)
    # Act
    # Assert
    with pytest.raises(ValueError):
        load_pool("own", path=path)
