"""Scheduler-output controls are synthetic examples, not live site evidence."""

from types import SimpleNamespace

import pytest

from scitex_hpc.scheduler import ComputeClient, HostProfile, JobHandle, JobState
from scitex_hpc.scheduler._states import (
    grid_engine_accounting,
    grid_engine_queue,
    grid_engine_queue_text,
    slurm_accounting,
    slurm_queue,
)


class _OwnedRunner:
    def __init__(self, text):
        self.results = ["", text]
        self.calls = []

    def __call__(self, host, command):
        self.calls.append((host, command))
        if not self.results:
            raise AssertionError("Unexpected extra transport call")
        return SimpleNamespace(stdout=self.results.pop(0), returncode=0)


def _status(text, through_client):
    runner = _OwnedRunner(text)
    if through_client:
        client = ComputeClient(HostProfile("owned-cluster", "slurm"), runner=runner)
        status = client.status(JobHandle("owned-cluster", "slurm", "123"))
    else:
        status = slurm_accounting(text, "123")
    return status, len(runner.calls)


_SUCCESS = "123|COMPLETED|0:0"
_FAILED = "123|FAILED|1:0"
_RESIZING = "123|RESIZING|0:0"
_UNCERTAIN = [
    (_SUCCESS + "\n" + _FAILED, "multiple"),
    (_FAILED + "\n" + _SUCCESS, "multiple"),
    (_SUCCESS + "\n" + _RESIZING, "multiple"),
    (_RESIZING + "\n" + _SUCCESS, "multiple"),
    (_SUCCESS + "\n" + _SUCCESS, "multiple"),
    (_FAILED + "\n" + _FAILED, "multiple"),
    (_SUCCESS + "\n123|FAILED", "multiple"),
    ("123|FAILED\n" + _SUCCESS, "multiple"),
    ("123||0:0", "state"),
    ("123|   |0:0", "state"),
    ("123|\t|0:0", "state"),
    ("123", "incomplete"),
    ("123|COMPLETED", "incomplete"),
]


@pytest.mark.parametrize("through_client", [False, True])
@pytest.mark.parametrize("text,diagnostic", _UNCERTAIN)
def test_uncertain_slurm_accounting_preserves_unknown(text, diagnostic, through_client):
    # Arrange
    expected_calls = 2 if through_client else 0
    # Act
    status, calls = _status(text, through_client)
    # Assert
    assert (status.state, status.exit_code, diagnostic in status.reason.lower(), calls) == (
        "unknown", None, True, expected_calls,
    )


@pytest.mark.parametrize("through_client", [False, True])
@pytest.mark.parametrize("text,state,exit_code", [
    (_SUCCESS, "succeeded", 0),
    (_FAILED, "failed", 1),
    ("123|COMPLETED|0:9", "failed", 0),
    ("123|CANCELLED by 456|0:15", "cancelled", 0),
    (_SUCCESS + "\n123.batch|FAILED|1:0", "succeeded", 0),
    ("424|FAILED|1:0\n" + _SUCCESS, "succeeded", 0),
    (_RESIZING, "unknown", 0),
])
def test_single_allocation_and_exit_signal_controls(text, state, exit_code, through_client):
    # Arrange
    expected_calls = 2 if through_client else 0
    # Act
    status, calls = _status(text, through_client)
    # Assert
    assert (status.state, status.exit_code, calls) == (state, exit_code, expected_calls)


@pytest.mark.parametrize(
    "state,expected",
    [
        ("PENDING", "queued"),
        ("RUNNING", "running"),
        ("SUSPENDED", "unknown"),
        ("COMPLETED", "unknown"),
    ],
)
def test_slurm_queue_never_invents_completion(state, expected):
    # Arrange
    text = f"123|{state}|reason"
    # Act
    actual = slurm_queue(text, "123")
    # Assert
    assert actual.state == expected


@pytest.mark.parametrize(
    "state,exit_code,expected",
    [
        ("COMPLETED", "0:0", "succeeded"),
        ("COMPLETED", "1:0", "failed"),
        ("COMPLETED", "0:9", "failed"),
        ("COMPLETED", "", "unknown"),
        ("CANCELLED by 1234", "0:15", "cancelled"),
        ("OUT_OF_MEMORY", "137:0", "failed"),
        ("FUTURE_STATE", "0:0", "unknown"),
    ],
)
def test_slurm_terminal_mapping_keeps_exit_signal_evidence(state, exit_code, expected):
    # Arrange
    text = f"123|{state}|{exit_code}"
    # Act
    actual = slurm_accounting(text, "123")
    # Assert
    assert actual.state == expected


@pytest.mark.parametrize(
    "native,expected",
    [
        ("qw", "queued"),
        ("hqw", "queued"),
        ("r", "running"),
        ("Eqw", "unknown"),
        ("dr", "unknown"),
    ],
)
def test_grid_engine_queue_preserves_unclassified_native_state(native, expected):
    # Arrange
    xml = f"<job_info><queue_info><job_list><JB_job_number>123</JB_job_number><state>{native}</state></job_list></queue_info></job_info>"
    # Act
    state = grid_engine_queue(xml, "123")
    # Assert
    assert (state.state, state.native_state) == (expected, native)


@pytest.mark.parametrize(
    "failed,exit_status,expected",
    [
        ("0", "0", "succeeded"),
        ("37 : execd problem", "0", "failed"),
        ("0", "1", "failed"),
        ("0", "undefined", "unknown"),
    ],
)
def test_grid_engine_accounting_needs_both_failed_and_exit_status(
    failed, exit_status, expected
):
    # Arrange
    text = (
        f"jobnumber 123\nfailed {failed}\nexit_status {exit_status}\ntaskid undefined"
    )
    # Act
    actual = grid_engine_accounting(text, "123")
    # Assert
    assert actual.state == expected


@pytest.mark.parametrize(
    "deleted_by,expected",
    [("user1@login2", "cancelled"), ("NONE", "failed")],
)
def test_grid_engine_accounting_deleted_job_is_cancelled_not_failed(
    deleted_by, expected
):
    # Arrange: what qacct shows for a job removed with qdel while running
    text = (
        "jobnumber 123\ntaskid undefined\nfailed 100 : assumedly after job\n"
        f"deleted_by {deleted_by}\nexit_status 137"
    )
    # Act
    actual = grid_engine_accounting(text, "123")
    # Assert
    assert (actual.state, actual.exit_code) == (expected, 137)


@pytest.mark.parametrize(
    "text",
    ["jobnumber 123\nfailed 0\nexit_status 0\ntaskid 1", "jobnumber 123\nfailed 0"],
)
def test_accounting_array_and_missing_exit_are_not_collapsed_to_success(text):
    # Arrange
    target = "123"
    # Act
    actual = grid_engine_accounting(text, target)
    # Assert
    assert actual.state == "unknown"


def test_xml_parse_failure_is_explicit():
    # Arrange
    invalid = "connection refused"
    # Act
    parse = grid_engine_queue
    # Assert
    with pytest.raises(ValueError, match="Invalid"):
        parse(invalid, "123")


@pytest.mark.parametrize(
    "parse,text",
    [
        (slurm_queue, "124|RUNNING|node"),
        (slurm_accounting, "123.batch|COMPLETED|0:0"),
        (grid_engine_accounting, "jobnumber 124\nfailed 0\nexit_status 0"),
    ],
)
def test_another_job_or_step_does_not_establish_parent_success(parse, text):
    # Arrange
    target = "123"
    # Act
    result = parse(text, target)
    # Assert
    assert result is None or result.state == JobState.UNKNOWN


def _accounting_record(job="123", *, pe_task="NONE", failed=0, exit_status=0):
    return (
        f"jobnumber {job}\nfailed {failed}\nexit_status {exit_status}\n"
        f"taskid undefined\npe_taskid {pe_task}\n"
    )


_MASTER = _accounting_record()
_SLAVE = _accounting_record(pe_task="1.compute-node")
_FAILED_MASTER = _accounting_record(exit_status=1)
_SEPARATOR = "========================================\n"


@pytest.mark.parametrize("text,expected,exit_code", [
    (_SLAVE, "unknown", None),
    (_accounting_record(pe_task="1.compute-node", failed=37), "unknown", None),
    (_MASTER + _SEPARATOR + _SLAVE, "unknown", None),
    (_SLAVE + _SEPARATOR + _MASTER, "unknown", None),
    (_MASTER + _SEPARATOR + _FAILED_MASTER, "unknown", None),
    (_FAILED_MASTER + _SEPARATOR + _MASTER, "unknown", None),
    (_MASTER + _SEPARATOR + _MASTER, "unknown", None),
    (_MASTER, "succeeded", 0),
    (_FAILED_MASTER, "failed", 1),
    (_MASTER + _SEPARATOR + _accounting_record("124", pe_task="1.other"), "succeeded", 0),
    (_accounting_record("124", pe_task="1.other") + _SEPARATOR + _MASTER, "succeeded", 0),
])
def test_accounting_requires_one_supported_job_record(text, expected, exit_code):
    # Arrange
    target = "123"
    # Act
    result = grid_engine_accounting(text, target)
    # Assert
    assert (result.state, result.exit_code) == (expected, exit_code)


# Fictitious job in the shape of a TSUBAME 4.0 record: values are padded with spaces.
_PADDED = "\n".join(
    f"{name:<24} {value:<20}"
    for name, value in [
        ("jobnumber", "123"), ("taskid", "undefined"), ("pe_taskid", "NONE"),
        ("deleted_by", "NONE"), ("failed", "0"), ("exit_status", "0"),
    ]
)


def test_a_padded_record_of_a_finished_job_is_succeeded():
    # Arrange
    text = "=" * 62 + "\n" + _PADDED + "\n"
    # Act
    result = grid_engine_accounting(text, "123")
    # Assert
    assert (result.state, result.exit_code) == ("succeeded", 0)


# Fictitious rows in the shape of TSUBAME 4.0's plain qstat table.
_TSUBAME_QSTAT = """job-ID     prior   name       user         state submit/start at     queue                          jclass                         slots ja-task-ID
------------------------------------------------------------------------------------------------------------------------------------------------
    1000001 0.55500 example-a  user0000     r     01/01/2026 00:00:00 all.q@node0000                                                    8
    1000002 0.00000 example-b  user0000     qw    01/01/2026 00:00:00                                                                  48
    1000003 0.00000 example-c  user0000     Eqw   01/01/2026 00:00:00                                                                  48
"""


@pytest.mark.parametrize(
    "job_id, expected",
    [("1000001", "running"), ("1000002", "queued"), ("1000003", "unknown")],
)
def test_grid_engine_queue_text_reads_tsubame_plain_qstat(job_id, expected):
    # Arrange
    text = _TSUBAME_QSTAT
    # Act
    status = grid_engine_queue_text(text, job_id)
    # Assert
    assert status.state.value == expected


def test_grid_engine_queue_text_absent_job_defers_to_accounting():
    # Arrange
    text = _TSUBAME_QSTAT
    # Act
    status = grid_engine_queue_text(text, "1")
    # Assert
    assert status is None


# Two jobs, years apart, that got the same number: the old one failed, the new one ran well.
_SUBMITTED = "2026-03-01T09:00:00+00:00"
_OLD_GE = "qsub_time 02/01/2024 08:00:00.000\n" + _accounting_record(exit_status=1)
_NEW_GE = "qsub_time 03/01/2026 18:00:01.000\n" + _accounting_record()
_OLD_GE_CTIME = "qsub_time Thu Feb  1 08:00:00 2024\n" + _accounting_record(exit_status=1)
_NEW_GE_CTIME = "qsub_time Sun Mar  1 18:00:01 2026\n" + _accounting_record()
_OLD_SLURM = "123|FAILED|1:0|2024-02-01T08:00:00\n"
_NEW_SLURM = "123|COMPLETED|0:0|2026-03-01T18:00:01\n"
_REUSED = [
    (grid_engine_accounting, _OLD_GE, _NEW_GE),
    (grid_engine_accounting, _OLD_GE_CTIME, _NEW_GE_CTIME),
    (slurm_accounting, _OLD_SLURM, _NEW_SLURM),
]


@pytest.mark.parametrize("submitted_at", [None, _SUBMITTED])
@pytest.mark.parametrize("old_first", [True, False])
@pytest.mark.parametrize("read,old,new", _REUSED)
def test_of_two_jobs_with_one_number_the_new_one_counts(
    read, old, new, old_first, submitted_at
):
    # Arrange
    text = _SEPARATOR.join([old, new] if old_first else [new, old])
    # Act
    result = read(text, "123", submitted_at)
    # Assert
    assert (result.state, result.exit_code) == ("succeeded", 0)


@pytest.mark.parametrize("read,old,new", _REUSED)
def test_the_record_of_an_earlier_job_is_not_the_result_of_the_new_one(read, old, new):
    # Arrange: the new job has no record yet
    text = old
    # Act
    result = read(text, "123", _SUBMITTED)
    # Assert
    assert (result.state, result.exit_code) == ("unknown", None)


@pytest.mark.parametrize("read,old,new", _REUSED)
def test_an_old_handle_keeps_its_own_result_after_the_number_came_round(read, old, new):
    # Arrange
    text = old + _SEPARATOR + new
    # Act
    result = read(text, "123", "2024-02-01T00:00:00+00:00")
    # Assert
    assert (result.state, result.exit_code) == ("failed", 1)


@pytest.mark.parametrize("read,old,new", _REUSED)
def test_a_handle_without_submit_time_still_reads_its_single_record(read, old, new):
    # Arrange
    text = old
    # Act
    result = read(text, "123")
    # Assert
    assert (result.state, result.exit_code) == ("failed", 1)


def test_a_record_without_submit_time_is_still_read():
    # Arrange
    text = _MASTER
    # Act
    result = grid_engine_accounting(text, "123", _SUBMITTED)
    # Assert
    assert result.state == "succeeded"


def test_two_records_of_the_same_submission_stay_ambiguous():
    # Arrange
    text = _NEW_GE + _SEPARATOR + _NEW_GE
    # Act
    result = grid_engine_accounting(text, "123", _SUBMITTED)
    # Assert
    assert result.state == "unknown"


@pytest.mark.parametrize("read,old,new", _REUSED)
def test_a_later_reused_number_cannot_supply_an_old_handles_result(read, old, new):
    # Arrange
    submitted_at = "2024-02-01T00:00:00+00:00"
    # Act
    result = read(new, "123", submitted_at)
    # Assert
    assert result.state == "unknown"
