import io
import json
import os
import runpy
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / "scripts/qualify_qwen38_tp2.py"
CHECKER = ROOT / "scripts/check_qwen38_tp2_preflight.py"
GPU_A = "GPU-aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
GPU_B = "GPU-bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"


@pytest.mark.parametrize("memory_delta", [0, 1])
@pytest.mark.parametrize("driver", ["", "nvidia"])
def test_target_preflight_validates_registered_aggregate_memory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_delta: int, driver: str
) -> None:
    from matric_eval.studies.batch import parallelism_attestation
    from matric_eval.studies.gpu import (
        A100_TP2_PROFILE,
        NVLINK_P2P_TOPOLOGY_POLICY,
        GpuAllocation,
        GpuExecutionBinding,
    )

    check = runpy.run_path(str(CHECKER))["_check_target"]
    gpus = [GPU_A, GPU_B]
    model_path = tmp_path / "model"
    study = SimpleNamespace(parallelism_profile=A100_TP2_PROFILE, canonical_sha256="a" * 64)
    allocation = GpuAllocation(
        tuple(gpus),
        2 * A100_TP2_PROFILE.minimum_memory_mib_per_device + memory_delta,
        NVLINK_P2P_TOPOLOGY_POLICY,
    )
    attestation = parallelism_attestation(
        GpuExecutionBinding(allocation, A100_TP2_PROFILE),
        tensor_parallel_size=2,
        pipeline_parallel_size=1,
        visible_gpu_uuids=gpus,
    )
    (tmp_path / "record.json").write_text(
        json.dumps({"gpu_uuids": gpus, "container": "owned", "resource_id": "resource"})
    )
    receipt = tmp_path / "server.json"
    receipt.write_text(
        json.dumps(
            {"protocol_sha256": study.canonical_sha256, "runtime": {"parallelism": attestation}}
        )
    )

    class FakeDocker:
        def __init__(self, host):
            pass

        def inspect(self, container):
            assert container == "owned"
            return {
                "Id": "owned-id",
                "State": {"Running": True},
                "Config": {"Labels": {"matric.resource": "resource"}},
                "HostConfig": {
                    "DeviceRequests": [
                        {
                            "Driver": driver,
                            "DeviceIDs": gpus,
                            "Count": 0,
                            "Capabilities": [["gpu"]],
                            "Options": {},
                        }
                    ]
                },
            }

        def cuda(self):
            return [(GPU_A, 1), (GPU_B, 2)]

        def cgroup(self, pid):
            return "/docker/owned-id"

    monkeypatch.setitem(check.__globals__, "Docker", FakeDocker)
    monkeypatch.setattr(
        check.__globals__["urllib"].request,
        "urlopen",
        lambda *args, **kwargs: io.BytesIO(
            json.dumps({"data": [{"id": "source"}, {"id": str(model_path)}]}).encode()
        ),
    )
    args = SimpleNamespace(
        resource_directory=tmp_path,
        gpu=gpus,
        server_receipt=receipt,
        port=18093,
        model_id="source",
        model_path=model_path,
    )
    if memory_delta:
        with pytest.raises(RuntimeError, match="execution binding"):
            check(args, study)
    else:
        result = check(args, study)
        assert result["cuda_gpu_uuids"] == gpus
        assert result["tensor_parallel_size"] == 2


def _runner_namespace():
    return runpy.run_path(str(RUNNER))


def test_qualification_runner_accepts_manifest_matched_agentic_inputs(tmp_path: Path) -> None:
    parser = _runner_namespace()["build_parser"]()
    manifest = tmp_path / "pilot-manifest.json"
    summary = tmp_path / "agentic-inputs-summary.json"
    scored_ids = tmp_path / "tau3-scored-ids.json"

    args = parser.parse_args(
        [
            "--gpu",
            GPU_A,
            "--gpu",
            GPU_B,
            "--source-manifest",
            str(manifest),
            "--source-summary",
            str(summary),
            "--scored-ids",
            str(scored_ids),
        ]
    )

    assert args.source_manifest == manifest
    assert args.source_summary == summary
    assert args.scored_ids == scored_ids


def test_qualification_scripts_are_executable_and_content_free() -> None:
    runner = RUNNER.read_text(encoding="utf-8")
    checker = CHECKER.read_text(encoding="utf-8")

    for path in (RUNNER, CHECKER):
        mode = stat.S_IMODE(path.stat().st_mode)
        assert mode & 0o111 == 0o111
        assert mode & 0o002 == 0
    attempt = runner[runner.index("def _run_attempt") :]
    assert attempt.index("content_free_inference_canary(") < attempt.index('if kind == "success"')
    assert '"inject-container-stop"' in attempt
    assert "_verify_cleanup(" in attempt
    assert "_unmount_storage(" in attempt
    assert '"public_receipt_contains_raw_prompts_or_outputs": False' in runner
    assert '"public_receipt_contains_lease_credentials": False' in runner
    assert "DeviceRequests" in checker
    assert "validate_parallelism_attestation" in checker


def test_preflight_plan_preserves_two_gpu_rank_order(tmp_path: Path) -> None:
    namespace = _runner_namespace()
    attempt = tmp_path / "attempt"
    attempt.mkdir()

    path = namespace["_preflight_plan"](
        workspace=ROOT,
        revision="a" * 40,
        protocol=tmp_path / "protocol.json",
        manifest=tmp_path / "manifest.json",
        summary=tmp_path / "summary.json",
        scored_ids=tmp_path / "scored.json",
        attempt=attempt,
        evidence=tmp_path / "evidence",
        gpus=(GPU_A, GPU_B),
        port=18093,
    )

    plan = json.loads(path.read_text(encoding="utf-8"))
    assert [check["stage"] for check in plan["checks"]] == [
        "static",
        "auxiliary",
        "static",
        "cpu",
        "auxiliary",
        "target",
    ]
    tau_input = plan["checks"][0]
    assert tau_input["id"] == "tau-diagnostic-inputs"
    command = tau_input["command"]
    assert [
        command[index + 1] for index, value in enumerate(command) if value == "--diagnostic-id"
    ] == list(namespace["TAU_DIAGNOSTIC_IDS"])
    assert tau_input["receipt_contract"]["execution_scope"]["selected_ids"] == list(
        namespace["TAU_DIAGNOSTIC_IDS"]
    )
    simulator = plan["checks"][1]
    assert simulator["id"] == "tau-simulator-endurance"
    assert simulator["stage"] == "auxiliary"
    assert str(ROOT / "scripts/qwen38_tau_context.py") in simulator["inputs"]
    assert simulator["receipt_contract"]["sequence"] == {
        "calls_requested": 48,
        "calls_completed": 51,
        "terminal_probes_requested": 3,
        "terminal_probes_completed": 3,
        "terminal_outcome": "user_stop",
    }
    for check in plan["checks"][2:]:
        command = check["command"]
        selected = [command[index + 1] for index, value in enumerate(command) if value == "--gpu"]
        assert selected == [GPU_A, GPU_B]


def test_pair_availability_requires_the_per_rank_floor() -> None:
    """The floor is the profile's per-device reservation, not a shard-fit figure:
    a card with only enough room for half the weights cannot host a rank that
    grows to the device ceiling."""
    from matric_eval.studies.gpu import A100_TP2_PROFILE

    floor = A100_TP2_PROFILE.minimum_memory_mib_per_device
    available = _runner_namespace()["_pair_is_available"]
    inventory = [
        {"uuid": GPU_A, "free_mib": floor},
        {"uuid": GPU_B, "free_mib": floor},
    ]

    assert available(inventory, (GPU_A, GPU_B), set()) is True
    inventory[1]["free_mib"] = floor - 1
    assert available(inventory, (GPU_A, GPU_B), set()) is False


def test_pair_availability_rejects_active_compute_processes() -> None:
    namespace = _runner_namespace()
    available = namespace["_pair_is_available"]
    parse = namespace["_compute_process_gpu_uuids"]
    inventory = [
        {"uuid": GPU_A, "free_mib": 75_000},
        {"uuid": GPU_B, "free_mib": 75_000},
    ]

    active = parse(f"{GPU_A}, 1234\n")
    assert active == {GPU_A}
    assert available(inventory, (GPU_A, GPU_B), active) is False


def test_compute_process_parser_fails_closed_on_malformed_output() -> None:
    parse = _runner_namespace()["_compute_process_gpu_uuids"]

    try:
        parse(f"{GPU_A}\n")
    except RuntimeError as error:
        assert "malformed compute-process row" in str(error)
    else:
        raise AssertionError("malformed compute-process evidence must fail closed")


def test_runtime_python_accepts_executable_venv_symlink(tmp_path: Path) -> None:
    require_executable = _runner_namespace()["_require_resolved_executable"]
    target = tmp_path / "python3.11"
    target.write_text("#!/bin/sh\n", encoding="utf-8")
    target.chmod(0o755)
    venv_python = tmp_path / "python"
    venv_python.symlink_to(target)

    assert require_executable(venv_python) == target

    target.chmod(0o644)
    assert not os.access(target, os.X_OK)
    try:
        require_executable(venv_python)
    except RuntimeError as error:
        assert str(venv_python) in str(error)
    else:
        raise AssertionError("runtime interpreter must be executable")


@pytest.mark.parametrize(
    "mutation",
    [
        {"Driver": "other"},
        {"DeviceIDs": [GPU_B, GPU_A]},
        {"DeviceIDs": [GPU_A]},
        {"DeviceIDs": [GPU_A, GPU_B, "GPU-extra"]},
        {"Count": -1},
        {"Count": 2},
        {"Count": False},
        {"Count": "0"},
        {"Capabilities": []},
        {"Capabilities": [["gpu"], ["other"]]},
        {"Options": {"unrecognized": "value"}},
    ],
)
def test_target_preflight_rejects_widened_or_ambiguous_device_requests(
    tmp_path, monkeypatch, mutation
):
    check = runpy.run_path(str(CHECKER))["_check_target"]
    request = {
        "Driver": "",
        "Count": 0,
        "DeviceIDs": [GPU_A, GPU_B],
        "Capabilities": [["gpu"]],
        "Options": {},
    }
    request.update(mutation)
    _reject_device_requests(check, tmp_path, monkeypatch, [request])


@pytest.mark.parametrize("requests", [None, [], [None], [{}, {}], "invalid"])
def test_target_preflight_rejects_missing_or_multiple_requests(tmp_path, monkeypatch, requests):
    check = runpy.run_path(str(CHECKER))["_check_target"]
    _reject_device_requests(check, tmp_path, monkeypatch, requests)


def _reject_device_requests(check, tmp_path, monkeypatch, requests):
    (tmp_path / "record.json").write_text(
        json.dumps({"gpu_uuids": [GPU_A, GPU_B], "container": "owned", "resource_id": "resource"})
    )

    class FakeDocker:
        def __init__(self, host):
            pass

        def inspect(self, container):
            return {
                "Id": "owned-id",
                "State": {"Running": True},
                "Config": {"Labels": {"matric.resource": "resource"}},
                "HostConfig": {"DeviceRequests": requests},
            }

        def cuda(self):
            raise AssertionError("invalid selection must fail before CUDA inspection")

    monkeypatch.setitem(check.__globals__, "Docker", FakeDocker)
    with pytest.raises(RuntimeError, match="exact ordered two-GPU selector"):
        check(SimpleNamespace(resource_directory=tmp_path, gpu=[GPU_A, GPU_B]), None)
