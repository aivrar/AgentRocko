import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import workspace_commands as commands
from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.workspace_experiment_application_services import (
    build_workspace_experiment_application_service_bindings,
)
from agent_rocko.workspace_experiments import WorkspaceExperimentConflict
from agent_rocko.workspace_session_release import release_session_workspace
from .test_workspace_session_release import _fork_fixture, archive
from .test_conversation_branches import invoke


class NativeFixture:
    def __init__(self, root):
        self.log_root = root / "native-fixture"
        self.log_root.mkdir()
        self.calls = []
        self.returncode = 0
        self.before_result = lambda: None

    def run(self, request, argv, **kwargs):
        self.calls.append((request, argv, kwargs))
        self.before_result()
        value = {
            "schema_version": 1,
            "outcome": "completed",
            "returncode": self.returncode,
            "log_tail": "fixture output",
        }
        raw = json.dumps(value).encode()
        path = self.log_root / f"{len(self.calls)}.log"
        path.write_bytes(raw)
        return SimpleNamespace(
            status="completed",
            log_path=str(path),
            log_bytes=len(raw),
            log_sha256=hashlib.sha256(raw).hexdigest(),
        )


def fixture(tmp_path, monkeypatch):
    fabric, registry, context, payload = _fork_fixture(tmp_path)
    payload["capability_ids"] = ["history.read", "workspaces.manage"]
    invoke(registry, context, payload)
    native = NativeFixture(tmp_path)
    monkeypatch.setattr(commands, "sandbox_available", lambda runner: True)
    services = build_application_service_registry(
        build_workspace_experiment_application_service_bindings(
            fabric.workspace_experiments, fabric=fabric, native_runner=native
        )
    )
    context = ApplicationServiceContext(
        "command",
        ApplicationPrincipal.internal("user", ("workspaces:read", "workspaces:manage")),
    )
    return fabric, native, services, context


def run(services, context, ident="run", **changes):
    payload = {
        "action": "experiment_run",
        "experiment_id": "project-copy",
        "run_id": ident,
        "runtime": "python",
        "arguments": ["-m", "unittest", "discover"],
        "timeout_seconds": 5,
    }
    return services.invoke("workspaces.manage", context, {**payload, **changes})


def test_owned_command_retry_history_and_exact_removal(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    result = run(services, context)
    assert result.ok, result
    value = result.result
    assert (
        value["state"] == "completed"
        and value["returncode"] == 0
        and value["source_modified"] is False
    )
    assert run(services, context).result["replayed"] and len(native.calls) == 1
    collision = run(services, context, arguments=["another.py"])
    assert collision.status == 409
    assert "globally unique run_id" in collision.error_message
    assert "No process was started" in collision.error_message
    assert len(native.calls) == 1
    history = services.invoke(
        "workspaces.read",
        context,
        {"action": "experiment_runs", "experiment_id": "project-copy"},
    )
    assert history.ok and history.result["runs"][0]["run_id"] == "run"
    assert history.result["runs"][0]["record_sha256"] == value["record_sha256"]
    remove = {
        "action": "experiment_run_remove",
        "experiment_id": "project-copy",
        "run_id": "run",
        "record_sha256": "0" * 64,
    }
    assert services.invoke("workspaces.manage", context, remove).status == 409
    assert len(list(native.log_root.iterdir())) == 1
    assert services.invoke(
        "workspaces.manage",
        context,
        {**remove, "record_sha256": value["record_sha256"]},
    ).ok
    assert not list(native.log_root.iterdir())
    assert fabric.capsule_workspace_root("branch").is_dir()


def test_an_unknown_run_names_the_runs_the_copy_has(tmp_path, monkeypatch):
    # G7 (Source148): "'Workspace run was not found'" came back quoted and said nothing about which run to use.
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    request = {"action": "experiment_run_result", "experiment_id": "project-copy", "run_id": "other"}
    empty = services.invoke("workspaces.read", context, request)
    assert empty.status == 404 and empty.error_message.endswith("; it has no runs yet")
    assert run(services, context).ok
    missing = services.invoke("workspaces.read", context, request)
    assert missing.status == 404
    assert missing.error_message == ("Workspace run other was not found for experiment project-copy. Use a run_id "
                                     "this copy returned for a test run; its newest runs: run")


def test_failed_command_and_interrupted_history_do_not_claim_success_or_rerun(
    tmp_path, monkeypatch
):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    native.returncode = 3
    result = run(services, context).result
    assert result["state"] == "failed" and result["returncode"] == 3
    connection = fabric.workspace_experiments._connect()
    try:
        connection.execute(
            "UPDATE workspace_command_runs SET result_json=NULL WHERE run_id=?",
            ("run",),
        )
    finally:
        connection.close()
    with commands._execution(fabric, "project-copy", "another-run"):
        result = commands.command_result(
            fabric.workspace_experiments,
            fabric,
            "project-copy",
            "run",
            principal_id="user",
        )
        assert result["state"] == "interrupted"
    assert (
        run(services, context).result["state"] == "interrupted"
        and len(native.calls) == 1
    )


def test_running_command_excludes_release_and_other_commands(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)

    def while_running():
        assert run(services, context, ident="overlap").status == 409
        archive(fabric, "branch")
        with pytest.raises(WorkspaceExperimentConflict, match="still active"):
            release_session_workspace(
                fabric.workspace_experiments,
                fabric,
                "project-copy",
                principal_id="user",
            )
        status = commands.command_result(
            fabric.workspace_experiments,
            fabric,
            "project-copy",
            "run",
            principal_id="user",
        )
        assert status["state"] == "running"

    native.before_result = while_running
    result = run(services, context)
    assert result.ok and result.result["state"] == "completed", result
    assert run(services, context, ident="after-archive").status == 409


def test_fork_model_can_run_copy_but_cannot_capture_product_source(
    tmp_path, monkeypatch
):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    context = ApplicationServiceContext(
        "capsule-run",
        ApplicationPrincipal.internal(
            "capsule/branch", ("workspaces:read", "workspaces:manage")
        ),
    )
    capsule = fabric._retained_capsule("branch")
    assert "workspaces.manage" in fabric.workspace_capability_ids(capsule)
    assert (
        services.invoke(
            "workspaces.manage",
            context,
            {"action": "checkpoint_capture", "selected_paths": ["pyproject.toml"]},
        ).status
        == 403
    )
    result = run(services, context)
    assert result.ok, result
    command = native.calls[0][1]
    assert Path(
        command[command.index("--workspace") + 1]
    ) == fabric.capsule_workspace_root("branch")


def test_corrupt_worker_output_retains_owned_log_for_explicit_cleanup(
    tmp_path, monkeypatch
):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    original = native.run

    def corrupt(*args, **kwargs):
        receipt = original(*args, **kwargs)
        raw = b"not a structured receipt"
        Path(receipt.log_path).write_bytes(raw)
        receipt.log_bytes = len(raw)
        receipt.log_sha256 = hashlib.sha256(raw).hexdigest()
        return receipt

    native.run = corrupt
    result = run(services, context).result
    assert result["state"] == "failed"
    assert commands.remove_command(
        fabric.workspace_experiments,
        fabric,
        native,
        "project-copy",
        "run",
        principal_id="user",
        record_sha256=result["record_sha256"],
    )["removed"]
    assert not list(native.log_root.iterdir())
