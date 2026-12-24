"""Execute generated shell boundaries locally against inert scheduler executables."""

import json
import os
import re
import shlex
import subprocess
import sys

import pytest

from scitex_hpc.scheduler import (
    BatchRequest,
    ComputeClient,
    HostProfile,
    JobHandle,
    ResourceBundle,
    _plan,
)
from scitex_hpc.scheduler._plan import check_grid_engine_directives


def no_transport(*_):
    raise RuntimeError("Planning must not contact a transport")


@pytest.fixture(params=["slurm", "grid-engine"])
def submission_case(request, tmp_path):
    scheduler = request.param
    work = tmp_path / "work ' ; touch NOT_ALLOWED"
    work.mkdir()
    scripts = tmp_path / "bin"
    scripts.mkdir()
    capture = tmp_path / "scheduler.json"
    executable = scripts / ("sbatch" if scheduler == "slurm" else "qsub")
    executable.write_text(
        "#!"
        + sys.executable
        + "\nimport os,sys,json\nfrom pathlib import Path\nPath(os.environ['CAPTURE']).write_text(json.dumps({'args':sys.argv[1:],'script':sys.stdin.read(),'inherited_gres':os.environ.get('SBATCH_GRES')}))\nsys.stdout.write('12345\\n')\n"
    )
    executable.chmod(0o700)
    hostile = "$(touch ESCAPED)\n#$ -t 1-99\n#SBATCH --gpus=99\n' ; touch ESCAPED ; '"
    result_file = work / "arguments.json"
    spec = BatchRequest(
        (
            sys.executable,
            "-c",
            "import sys,json;from pathlib import Path;Path(sys.argv[1]).write_text(json.dumps(sys.argv[2:]))",
            str(result_file),
            hostile,
        ),
        str(work),
    )
    bundle = ResourceBundle("test_cpu", 4, 8192) if scheduler == "grid-engine" else None
    client = ComputeClient(
        HostProfile(
            "example",
            scheduler,
            account="test",
            bundle=bundle,
            dialect="tsubame" if scheduler == "grid-engine" else None,
        )
    )
    plan = client.plan(spec, name="safe123")
    body = shlex.split(plan.command)
    # Execute the exact command body without login startup, with owned HOME/PATH.
    env = {
        **os.environ,
        "PATH": str(scripts) + os.pathsep + os.environ["PATH"],
        "CAPTURE": str(capture),
        "HOME": str(tmp_path),
        "SBATCH_GRES": "gpu:999",
    }
    subprocess.run(
        ["bash", "--noprofile", "--norc", "-c", body[2]],
        env=env,
        text=True,
        capture_output=True,
        check=True,
        timeout=15,
    )
    captured = json.loads(capture.read_text())
    script = work / "received.sh"
    script.write_text(captured["script"])
    subprocess.run(
        ["bash", "--noprofile", "--norc", str(script)],
        env=env,
        text=True,
        capture_output=True,
        check=True,
        timeout=15,
    )
    return {
        "scheduler": scheduler,
        "wrapper": body[:2],
        "plan": plan,
        "captured": captured,
        "received_argv": json.loads(result_file.read_text()),
        "hostile": hostile,
        "unexpected_files": [
            str(p) for p in [work / "ESCAPED", tmp_path / "NOT_ALLOWED"] if p.exists()
        ],
    }


def test_generated_submission_uses_login_shell_boundary(submission_case):
    # Arrange
    case = submission_case
    # Act
    wrapper = case["wrapper"]
    # Assert
    assert wrapper == ["bash", "-lc"]


def test_generated_workload_preserves_hostile_argument_literally(submission_case):
    # Arrange
    case = submission_case
    # Act
    actual = case["received_argv"]
    # Assert
    assert actual == [case["hostile"]]


def test_quoted_metadata_does_not_execute_shell_substitutions(submission_case):
    # Arrange
    case = submission_case
    # Act
    unexpected = case["unexpected_files"]
    # Assert
    assert unexpected == []


def test_plans_never_claim_actual_allocation_observation(submission_case):
    # Arrange
    plan = submission_case["plan"]
    # Act
    observed = plan.allocation_observed
    # Assert
    assert observed is False


def test_native_defaults_cannot_inject_unplanned_slurm_gpus(submission_case):
    # Arrange
    case = submission_case
    expected = None if case["scheduler"] == "slurm" else "gpu:999"
    # Act
    actual = case["captured"]["inherited_gres"]
    # Assert
    assert actual == expected


def test_grid_engine_disables_embedded_directives_and_request_defaults(submission_case):
    # Arrange
    case = submission_case
    args = case["captured"]["args"]
    # Act
    actual = (
        (args[0], args[args.index("-C") + 1])
        if case["scheduler"] == "grid-engine"
        else (args[0], args[1])
    )
    expected = (
        ("-clear", case["plan"].directive_prefix)
        if case["scheduler"] == "grid-engine"
        else ("--parsable", "--nodes=1")
    )
    # Assert
    assert actual == expected


def test_batch_module_initialization_runs_before_workload_without_login_startup(
    tmp_path,
):
    # Arrange
    init, receipt = tmp_path / "module-init.sh", tmp_path / "module-receipt.txt"
    init.write_text("module() { export SCI_TEST_MODULE=loaded; }\n")
    spec = BatchRequest(
        (
            sys.executable,
            "-c",
            "import os,sys;from pathlib import Path;Path(sys.argv[1]).write_text(os.environ['SCI_TEST_MODULE'])",
            str(receipt),
        ),
        str(tmp_path),
    )
    client = ComputeClient(
        HostProfile("example", "slurm", module_init=str(init), modules=("Test/1.0",))
    )
    # Act
    words = shlex.split(shlex.split(client.plan(spec).command)[2])
    script = words[words.index("printf") + 2]
    subprocess.run(
        ["bash", "--noprofile", "--norc", "-c", script],
        text=True,
        capture_output=True,
        check=True,
        timeout=15,
    )
    # Assert
    assert receipt.read_text() == "loaded"


@pytest.mark.parametrize(
    "native_id", ["--user=someone", "123; touch escaped", "1_2", "123\n456", "0"]
)
def test_malicious_or_unsupported_job_identity_is_rejected(native_id):
    # Arrange
    host, scheduler = "example", "slurm"
    # Act
    construct = JobHandle
    # Assert
    with pytest.raises(ValueError, match="batch job ID"):
        construct(host, scheduler, native_id)


@pytest.mark.parametrize(
    "path", ["relative/project", "/work/../secret", "~/../secret", "/work\n#$ -q wrong"]
)
def test_unsafe_working_directory_is_rejected(path):
    # Arrange
    argv = ("hostname",)
    # Act
    construct = BatchRequest
    # Assert
    with pytest.raises(ValueError):
        construct(argv, path)


@pytest.mark.parametrize("path", ["/work/$JOB_ID", "/work/%j"])
def test_log_placeholder_paths_refused_before_submission(path):
    # Arrange
    client = ComputeClient(HostProfile("example", "slurm"), runner=no_transport)
    # Act
    spec = BatchRequest(("hostname",), path)
    # Assert
    with pytest.raises(ValueError, match="Scheduler log paths"):
        client.plan(spec)


@pytest.mark.parametrize("resource", [{"cpus": 8}, {"walltime_seconds": 61}])
def test_bundle_capacity_and_walltime_limit_refuse_without_transport(resource):
    # Arrange
    p = HostProfile(
        "example",
        "grid-engine",
        account="test",
        dialect="tsubame",
        bundle=ResourceBundle("test", 4, 8192),
        max_walltime_seconds=60,
    )
    c = ComputeClient(p, runner=no_transport)
    # Act
    spec = BatchRequest(("hostname",), "/work", **resource)
    # Assert
    with pytest.raises(ValueError):
        c.plan(spec)


def test_excess_bundle_capacity_is_visible_before_submission():
    # Arrange
    p = HostProfile(
        "example",
        "grid-engine",
        account="test",
        dialect="tsubame",
        bundle=ResourceBundle("test", 4, 8192),
    )
    # Act
    plan = ComputeClient(p).plan(BatchRequest(("hostname",), "/work"))
    # Assert
    assert (plan.planned, bool(plan.warnings), plan.allocation_observed) == (
        {"cpus": 4, "memory_mib": 8192, "gpus": 0},
        True,
        False,
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"scheduler": "pbs"},
        {"scheduler": "grid-engine"},
        {"scheduler": "slurm", "account": "x\n--gpus=99"},
    ],
)
def test_profiles_cannot_infer_backend_or_accept_scheduler_option_injection(kwargs):
    # Arrange
    host = "example"
    # Act
    construct = HostProfile
    # Assert
    with pytest.raises(ValueError):
        construct(host, **kwargs)


@pytest.mark.parametrize("path", ["/work/a,b", "/work/a:b"])
def test_grid_engine_native_log_path_separators_refused_before_transport(path):
    # Arrange
    profile = HostProfile(
        "example",
        "grid-engine",
        account="test",
        dialect="tsubame",
        bundle=ResourceBundle("test", 4, 8192),
    )
    client = ComputeClient(profile, runner=no_transport)
    # Act
    spec = BatchRequest(("hostname",), path)
    # Assert
    with pytest.raises(ValueError, match="Grid Engine log paths"):
        client.plan(spec)


@pytest.mark.parametrize("dialect", [None, "generic", "other-site"])
def test_grid_engine_requires_explicit_supported_site_dialect(dialect):
    # Arrange
    bundle = ResourceBundle("test", 4, 8192)
    # Act
    construct = HostProfile
    # Assert
    with pytest.raises(ValueError, match="dialect"):
        construct(
            "example", "grid-engine", account="test", bundle=bundle, dialect=dialect
        )


def test_grid_engine_plan_exposes_supported_dialect():
    # Arrange
    profile = HostProfile(
        "example",
        "grid-engine",
        account="test",
        dialect="tsubame",
        bundle=ResourceBundle("test", 4, 8192),
    )
    # Act
    plan = ComputeClient(profile).plan(BatchRequest(("hostname",), "/work"))
    # Assert
    assert plan.dialect == "tsubame"


def test_slurm_does_not_apply_grid_engine_log_path_restrictions():
    # Arrange
    client = ComputeClient(HostProfile("example", "slurm"), runner=no_transport)
    # Act
    plan = client.plan(BatchRequest(("hostname",), "/work/a,b:c"))
    # Assert
    assert plan.stdout_path.startswith("/work/a,b:c/")


def test_grid_engine_directive_prefix_is_never_empty_and_matches_no_script_line(
    submission_case,
):
    # Arrange
    case = submission_case
    if case["scheduler"] != "grid-engine":
        return
    args = case["captured"]["args"]
    prefix = args[args.index("-C") + 1]
    script_lines = case["captured"].get("script", "").splitlines()
    # Act
    actual = (bool(prefix), any(line.startswith(prefix) for line in script_lines))
    # Assert
    assert actual == (True, False)


def _grid_engine_client(runner=None):
    profile = HostProfile(
        "example",
        "grid-engine",
        account="test",
        dialect="tsubame",
        bundle=ResourceBundle("test", 4, 8192),
    )
    return ComputeClient(profile, runner=runner)


def _submitted_script(plan):
    words = shlex.split(shlex.split(plan.command)[2])
    return words[words.index("printf") + 2]


def test_grid_engine_directive_prefix_is_drawn_fresh_for_every_plan():
    # Arrange
    client = _grid_engine_client(runner=no_transport)
    spec = BatchRequest(("hostname",), "/work")
    # Act
    prefixes = {client.plan(spec).directive_prefix for _ in range(3)}
    # Assert
    assert len(prefixes) == 3 and all(
        re.fullmatch(r"#SCITEX_HPC_[0-9a-f]{32}", p) for p in prefixes
    )


def test_grid_engine_plan_passes_its_own_prefix_to_qsub():
    # Arrange
    client = _grid_engine_client(runner=no_transport)
    # Act
    plan = client.plan(BatchRequest(("hostname",), "/work"))
    words = shlex.split(shlex.split(plan.command)[2])
    # Assert
    assert words[words.index("-C") + 1] == plan.directive_prefix


def test_directive_like_workload_lines_never_match_the_plan_prefix():
    # Arrange
    text = "\n".join(
        [
            "x",
            "#$ -t 1-99",
            "#$-l gpu=8",
            "#SCITEX_HPC_NO_DIRECTIVES -l gpu=8",
            "#SCITEX_HPC_ -q other",
            "#SCITEX_HPC_0123456789abcdef0123456789abcdef -q other",
        ]
    )
    client = _grid_engine_client(runner=no_transport)
    # Act
    plan = client.plan(BatchRequest(("echo", text), "/work"))
    matching = [
        line
        for line in _submitted_script(plan).splitlines()
        if line.startswith(plan.directive_prefix)
    ]
    # Assert
    assert matching == []


def test_workload_containing_the_plan_prefix_is_refused():
    # Arrange
    prefix = "#SCITEX_HPC_" + "0" * 32
    profile = _grid_engine_client().profile
    spec = BatchRequest(("echo", "x\n" + prefix + " -l gpu=8"), "/work")
    # Act
    plan = _plan.plan_job
    # Assert
    with pytest.raises(ValueError, match="Refusing to submit"):
        plan(profile, spec, name="safe123", directive_prefix=prefix)


@pytest.mark.parametrize(
    "script, expected",
    [
        ("#!/bin/bash\n#P -l x=1\nexec true\n", ()),
        ("#!/bin/bash\nexec true\n", ("#P -l x=1",)),
        ("#!/bin/bash\n#P -l x=1\n#P -l y=2\n", ("#P -l x=1",)),
        ("#!/bin/bash\necho '#P -l x=1'\n", ()),
    ],
)
def test_directive_block_must_equal_what_the_planner_produced(script, expected):
    # Arrange
    prefix = "#P"
    # Act
    check = check_grid_engine_directives
    # Assert
    with pytest.raises(ValueError, match="Refusing to submit"):
        check(script, prefix, expected)


def test_directive_block_equal_to_the_planned_block_is_accepted():
    # Arrange
    script = "#!/bin/bash\n#P -l x=1\nexec true\n"
    # Act
    result = check_grid_engine_directives(script, "#P", ("#P -l x=1",))
    # Assert
    assert result is None


def priority_profile(scheduler, priority_range=(-5, -3), priority_default=-5):
    if scheduler == "slurm":
        return HostProfile(
            "example", "slurm", priority_range=(0, 10), priority_default=0
        )
    return HostProfile(
        "example",
        "grid-engine",
        account="test",
        dialect="tsubame",
        bundle=ResourceBundle("test", 4, 8192),
        priority_range=priority_range,
        priority_default=priority_default,
    )


@pytest.mark.parametrize(
    "scheduler,priority,expected",
    [("grid-engine", -4, ["-p", "-4"]), ("slurm", 5, ["--nice=5"])],
)
def test_priority_reaches_the_scheduler_argv(tmp_path, scheduler, priority, expected):
    # Arrange: an inert scheduler executable records the arguments it receives
    scripts = tmp_path / "bin"
    scripts.mkdir()
    capture = tmp_path / "args.json"
    executable = scripts / ("sbatch" if scheduler == "slurm" else "qsub")
    executable.write_text(
        "#!"
        + sys.executable
        + "\nimport os,sys,json\nfrom pathlib import Path\n"
        + "Path(os.environ['CAPTURE']).write_text(json.dumps(sys.argv[1:]))\n"
        + "sys.stdin.read()\nsys.stdout.write('12345\\n')\n"
    )
    executable.chmod(0o700)
    work = tmp_path / "work"
    work.mkdir()
    client = ComputeClient(priority_profile(scheduler), runner=no_transport)
    plan = client.plan(BatchRequest(("hostname",), str(work), priority=priority))
    env = {
        **os.environ,
        "PATH": str(scripts) + os.pathsep + os.environ["PATH"],
        "CAPTURE": str(capture),
        "HOME": str(tmp_path),
    }
    # Act
    subprocess.run(
        ["bash", "--noprofile", "--norc", "-c", shlex.split(plan.command)[2]],
        env=env,
        text=True,
        capture_output=True,
        check=True,
        timeout=15,
    )
    args = json.loads(capture.read_text())
    # Assert
    assert any(args[i : i + len(expected)] == expected for i in range(len(args))), args


@pytest.mark.parametrize("priority", [-6, -2])
def test_priority_outside_the_profile_range_is_refused(priority):
    # Arrange
    client = ComputeClient(priority_profile("grid-engine"), runner=no_transport)
    # Act
    plan = client.plan
    # Assert
    with pytest.raises(ValueError, match="outside this profile's range"):
        plan(BatchRequest(("hostname",), "/work", priority=priority))


def test_priority_needs_a_profile_range():
    # Arrange
    client = ComputeClient(
        priority_profile("grid-engine", priority_range=None, priority_default=None),
        runner=no_transport,
    )
    # Act
    plan = client.plan
    # Assert
    with pytest.raises(ValueError, match="does not declare a priority_range"):
        plan(BatchRequest(("hostname",), "/work", priority=-5))


@pytest.mark.parametrize("priority,warned", [(-5, False), (-4, True), (None, False)])
def test_raised_priority_warns_about_site_charges(priority, warned):
    # Arrange
    client = ComputeClient(priority_profile("grid-engine"), runner=no_transport)
    # Act
    plan = client.plan(
        BatchRequest(("hostname",), "/work", cpus=4, memory_mib=8192, priority=priority)
    )
    # Assert
    assert any("Priority above the site default" in w for w in plan.warnings) is warned


def test_unset_priority_adds_no_scheduler_option():
    # Arrange
    client = ComputeClient(priority_profile("grid-engine"), runner=no_transport)
    # Act
    words = shlex.split(
        shlex.split(client.plan(BatchRequest(("hostname",), "/work")).command)[2]
    )
    qsub_args = words[words.index("qsub") :]
    # Assert
    assert "-p" not in qsub_args


@pytest.mark.parametrize(
    "kwargs",
    [
        {"priority_range": (-3, -5)},
        {"priority_range": (-5, -3), "priority_default": -1},
        {"priority_default": -5},
    ],
)
def test_inconsistent_priority_profile_is_refused(kwargs):
    # Arrange
    values = {
        "account": "test",
        "dialect": "tsubame",
        "bundle": ResourceBundle("test", 4, 8192),
        **kwargs,
    }
    # Act
    build = HostProfile
    # Assert
    with pytest.raises(ValueError, match="priority"):
        build("example", "grid-engine", **values)


@pytest.mark.parametrize("prefix", ["", " "])
def test_empty_directive_prefix_is_refused(prefix):
    # Arrange
    script = "#!/bin/bash\nexec true\n"
    # Act
    check = check_grid_engine_directives
    # Assert
    with pytest.raises(ValueError, match="non-empty"):
        check(script, prefix)
