"""Keep cached sampling useful without retaining duplicate private save files."""

import copy
import hashlib
from types import SimpleNamespace

import pytest

from agent_rocko.comfy_output_ownership import bind_output_names, output_prefix
from agent_rocko.comfy_private_supervisor import ComfySupervisorDirectory, ComfySupervisorError
from agent_rocko.comfy_workflow_runtime import ComfyWorkflowRuntime

from .test_comfy_api import PNG, WORKFLOW, _server
from .test_comfy_workflow_runtime import _MemoryInputStaging, _runtime


def test_save_identity_changes_per_operation_without_changing_sampler_or_unknown_nodes():
    original = copy.deepcopy(WORKFLOW)
    original["custom"] = {"class_type": "CustomSave", "inputs": {"filename_prefix": "mine"}}
    original["linked"] = {"class_type": "SaveImage", "inputs": {"filename_prefix": ["1", 0]}}
    first, second = copy.deepcopy(original), copy.deepcopy(original)
    assert bind_output_names(first, "first") == ["2"]
    assert bind_output_names(second, "second") == ["2"]
    assert first["2"] != second["2"]
    assert first["1"] == second["1"] == original["1"]
    assert first["custom"] == original["custom"] and first["linked"] == original["linked"]
    assert bind_output_names(first, "first") == ["2"]
    assert first["2"]["inputs"]["filename_prefix"] == output_prefix("first", "2")


def _output(operation="owned"):
    folder, prefix = output_prefix(operation, "2").split("/")
    return {"descriptor": {"node_id": "2", "storage_type": "output", "output_kind": "image",
                           "filename": prefix + "_00001_.png", "subfolder": folder},
            "size_bytes": len(PNG), "sha256": hashlib.sha256(PNG).hexdigest()}


@pytest.mark.parametrize("case", ["success", "changed", "foreign", "symlink"])
def test_cleanup_is_exact_and_replayable_and_preserves_unowned_files(tmp_path, case):
    directory = object.__new__(ComfySupervisorDirectory)
    directory.state_root = tmp_path / "state"
    directory._load_configuration = lambda _: SimpleNamespace(instance_id="fixture")
    output = _output()
    folder = directory.state_root / "fixture" / "output" / output["descriptor"]["subfolder"]
    folder.mkdir(parents=True)
    target = folder / output["descriptor"]["filename"]
    target.write_bytes(PNG)
    other = folder / "unrecognized.png"
    other.write_bytes(PNG)
    if case == "changed":
        target.write_bytes(b"x" * len(PNG))
    elif case == "foreign":
        output["descriptor"]["node_id"] = "different"
    elif case == "symlink":
        target.unlink()
        try:
            target.symlink_to(other)
        except OSError:
            pytest.skip("host cannot create symlinks")
    kwargs = dict(instance_id="comfyui.fixture", generation=7, operation_id="owned",
                  owned_nodes=["2"], outputs=[output])
    if case == "success":
        directory.cleanup_outputs(**kwargs)
        directory.cleanup_outputs(**kwargs)
        assert not target.exists()
    else:
        with pytest.raises(ComfySupervisorError):
            directory.cleanup_outputs(**kwargs)
        assert target.exists()
    assert other.read_bytes() == PNG


def test_completion_commit_precedes_cleanup_and_restart_recovers_without_generation(tmp_path, monkeypatch):
    staging = _MemoryInputStaging()
    cleanups = []
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port, input_staging=staging)

        def cleanup(**kwargs):
            assert runtime.operation_store.load("owned").document["state"] == "completed"
            cleanups.append(kwargs)
            if len(cleanups) == 1:
                raise OSError("cleanup temporarily unavailable")
        staging.cleanup_outputs = cleanup
        client = runtime.client_factory(runtime.instances.instance)
        catalog = client.object_info()
        catalog["SaveImage"]["input"]["required"]["filename_prefix"] = ["STRING", {}]
        monkeypatch.setattr(client, "object_info", lambda: catalog)
        runtime.client_factory = lambda _: client
        state.expected_prompt = copy.deepcopy(WORKFLOW)
        bind_output_names(state.expected_prompt, "owned")
        runtime.submit(WORKFLOW, operation_id="owned", owner_id="operator-one", idempotency_key="owned")
        output = _output()
        descriptor = output["descriptor"]
        state.history["prompt-runtime"] = {"status": {"completed": True}, "outputs": {
            "2": {"images": [{"filename": descriptor["filename"],
                              "subfolder": descriptor["subfolder"], "type": "output"}]}}}
        save = runtime.operation_store.save

        def unavailable(*args, **kwargs):
            if kwargs.get("command_id", "").startswith("comfy-complete-"):
                raise OSError("commit unavailable")
            return save(*args, **kwargs)
        monkeypatch.setattr(runtime.operation_store, "save", unavailable)
        with pytest.raises(OSError, match="commit unavailable"):
            runtime.refresh("owned")
        assert not cleanups
        monkeypatch.setattr(runtime.operation_store, "save", save)
        with pytest.raises(OSError, match="cleanup temporarily unavailable"):
            runtime.refresh("owned")
        restarted = ComfyWorkflowRuntime(runtime.operation_store, runtime.artifact_store,
                                        runtime.instances, input_staging=staging)
        result = restarted.operation("owned")
        assert result.state == "completed"
        assert result.final_receipt["private_output_copies"] == "released"
        assert len(cleanups) == 2 and state.prompt_count == 1
        assert runtime.artifact_store.resolve_verified_path(result.final_receipt["artifact_ids"][0])[1].read_bytes() == PNG
