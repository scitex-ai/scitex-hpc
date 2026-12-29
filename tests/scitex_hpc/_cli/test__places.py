import pytest
from click.testing import CliRunner

from scitex_hpc._cli import cli


@pytest.fixture
def config(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("pools:\n  own:\n    hosts: [one.invalid]\n")
    return str(path)


def test_choose_says_why_no_machine_fits(config, ssh_finds_nobody):
    # Arrange
    args = ["compute", "choose", "--pool", "own", "--config", config]
    # Act
    result = CliRunner().invoke(cli, args)
    # Assert
    assert result.exit_code == 1 and "did not answer" in result.output


def test_execute_refuses_an_unknown_pool(config, tmp_path):
    # Arrange
    args = ["compute", "execute", "--pool", "other", "--config", config, str(tmp_path)]
    # Act
    result = CliRunner().invoke(cli, [*args, "--", "true"])
    # Assert
    assert result.exit_code == 1 and "No pool named" in result.output
