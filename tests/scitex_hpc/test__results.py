"""poll_job must not take the first sacct row for the whole job."""

import pytest

from scitex_hpc._results import _parse_poll

_UNKNOWN = {"state": "UNKNOWN", "exit_code": None, "elapsed": ""}


@pytest.mark.parametrize(
    "stdout",
    [
        "COMPLETED|0:0|00:10:00\nFAILED|1:0|00:02:00\n",
        "FAILED|1:0|00:02:00\nCOMPLETED|0:0|00:10:00\n",
        "COMPLETED|0:0|00:10:00\nRUNNING|0:0|00:02:00\n",
        "COMPLETED|0:0|00:10:00\nCOMPLETED|0:9|00:10:00\n",
        "COMPLETED|0:0|00:10:00\nFAILED\n",
    ],
)
def test_rows_that_disagree_are_unknown(stdout):
    # Arrange
    text = stdout
    # Act
    status = _parse_poll(text)
    # Assert
    assert status == _UNKNOWN


@pytest.mark.parametrize(
    "stdout,expected",
    [
        ("", {}),
        ("\n", {}),
        (
            "FAILED|1:0|00:02:00\n",
            {"state": "FAILED", "exit_code": "1:0", "elapsed": "00:02:00"},
        ),
        (
            "PENDING||00:00:00\n",
            {"state": "PENDING", "exit_code": None, "elapsed": "00:00:00"},
        ),
        (
            "COMPLETED|0:0|00:10:00\nCOMPLETED|0:0|00:11:00\n",
            {"state": "COMPLETED", "exit_code": "0:0", "elapsed": "00:10:00"},
        ),
    ],
)
def test_one_row_or_rows_that_agree_give_the_status(stdout, expected):
    # Arrange
    text = stdout
    # Act
    status = _parse_poll(text)
    # Assert
    assert status == expected
