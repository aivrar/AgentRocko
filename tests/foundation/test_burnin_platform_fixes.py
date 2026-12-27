"""Focused regression tests for the 5 burn-in platform fixes.

Covers:
1. Multi-worker own-tools review on a shared workspace experiment_id (and fail-closed on split experiments).
2. Serialized + bounded-backoff concurrent chat mailbox setup (zero 409 conflicts under simultaneous bursts).
3. First-class offline `node` runtime validation, schema gating (discovery 144 vs <=143), test-stage path rules,
   and real Linux bubblewrap execution when Node is installed.
4. Upfront `project_task` schema guidance at discovery 144 while preserving <=143 byte-identically.
5. Raised `MAX_ACTIVE_WORKFLOWS` (= 8), `AR_MAX_ACTIVE_WORKFLOWS` override clamping, and raised UI burst headroom
   (`FirstPartyUiLimits.max_concurrent_requests == 16`).
"""
from __future__ import annotations

from pathlib import Path
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agent_rocko.cli_job_fabric import shared_edit_experiment_id
from agent_rocko.conversation_branches import CONVERSATION_CREATE_SCHEMA, CONVERSATION_CREATE_SCHEMA_V143
from agent_rocko.first_party_ui import FirstPartyUiLimits
from agent_rocko.javascript_runtime import NODE_ROOT
from agent_rocko.orchestration_workflow_runtime import (
    DEFAULT_ACTIVE_WORKFLOWS,
    MAX_ACTIVE_WORKFLOWS,
    MAX_ACTIVE_WORKFLOWS_ENV,
    workflow_max_active,
)
from agent_rocko.orchestrator_chat_lifecycle import (
    MAX_CHAT_MAILBOX_CONFLICT_ATTEMPTS,
    prepare_chat_mailbox,
)
from agent_rocko.durable_agent_graph import DurableAgentGraphConflict
from agent_rocko.self_build_behavioral_qualification import qualify
from agent_rocko.start_change import START_CHANGE_SCHEMA_V15, START_CHANGE_SCHEMA_V16
from agent_rocko.task_workspace_authorization import validate_workspace_task
from agent_rocko.workflow_test_stage import generate_programs, runs_kept_test, validate_test_stage
from agent_rocko.workspace_task_tools import NODE_RUNTIME_DISCOVERY, workspace_task_request


# --- 1. Multi-worker own-tools review shared experiment resolution ---


def test_shared_edit_experiment_id_resolves_single_and_multi_worker_same_copy():
    authority = Mock()
    authority.assignment_context.side_effect = lambda cid, _req: {
        "worker-a": {"options": {"experiment_id": "exp-shared-1"}},
        "worker-b": {"options": {"experiment_id": "exp-shared-1"}},
        "worker-c": {"options": {"experiment_id": "exp-other-2"}},
        "worker-none": None,
    }[cid]
    specs = {
        "w1": {"capsule_id": "worker-a"},
        "w2": {"capsule_id": "worker-b"},
        "w3": {"capsule_id": "worker-c"},
        "w4": {"capsule_id": "worker-none"},
    }
    # Single worker works as before.
    assert shared_edit_experiment_id(authority, ["w1"], specs, {"req": 1}) == "exp-shared-1"
    # Multi-worker sharing the same experiment copy resolves cleanly.
    assert shared_edit_experiment_id(authority, ["w1", "w2"], specs, {"req": 1}) == "exp-shared-1"
    # Multi-worker spanning DIFFERENT experiment copies fails closed to None.
    assert shared_edit_experiment_id(authority, ["w1", "w3"], specs, {"req": 1}) is None
    # Any dependency missing an assignment fails closed to None.
    assert shared_edit_experiment_id(authority, ["w1", "w4"], specs, {"req": 1}) is None
    # Empty deps or missing authority fails closed to None.
    assert shared_edit_experiment_id(authority, [], specs, {"req": 1}) is None
    assert shared_edit_experiment_id(None, ["w1"], specs, {"req": 1}) is None


# --- 2. Concurrent chat mailbox setup serialization & conflict resilience ---


def test_prepare_chat_mailbox_serializes_concurrent_first_turns_without_conflict():
    """Eight simultaneous first-turn mailbox setups must not race each other's graph revision."""
    revision = [10]
    in_critical = [0]
    overlaps = [0]
    guard = threading.Lock()

    def once(*, capsule, request_id, prompt):
        with guard:
            in_critical[0] += 1
            if in_critical[0] > 1:
                overlaps[0] += 1
            seen = revision[0]
        time.sleep(0.004)
        with guard:
            if revision[0] != seen:
                in_critical[0] -= 1
                raise DurableAgentGraphConflict("graph revision mismatch")
            revision[0] += 2
            in_critical[0] -= 1
        return f"chat-{request_id}", f"tok-{capsule.capsule_id}"

    fabric = SimpleNamespace(_prepare_chat_mailbox_once=once, agent_graph=Mock())
    barrier = threading.Barrier(8)
    results = []
    errors = []

    def worker(idx: int):
        try:
            barrier.wait(timeout=5)
            res = prepare_chat_mailbox(
                fabric,
                capsule=SimpleNamespace(capsule_id=f"cap-{idx}"),
                request_id=f"req-{idx}",
                prompt="hello",
            )
            results.append(res)
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert not errors, errors
    assert len(results) == 8
    assert overlaps[0] == 0


def test_prepare_chat_mailbox_recovers_after_external_graph_conflicts(monkeypatch):
    monkeypatch.setattr("agent_rocko.orchestrator_chat_lifecycle.time.sleep", lambda _s: None)
    calls = [0]

    def once(*, capsule, request_id, prompt):
        calls[0] += 1
        if calls[0] <= 6:
            raise DurableAgentGraphConflict("graph revision mismatch")
        return ("chat-ok", "tok-ok")

    fabric = SimpleNamespace(_prepare_chat_mailbox_once=once, agent_graph=Mock())
    assert prepare_chat_mailbox(
        fabric,
        capsule=SimpleNamespace(capsule_id="cap-1"),
        request_id="req-1",
        prompt="hi",
    ) == ("chat-ok", "tok-ok")
    assert calls[0] == 7
    assert MAX_CHAT_MAILBOX_CONFLICT_ATTEMPTS >= 10


# --- 3 & 4. First-class Node runtime + discovery 144 schema gating ---


def test_node_runtime_validation_and_discovery_144_gating():
    grant = dict(
        experiment_id="copy-1",
        editable_paths=["src/game.js", "tests/game.test.mjs"],
        commands=[dict(runtime="node", arguments=["--test", "tests/game.test.mjs"], timeout_seconds=120)],
        max_writes=16,
        max_runs=8,
    )
    validated = validate_workspace_task(grant)
    assert validated["commands"][0]["runtime"] == "node"

    # Host test stage accepts node test_command cleanly.
    validate_test_stage({
        "workload_id": "test-js",
        "capsule_id": "w1",
        "role": "worker",
        "routing_phase": "operation.workspace-edit.worker",
        "prompt": "run node tests",
        "depends_on": ["build"],
        "max_output_tokens": 1,
        "test_command": dict(runtime="node", arguments=["--test", "tests/game.test.mjs"], timeout_seconds=60),
    })

    # generate_programs & runs_kept_test understand Node flags, inline eval, and JS test directories.
    assert generate_programs({"runtime": "node", "arguments": ["--test", "tests/game.test.mjs"]}) == {"tests/game.test.mjs"}
    assert generate_programs({"runtime": "node", "arguments": ["-r", "hooks.cjs", "scripts/build.mjs"]}) == {"scripts/build.mjs"}
    assert generate_programs({"runtime": "node", "arguments": ["-e", "console.log('tests/game.test.mjs')"]}) == set()
    assert generate_programs({"runtime": "node", "arguments": ["--eval", "console.log('x')"]}) == set()
    assert runs_kept_test(
        {"runtime": "node", "arguments": ["--test", "tests/game.test.mjs"]},
        {"tests/game.test.mjs"},
    )
    assert runs_kept_test(
        {"runtime": "node", "arguments": ["--test", "tests"]},
        {"tests/game.test.mjs"},
    )
    assert not runs_kept_test(
        {"runtime": "node", "arguments": ["--test", "tests"]},
        {"tests/helper.mjs"},
    )

    # Discovery 144 exposes node everywhere while <= 143 stays byte-identical.
    r144 = workspace_task_request("application.workspaces.run_tests", discovery_version=NODE_RUNTIME_DISCOVERY)
    r143 = workspace_task_request("application.workspaces.run_tests", discovery_version=NODE_RUNTIME_DISCOVERY - 1)
    assert r144["schema"]["properties"]["runtime"]["enum"] == ["python", "bash", "node"]
    assert r143["schema"]["properties"]["runtime"]["enum"] == ["python", "bash"]

    c144 = CONVERSATION_CREATE_SCHEMA["properties"]["project_task"]
    c143 = CONVERSATION_CREATE_SCHEMA_V143["properties"]["project_task"]
    assert c144["properties"]["commands"]["items"]["properties"]["runtime"]["enum"] == ["python", "bash", "node"]
    assert c143["properties"]["commands"]["items"]["properties"]["runtime"]["enum"] == ["python", "bash"]
    assert "upfront" in c144["description"]
    assert "upfront" not in c143["description"]

    assert START_CHANGE_SCHEMA_V16["properties"]["test_command"]["properties"]["runtime"]["enum"] == ["python", "bash", "node"]
    assert START_CHANGE_SCHEMA_V16["properties"]["generate"]["properties"]["runtime"]["enum"] == ["python", "bash", "node"]
    assert START_CHANGE_SCHEMA_V15["properties"]["test_command"]["properties"]["runtime"]["enum"] == ["python", "bash"]


@pytest.mark.skipif(not Path(NODE_ROOT, "node").exists(), reason="needs the installed Node sandbox runtime")
def test_node_runtime_executes_directly_in_offline_sandbox(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "check.mjs").write_text("console.log('NODE_SANDBOX_OK:' + process.version);\n", encoding="utf-8")
    result = qualify(project, workspace_command=["node", "check.mjs"])
    assert result["outcome"] == "completed", result
    assert result["returncode"] == 0, result
    assert "NODE_SANDBOX_OK:v24.21.0" in result["log_tail"], result


# --- 5. Raised workflow concurrency cap & UI burst ceiling ---


def test_workflow_max_active_ceiling_and_env_override(monkeypatch):
    assert MAX_ACTIVE_WORKFLOWS == 8
    monkeypatch.delenv(MAX_ACTIVE_WORKFLOWS_ENV, raising=False)
    assert workflow_max_active(None) == DEFAULT_ACTIVE_WORKFLOWS == 2

    monkeypatch.setenv(MAX_ACTIVE_WORKFLOWS_ENV, "5")
    assert workflow_max_active(None) == 5

    monkeypatch.setenv(MAX_ACTIVE_WORKFLOWS_ENV, "99")
    assert workflow_max_active(None) == MAX_ACTIVE_WORKFLOWS

    monkeypatch.setenv(MAX_ACTIVE_WORKFLOWS_ENV, "0")
    assert workflow_max_active(None) == 1

    monkeypatch.setenv(MAX_ACTIVE_WORKFLOWS_ENV, "not-an-int")
    assert workflow_max_active(None) == DEFAULT_ACTIVE_WORKFLOWS


def test_first_party_ui_limits_default_burst_headroom():
    assert FirstPartyUiLimits().max_concurrent_requests == 16
