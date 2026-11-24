"""Whole render graphs participate in admission, including transition buffers."""
from copy import deepcopy
from dataclasses import replace

import pytest

from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.vme_ffmpeg_compiler import compile_vme_ffmpeg_plan
from agent_rocko.vme_production import build_vme_production_project
from tests.foundation.test_global_resource_broker import _request
from tests.foundation.test_vme_ffmpeg_compiler import _compiler_inputs, _production
from tests.foundation.test_vme_render_runtime import _text_render_runtime, _wait_terminal


def _story(tmp_path, *, duration=16, transition="smoothleft", threads=0):
    spec = _production(ProductArtifactStore(tmp_path / "artifacts"), transition)
    first = spec["shots"][0]
    spec["shots"] = [
        {**deepcopy(first), "id": f"shot-{i}", "duration": duration,
         "transition": "cut" if i == 0 else transition, "transition_duration": .8}
        for i in range(3)
    ]
    spec["audio_tracks"] = []
    store = ProductArtifactStore(tmp_path / "artifacts")
    project = build_vme_production_project(store, spec)["project"]
    project["output"]["threads"] = threads
    paths, probes = _compiler_inputs(project, tmp_path)
    # The observed story uses small images; output buffering still dominates.
    probes = {k: replace(v, width=512, height=512) for k, v in probes.items()}
    return project, paths, probes


def _compile(project, paths, probes, tmp_path):
    return compile_vme_ffmpeg_plan(project, source_paths=paths, probes=probes,
                                   output_path=tmp_path / "result.mp4")


@pytest.mark.parametrize("threads", [0, 1, 3])
def test_all_decoder_and_filter_pools_use_the_explicit_cpu_budget(tmp_path, threads):
    project, paths, probes = _story(tmp_path, threads=threads)
    plan = _compile(project, paths, probes, tmp_path)
    expected = str(threads or 1)
    args = plan.arguments
    for flag in ("-filter_threads", "-filter_complex_threads"):
        assert args[args.index(flag) + 1] == expected
    previous = 0
    for index, arg in enumerate(args):
        if arg == "-i":
            segment = args[previous:index]
            assert segment[segment.index("-threads") + 1] == expected
            previous = index + 2
    tail = args[previous:]
    assert tail[tail.index("-threads") + 1] == expected


def test_transition_prefixes_and_source_resolution_affect_reservation(tmp_path):
    project, paths, probes = _story(tmp_path)
    plan = _compile(project, paths, probes, tmp_path)
    # Regression: this actual class of 48s render reached 2.8GiB on a 512MiB claim.
    assert plan.estimated_ram_bytes > 3 * 1024**3
    assert plan.public_descriptor()["estimated_ram_bytes"] == plan.estimated_ram_bytes
    large = {k: replace(v, width=4096, height=2160) for k, v in probes.items()}
    assert _compile(project, paths, large, tmp_path).estimated_ram_bytes > plan.estimated_ram_bytes
    faster = deepcopy(project)
    faster["output"]["fps"] = 60
    assert _compile(faster, paths, probes, tmp_path).estimated_ram_bytes > plan.estimated_ram_bytes
    # Removing transitions removes the decoded-prefix fork, not source/encoder costs.
    cut, cut_paths, cut_probes = _story(tmp_path / "cuts", transition="cut")
    assert _compile(cut, cut_paths, cut_probes, tmp_path).estimated_ram_bytes < plan.estimated_ram_bytes / 2


def test_resource_availability_controls_concurrency_and_release(tmp_path):
    project, paths, probes = _story(tmp_path)
    ram = _compile(project, paths, probes, tmp_path).estimated_ram_bytes
    zero = ResourceVector(0, 0, 0, 0, 0, {})
    budget = ResourceBudget(ResourceVector(8000, ram * 2 - 1, 8, 1024**3, 1024**3, {}), zero, zero)
    broker = GlobalResourceBroker(tmp_path / "resources.sqlite3", budget)
    request = _request("render-a", resources=ResourceVector(1000, ram, 1, 0, 0, {}),
                       duration_ns=10**11)
    first = broker.admit(request, now_ns=100)
    second_request = replace(request, request_id="render-b", workload_id="workload-b")
    second = broker.admit(second_request, now_ns=101)
    assert first.receipt is not None and second.receipt is None
    broker.release(lease_id=first.receipt.lease_id, fencing_token=first.receipt.fencing_token,
                   owner_instance_id=request.owner_instance_id, operation_id=request.operation_id,
                   now_ns=102, reason="render-completed")
    assert broker.admit(second_request, now_ns=103).receipt is not None


def test_render_runtime_uses_the_compiled_estimate_not_the_old_flat_default(tmp_path):
    runtime, _, saved = _text_render_runtime(tmp_path, owner_instance_id="memory-test")
    try:
        runtime.render({"kind": "named", "name": "Title"}, expected_revision=saved["revision"],
                       operation_id="memory-render", idempotency_key="memory-idempotency",
                       owner_id="vme-owner", expected_change_token=None)
        result = _wait_terminal(runtime, "memory-render")
        assert result["state"] == "completed"
        descriptor = result["plan_descriptor"]
        render_request = next(r for r in runtime.process_runner.requests if r.requested.cpu_millicores == 1000)
        assert render_request.requested.ram_bytes == descriptor["estimated_ram_bytes"] > 512 * 1024**2
        assert descriptor["estimated_ram_bytes"] < 1024**3  # tiny text job is not charged for a long story
    finally:
        assert runtime.shutdown()["clean"]
