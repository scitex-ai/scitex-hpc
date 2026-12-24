"""The ``compute`` Web API end to end: sdk contract -> handler -> host runner.

scitex-sdk's own executor (scope check, parameter validation, project
resolution, response shaping) drives every call. The host's role is played
by a hand-written in-memory ``JobRunner`` (``_memory_runner``) named in the
``SCITEX_COMPUTE_RUNNER`` setting, exactly as a hub names its own.
"""

from __future__ import annotations

import pytest

from tests.scitex_hpc._rest import _memory_runner

READ = ("compute:jobs:read",)
WRITE = ("compute:jobs:read", "compute:jobs:write")
RUNNER = "tests.scitex_hpc._rest._memory_runner.MemoryRunner"


@pytest.fixture(scope="module", autouse=True)
def configured_django():
    import django
    from django.conf import settings

    if not settings.configured:
        settings.configure(SECRET_KEY="compute-api-tests", INSTALLED_APPS=[])
        django.setup()


@pytest.fixture(autouse=True)
def fresh_runner():
    _memory_runner.reset()
    yield
    _memory_runner.reset()


@pytest.fixture
def api(tmp_path):
    """``call(op_id, scopes, item_id=, user=, runner=, **params)``."""
    from django.test import override_settings
    from scitex_sdk.app.api_exec import ApiCaller, execute
    from scitex_sdk.host import AccessError, ProjectAccess

    from scitex_hpc._rest import OPERATIONS

    ops = {op.operation_id: op for op in OPERATIONS}

    def call(
        op_id,
        scopes=WRITE,
        item_id=None,
        user="alice",
        runner=RUNNER,
        can_write=True,
        **params,
    ):
        def resolve(caller, project_id, write):
            if project_id != "owner/project":
                raise AccessError("Project not available", 404)
            return ProjectAccess(project_id, "Synthetic", tmp_path, can_write)

        caller = ApiCaller(user=None, scopes=scopes, token_id=user)
        with override_settings(SCITEX_COMPUTE_RUNNER=runner):
            result = execute(
                ops[op_id],
                caller,
                {"project": "owner/project", **params},
                item_id=item_id,
                resolve_project=resolve,
                request=object(),
            )
        return result.status, result.body

    return call


@pytest.fixture
def created(api):
    status, body = api("compute.jobs.create", code="print(1)")
    return api, status, body


# ---------------------------------------------------------------- declaration


def test_the_plugin_declares_five_job_operations():
    # Arrange
    from scitex_hpc._rest import OPERATIONS

    # Act
    table = sorted((op.method, op.url, op.scope, op.compute_cost) for op in OPERATIONS)
    # Assert
    assert table == [
        ("GET", "/api/v1/compute/jobs", "compute:jobs:read", "light"),
        ("GET", "/api/v1/compute/jobs/{job_id}", "compute:jobs:read", "light"),
        ("POST", "/api/v1/compute/jobs", "compute:jobs:write", "standard"),
        ("POST", "/api/v1/compute/jobs/{job_id}/cancel", "compute:jobs:write", "light"),
        ("POST", "/api/v1/compute/jobs/{job_id}/tail", "compute:jobs:read", "light"),
    ]


def test_every_operation_is_project_scoped():
    # Arrange
    from scitex_hpc._rest import OPERATIONS

    # Act
    scoped = {op.operation_id: op.project_scoped for op in OPERATIONS}
    # Assert
    assert all(scoped.values()) and len(scoped) == 5


def test_only_create_is_asynchronous():
    # Arrange
    from scitex_hpc._rest import OPERATIONS

    # Act
    statuses = {op.verb: op.success_status for op in OPERATIONS}
    # Assert
    assert statuses == {
        "list": 200,
        "get": 200,
        "create": 202,
        "cancel": 200,
        "tail": 200,
    }


def test_declared_error_codes_are_compute_codes():
    # Arrange
    from scitex_hpc._rest import OPERATIONS

    # Act
    codes = {(e.code, e.status) for op in OPERATIONS for e in op.errors}
    # Assert
    assert codes == {
        ("compute.unavailable", 503),
        ("compute.invalid_job", 400),
        ("compute.job_not_found", 404),
        ("compute.quota_exceeded", 429),
        ("compute.insufficient_credit", 402),
        ("compute.write_access_required", 403),
    }


def test_the_entry_point_publishes_the_plugin():
    # Arrange
    from importlib.metadata import entry_points

    # Act
    names = {ep.name: ep.value for ep in entry_points(group="scitex.apis")}
    # Assert
    assert names.get("compute") == "scitex_hpc._rest:PLUGIN"


def test_the_entry_point_loads_a_plugin_with_id_compute():
    # Arrange
    from importlib.metadata import entry_points

    (ep,) = [e for e in entry_points(group="scitex.apis") if e.name == "compute"]
    # Act
    plugin = ep.load()
    # Assert
    assert (plugin.id, len(plugin.routes)) == ("compute", 5)


# ---------------------------------------------------------------- create


def test_create_answers_202_with_a_queued_job(created):
    # Arrange
    _, status, body = created
    # Act
    job = body["job"]
    # Assert
    assert (status, job["status"], job["state"], job["network"]) == (
        202,
        "queued",
        "queued",
        "none",
    )


def test_create_applies_the_documented_defaults(created):
    # Arrange
    _, _, body = created
    # Act
    job = body["job"]
    limits = (
        job["cpus"],
        job["memory_gb"],
        job["time_limit_minutes"],
        job["project_access"],
    )
    # Assert
    assert limits == (1, 1, 5, "ro")


def test_the_job_carries_exactly_the_documented_fields(created):
    # Arrange
    _, _, body = created
    # Act
    keys = set(body["job"])
    # Assert
    assert keys == {
        "id",
        "state",
        "status",
        "project",
        "created_at",
        "started_at",
        "finished_at",
        "exit_code",
        "cpus",
        "memory_gb",
        "time_limit_minutes",
        "project_access",
        "network",
        "cpu_seconds",
        "wall_seconds",
    }


def test_create_passes_the_requested_limits_to_the_runner(api):
    # Arrange
    params = dict(cpus=4, memory_gb=8, time_limit_minutes=30, project_access="rw")
    # Act
    _, body = api("compute.jobs.create", code="x = 1", **params)
    job = body["job"]
    # Assert
    assert (job["cpus"], job["memory_gb"], job["time_limit_minutes"]) == (4, 8, 30)


def test_create_with_empty_code_is_400(api):
    # Arrange
    code = ""
    # Act
    status, body = api("compute.jobs.create", code=code)
    # Assert
    assert (status, body["code"]) == (400, "api.missing_parameter")


def test_create_with_blank_code_is_an_invalid_job(api):
    # Arrange
    code = "  \n\t"
    # Act
    status, body = api("compute.jobs.create", code=code)
    # Assert
    assert (status, body["code"]) == (400, "compute.invalid_job")


def test_create_with_code_over_65536_bytes_is_an_invalid_job(api):
    # Arrange
    code = "#" + "é" * 32768  # 65537 UTF-8 bytes, 32769 characters
    # Act
    status, body = api("compute.jobs.create", code=code)
    # Assert
    assert (status, body["code"]) == (400, "compute.invalid_job")


def test_create_with_code_of_exactly_65536_bytes_is_accepted(api):
    # Arrange
    code = "#" * 65536
    # Act
    status, _ = api("compute.jobs.create", code=code)
    # Assert
    assert status == 202


def test_create_with_a_nul_in_code_is_an_invalid_job(api):
    # Arrange
    code = "print(1)\x00"
    # Act
    status, body = api("compute.jobs.create", code=code)
    # Assert
    assert (status, body["code"]) == (400, "compute.invalid_job")


@pytest.mark.parametrize("name", ["cpus", "memory_gb", "time_limit_minutes"])
def test_create_with_a_limit_below_one_is_an_invalid_job(api, name):
    # Arrange
    params = {name: 0}
    # Act
    status, body = api("compute.jobs.create", code="x = 1", **params)
    # Assert
    assert (status, body["code"]) == (400, "compute.invalid_job")


def test_create_with_an_unknown_project_access_is_400(api):
    # Arrange
    access = "admin"
    # Act
    status, body = api("compute.jobs.create", code="x = 1", project_access=access)
    # Assert
    assert (status, body["code"]) == (400, "api.invalid_parameter")


def test_rw_without_project_write_access_is_403(api):
    # Arrange
    access = "rw"
    # Act
    status, body = api(
        "compute.jobs.create", code="x = 1", project_access=access, can_write=False
    )
    # Assert
    assert (status, body["code"]) == (403, "compute.write_access_required")


def test_the_read_scope_cannot_create(api):
    # Arrange
    scopes = READ
    # Act
    status, body = api("compute.jobs.create", scopes=scopes, code="x = 1")
    # Assert
    assert (status, body["code"]) == (403, "api.insufficient_scope")


# ---------------------------------------------------------------- get / list


def test_get_returns_the_callers_job(created):
    # Arrange
    api, _, body = created
    job_id = body["job"]["id"]
    # Act
    status, got = api("compute.jobs.get", scopes=READ, item_id=job_id)
    # Assert
    assert (status, got["data"]["id"]) == (200, job_id)


def test_get_never_forwards_host_internal_keys(created):
    # Arrange
    api, _, body = created
    # Act
    _, got = api("compute.jobs.get", scopes=READ, item_id=body["job"]["id"])
    # Assert
    assert not {"host_path", "code"} & set(got["data"])


def test_get_of_another_callers_job_is_404(created):
    # Arrange
    api, _, body = created
    # Act
    status, got = api(
        "compute.jobs.get", scopes=READ, item_id=body["job"]["id"], user="mallory"
    )
    # Assert
    assert (status, got["code"]) == (404, "compute.job_not_found")


def test_get_of_an_unknown_job_is_404(api):
    # Arrange
    job_id = "job-does-not-exist"
    # Act
    status, body = api("compute.jobs.get", scopes=READ, item_id=job_id)
    # Assert
    assert (status, body["code"]) == (404, "compute.job_not_found")


def test_list_returns_the_callers_jobs_newest_first(api):
    # Arrange
    ids = [api("compute.jobs.create", code=f"x = {n}")[1]["job"]["id"] for n in (1, 2)]
    api("compute.jobs.create", code="x = 3", user="mallory")
    # Act
    status, body = api("compute.jobs.list", scopes=READ)
    # Assert
    assert (status, [j["id"] for j in body["data"]]) == (200, ids[::-1])


def test_list_paginates_with_a_cursor(api):
    # Arrange
    for n in range(3):
        api("compute.jobs.create", code=f"x = {n}")
    _, first = api("compute.jobs.list", scopes=READ, limit=2)
    # Act
    _, second = api(
        "compute.jobs.list", scopes=READ, limit=2, cursor=first["next_cursor"]
    )
    # Assert
    assert (first["has_more"], len(second["data"]), second["has_more"]) == (
        True,
        1,
        False,
    )


# ---------------------------------------------------------------- cancel / logs


def test_cancel_marks_the_job_cancelled(created):
    # Arrange
    api, _, body = created
    # Act
    status, got = api("compute.jobs.cancel", item_id=body["job"]["id"])
    # Assert
    assert (status, got["data"]["status"], got["data"]["state"]) == (
        200,
        "cancelled",
        "canceled",
    )


def test_cancel_of_another_callers_job_is_404(created):
    # Arrange
    api, _, body = created
    # Act
    status, got = api("compute.jobs.cancel", item_id=body["job"]["id"], user="eve")
    # Assert
    assert (status, got["code"]) == (404, "compute.job_not_found")


def test_the_read_scope_cannot_cancel(created):
    # Arrange
    api, _, body = created
    # Act
    status, got = api("compute.jobs.cancel", scopes=READ, item_id=body["job"]["id"])
    # Assert
    assert (status, got["code"]) == (403, "api.insufficient_scope")


def test_logs_is_read_only_under_the_read_scope():
    # Arrange
    from scitex_hpc._rest import OPERATIONS

    # Act
    (logs,) = [op for op in OPERATIONS if op.verb == "tail"]
    # Assert
    assert (logs.read_only, logs.scope) == (True, "compute:jobs:read")


def test_logs_answers_the_tail_with_the_read_scope(created):
    # Arrange
    api, _, body = created
    # Act
    status, got = api("compute.jobs.tail", scopes=READ, item_id=body["job"]["id"])
    # Assert
    assert (status, set(got["data"])) == (200, {"text", "truncated", "size"})


def test_logs_never_answers_more_than_max_bytes(created):
    # Arrange
    api, _, body = created
    # Act
    _, got = api(
        "compute.jobs.tail", scopes=READ, item_id=body["job"]["id"], max_bytes=10
    )
    data = got["data"]
    # Assert
    assert (len(data["text"].encode()), data["truncated"]) == (10, True)


@pytest.mark.parametrize("max_bytes", [0, 1048577])
def test_logs_with_max_bytes_out_of_range_is_400(created, max_bytes):
    # Arrange
    api, _, body = created
    # Act
    status, got = api(
        "compute.jobs.tail",
        scopes=READ,
        item_id=body["job"]["id"],
        max_bytes=max_bytes,
    )
    # Assert
    assert (status, got["code"]) == (400, "api.invalid_parameter")


def test_logs_of_another_callers_job_is_404(created):
    # Arrange
    api, _, body = created
    # Act
    status, got = api(
        "compute.jobs.tail", scopes=READ, item_id=body["job"]["id"], user="eve"
    )
    # Assert
    assert (status, got["code"]) == (404, "compute.job_not_found")


# ---------------------------------------------------------------- host runner


@pytest.mark.parametrize("runner", [None, "", "no_such_module.Runner"])
def test_no_usable_runner_is_503_unavailable(api, runner):
    # Arrange
    configured = runner
    # Act
    status, body = api("compute.jobs.create", code="x = 1", runner=configured)
    # Assert
    assert (status, body["code"], body["retryable"]) == (
        503,
        "compute.unavailable",
        False,
    )


@pytest.mark.parametrize("retryable", [True, False])
def test_the_runner_says_whether_a_retry_can_work(api, retryable):
    # Arrange
    from scitex_hpc import compute_port as _port

    _memory_runner.RAISE[0] = _port.RunnerUnavailable("off", retryable=retryable)
    # Act
    _status, body = api("compute.jobs.create", code="x = 1")
    # Assert
    assert body["retryable"] is retryable


def test_a_refusal_of_a_runner_that_says_nothing_can_be_retried(api):
    # Arrange
    from scitex_hpc import compute_port as _port

    _memory_runner.RAISE[0] = _port.RunnerUnavailable("isolation is down")
    # Act
    _status, body = api("compute.jobs.create", code="x = 1")
    # Assert
    assert body["retryable"] is True


@pytest.mark.parametrize(
    ("name", "status", "code"),
    [
        ("RunnerUnavailable", 503, "compute.unavailable"),
        ("QuotaExceeded", 429, "compute.quota_exceeded"),
        ("InsufficientCredit", 402, "compute.insufficient_credit"),
        ("InvalidJob", 400, "compute.invalid_job"),
    ],
)
def test_each_runner_refusal_maps_to_its_problem(api, name, status, code):
    # Arrange
    from scitex_hpc import compute_port as _port

    _memory_runner.RAISE[0] = getattr(_port, name)("refused by the host")
    # Act
    got_status, body = api("compute.jobs.create", code="x = 1")
    # Assert
    assert (got_status, body["code"], body["detail"]) == (
        status,
        code,
        "refused by the host",
    )


def test_a_runner_refusal_on_list_is_mapped_too(api):
    # Arrange
    from scitex_hpc import compute_port as _port

    _memory_runner.RAISE[0] = _port.RunnerUnavailable("isolation is down")
    # Act
    status, body = api("compute.jobs.list", scopes=READ)
    # Assert
    assert (status, body["code"]) == (503, "compute.unavailable")


def test_a_job_that_is_not_network_isolated_is_never_shown(api):
    # Arrange
    _memory_runner.LEAK["network"] = "bridge"
    try:
        # Act
        status, body = api("compute.jobs.create", code="x = 1")
    finally:
        del _memory_runner.LEAK["network"]
    # Assert
    assert (status, body["code"], body["retryable"]) == (
        503,
        "compute.unavailable",
        False,
    )


def test_the_memory_runner_satisfies_the_port_protocol():
    # Arrange
    from scitex_hpc.compute_port import JobRunner

    # Act
    runner = _memory_runner.MemoryRunner()
    # Assert
    assert isinstance(runner, JobRunner)


# EOF
