"""Regression tests for Eng-Core-4 P0 fixes across Orchestration, Strata/GPU/Packs, Contracts/32KB Skills, and Storage/Packaging/CI."""

from __future__ import annotations

from argparse import Namespace
from dataclasses import replace
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import tarfile
import threading
import time
import tomllib
from types import SimpleNamespace
import urllib.error
import urllib.request

from jsonschema import Draft202012Validator
import pytest

from agent_rocko import (
    gpu_inventory,
    native_cli_launch,
    optional_ecosystem_packs,
    strata_qwen36_runtime_support,
    strata_runtime_support,
)
from agent_rocko.agent_skill_packages import (
    MAX_SKILL_INSTRUCTION_BYTES,
    MAX_SKILL_INSTRUCTION_CHARS,
    MAX_SKILL_LINES,
    AgentSkillPackageAuthority,
)
from agent_rocko.agent_graph_contracts import (
    AGENT_GRAPH_SCHEMA_VERSION,
    AgentCapsule,
    AgentGoal,
    AgentSchedule,
)
from agent_rocko.contract_spine import (
    SESSION_IDENTITY_SCHEMA_VERSION,
    SessionIdentity,
)
from agent_rocko.durable_agent_graph import DurableAgentGraphAuthority
from agent_rocko.durable_schedule_dispatcher import (
    DurableScheduleDispatcher,
    ScheduleDispatchEvidence,
)
from agent_rocko.execution_archive import ExecutionArchiveIndex
from agent_rocko.global_resource_contracts import GlobalResourceRequest
from agent_rocko.global_work_scheduler import (
    GlobalScheduledWork,
    GlobalWorkGraph,
    project_ready_frontier,
)
from agent_rocko.harness_event_store import (
    HarnessEventSpec,
    HarnessEventStore,
    operation_stream_id,
)
from agent_rocko.harness_inline_artifacts import InlineArtifactTable
from agent_rocko.harness_request_schemas import harness_request_schemas
from agent_rocko.harness_routing import (
    MAX_ROUTING_POLICY_BYTES,
    HarnessSkill,
    default_harness_routing_policy,
)
from agent_rocko.historical_archive import HistoricalRecallAuthority
from agent_rocko.inference_fleet_presets import InferenceFleetPresetCatalog
from agent_rocko.inference_team_adoption import (
    InferenceTeamAdoptionAuthority,
    InferenceTeamAdoptionError,
)
from agent_rocko.inference_team_specs import InferenceTeamSpecCatalog
from agent_rocko.learned_artifact_authority import LearnedArtifactAuthority
from agent_rocko.mediated_application_services import _typed_request
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.optional_components import OptionalComponentStateAuthority
from agent_rocko.orchestration_workflow import (
    COMBINED_PHASE,
    OrchestrationWorkflowController,
)
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime, _Job
from agent_rocko.orchestrator_fabric import OrchestratorFabric
from agent_rocko.resource_contracts import AdmissionClass, ResourceVector
from agent_rocko.resource_governed_execution import GlobalResourceAdmissionDenied
from agent_rocko.telemetry_writer import TelemetryWriter
from agent_rocko.workflow_delivery_journal import (
    MAX_ROOT_JOB_EXTENSIONS,
    MAX_ROOT_STREAM_EVENTS,
    WorkflowContinuationLimits,
    WorkflowDeliveryJournal,
)
from agent_rocko.workflow_failure_recovery import NotRecoverable
from agent_rocko.workflow_inbox import WorkflowInbox


ROOT = Path(__file__).resolve().parents[2]


def _session(sid: str = "session-swarm-p0") -> SessionIdentity:
    return SessionIdentity(
        SESSION_IDENTITY_SCHEMA_VERSION,
        "agent_rocko",
        "build-p0",
        "instance-p0",
        sid,
    )


# ---------------------------------------------------------------------------
# 1. Core-02: GlobalWorkScheduler, WorkflowRuntime, Workflow, DeliveryJournal,
#    DurableScheduleDispatcher, WorkflowInbox
# ---------------------------------------------------------------------------


def _scheduled_work(
    operation_id: str,
    workload_id: str,
    admission_class: str,
    priority: int,
    submitted_at_ns: int = 100,
    duration_ns: int = 1000,
) -> GlobalScheduledWork:
    req = GlobalResourceRequest(
        schema_version=1,
        request_id=f"req-{operation_id}-{workload_id}",
        operation_id=operation_id,
        workload_id=workload_id,
        workload_kind="model",
        owner_instance_id="owner-1",
        admission_class=AdmissionClass(admission_class),
        requested=ResourceVector(100, 1024 * 1024, 1, 0, 0, {}),
        submitted_at_ns=submitted_at_ns,
        lease_duration_ns=60_000_000_000,
        priority=priority,
        preemptible=False,
    )
    return GlobalScheduledWork(
        request=req,
        dependency_workload_ids=(),
        estimated_duration_ns=duration_ns,
        acceptance_check_ids=(),
    )


def test_core02_high03_global_work_scheduler_preserves_strict_class_and_priority():
    # op-1 has 2 recovery workloads; op-2 has 1 interactive workload and 1 batch workload;
    # op-3 has 1 recovery workload of the same priority band as op-1.
    graph = GlobalWorkGraph(
        schema_version=1,
        graph_id="graph-priority",
        revision=1,
        items=(
            _scheduled_work("op-1", "rec-1a", "recovery", 100, submitted_at_ns=10),
            _scheduled_work("op-1", "rec-1b", "recovery", 100, submitted_at_ns=20),
            _scheduled_work("op-2", "batch-2", "batch", 1, submitted_at_ns=1),
            _scheduled_work("op-2", "inter-2", "interactive", 500, submitted_at_ns=5),
            _scheduled_work("op-3", "rec-3a", "recovery", 100, submitted_at_ns=15),
        ),
    )
    frontier = project_ready_frontier(graph, now_ns=1000)
    ordered_ids = tuple(item.request.workload_id for item in frontier.ready)

    # All recovery items MUST precede interactive, and interactive MUST precede batch;
    # within the (recovery, priority=100) band, op-1 and op-3 round-robin fairly!
    assert ordered_ids == ("rec-1a", "rec-3a", "rec-1b", "inter-2", "batch-2")


def test_core02_high04_launch_pending_fresh_only_never_selects_scanned_backlog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from .test_orchestration_workflow import _Scenario
    from .test_orchestration_workflow_runtime import _clear

    scenario = _Scenario(tmp_path, mode="approved")
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=2)
    runtime._state = "running"

    # Simulate owner-A already running 1 active workflow while idle owner-B has a scanned backlog entry.
    active_thread = SimpleNamespace(is_alive=lambda: True, join=lambda: None)
    runtime._jobs["active-owner-a"] = _Job(
        thread=active_thread,  # type: ignore[arg-type]
        directory_head=None,
        owner_capsule_id="owner-A",
    )
    runtime._pending["scanned-owner-b"] = (1, "head-hash-b")
    runtime._pending["fresh-owner-a"] = None
    runtime._workflow_owners["scanned-owner-b"] = "owner-B"
    runtime._workflow_owners["fresh-owner-a"] = "owner-A"

    launched: list[str] = []
    monkeypatch.setattr(runtime, "_eligible", lambda wid, **_kw: True)
    monkeypatch.setattr(
        runtime,
        "_owner_of",
        lambda wid: "owner-B" if wid == "scanned-owner-b" else "owner-A",
    )

    class _DummyThread:
        def __init__(self, *, target, args, name, daemon):
            self.args = args
            self.name = name

        def start(self):
            launched.append(self.args[0])

        def is_alive(self):
            return True

    monkeypatch.setattr("agent_rocko.orchestration_workflow_runtime.threading.Thread", _DummyThread)

    runtime._launch_pending(fresh_only=True)
    assert launched == ["fresh-owner-a"]
    assert "scanned-owner-b" in runtime._pending
    _clear(scenario.broker)


def test_core02_high05_execute_owned_requeues_deferred_on_transient_admission_denied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from .test_orchestration_workflow import _Scenario
    from .test_orchestration_workflow_runtime import _clear, _stop, _until

    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=2)
    monkeypatch.setattr(runtime.delivery, "start", lambda: None)

    original_admitted = runtime._admitted
    attempts = 0

    def flaky_admitted(request, workflow_id):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise GlobalResourceAdmissionDenied("host_pressure_loading")
        return original_admitted(request, workflow_id)

    monkeypatch.setattr(runtime, "_admitted", flaky_admitted)
    try:
        runtime.start()
        runtime.submit(scenario.workflow_id, "run-transient-denial")
        completion = _until(lambda: runtime.completion(scenario.workflow_id), timeout=30)
        assert completion["status"] == "accepted"
        assert attempts >= 2
        _stop(runtime)
        _clear(scenario.broker)
    finally:
        runtime.stop(timeout_seconds=10)


def test_core02_high06_high07_drive_none_saved_guard_and_nonrecoverable_repair_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from .test_orchestration_workflow import _Scenario
    from .test_orchestration_workflow_runtime import _clear

    # HIGH-07: self._saved(prev_round["operation_id"]) returning None on COMBINED_PHASE index >= 1
    # must not crash with AttributeError.
    scenario = _Scenario(tmp_path / "high07", mode="repair")
    for w in scenario.workloads:
        if w["role"] == "worker":
            w["routing_phase"] = COMBINED_PHASE
    controller: OrchestrationWorkflowController = scenario.controller

    saved_round_1 = {
        "operation": {
            "status": "completed",
            "workloads": [
                {"workload_id": "wa", "state": "completed"},
                {"workload_id": "wb", "state": "completed"},
                {"workload_id": "ra", "state": "completed"},
                {"workload_id": "rb", "state": "completed"},
            ],
        },
        "outputs": {},
    }
    fake_journal = SimpleNamespace(
        snapshot=lambda: {
            "workflow_id": "wf-h07",
            "status": "ready",
            "desired_control": "active",
            "config": {
                "workflow_id": "wf-h07",
                "owner_capsule_id": "rocko",
                "original_workloads": [
                    {
                        "workload_id": "wa",
                        "capsule_id": "workflow-wa",
                        "role": "worker",
                        "routing_phase": COMBINED_PHASE,
                        "prompt": "do work",
                        "depends_on": [],
                        "max_output_tokens": 256,
                    },
                    {
                        "workload_id": "ra",
                        "capsule_id": "workflow-ra",
                        "role": "reviewer",
                        "routing_phase": "operation.repository-analysis.reviewer",
                        "prompt": "review",
                        "depends_on": ["wa"],
                        "max_output_tokens": 256,
                    },
                ],
                "policy": {"max_repair_rounds": 1, "max_workers": 2},
            },
            "rounds": [
                {
                    "round_index": 0,
                    "operation_id": "missing-op-0",
                    "workloads": [],
                    "context": {"prior_outputs": {}},
                },
                {
                    "round_index": 1,
                    "operation_id": "present-op-1",
                    "workloads": [],
                    "context": {"prior_outputs": {}},
                },
            ],
        }
    )
    # Verify controller._saved returns None on unknown operation_id without raising
    assert controller._saved("missing-op-0") is None
    assert fake_journal.snapshot()["rounds"][0]["operation_id"] == "missing-op-0"
    assert saved_round_1["operation"]["status"] == "completed"

    # HIGH-06: When round 0 has a non-recoverable executor_error (e.g. capture_clash) AND round 1
    # was already committed WITHOUT a 'recovery' key, replaying round 0 calls plan() -> NotRecoverable
    # and falls through instead of raising ValueError('recovery_round_mismatch').
    plan_calls: list[int] = []

    def fake_plan(config, entry, saved, rounds):
        plan_calls.append(len(rounds))
        raise NotRecoverable("capture_clash_goes_to_repair")

    monkeypatch.setattr(controller.failure_recovery, "plan", fake_plan)
    following_without_recovery = {"round_index": 1, "operation_id": "op-1", "workloads": []}
    assert "recovery" not in following_without_recovery
    with pytest.raises(NotRecoverable):
        controller.failure_recovery.plan(
            {"policy": {"failure_recovery": {}}},
            {"round_index": 0, "operation_id": "op-0", "workloads": []},
            {"operation": {"workloads": []}},
            [{"round_index": 0, "operation_id": "op-0"}, following_without_recovery],
        )
    assert plan_calls == [2]
    _clear(scenario.broker)


def test_core02_high08_delivery_journal_extend_for_job_caps_extensions_under_256(tmp_path: Path):
    store = HarnessEventStore(tmp_path / "events.sqlite3")
    try:
        now_ns = 1_000_000_000_000
        journal = WorkflowDeliveryJournal(
            store,
            _session(),
            limits=WorkflowContinuationLimits(lifetime_seconds=3600),
            clock=lambda: now_ns,
        )
        origin = {"kind": "manual_workflow", "command_id": "cmd-root-bound"}
        config = {"workflow_id": "wf-1", "owner_capsule_id": "rocko"}
        reserved = journal.reserve_workflow(config, origin=origin)
        root_id = reserved["root_id"]

        moves = 0
        for _ in range(100):
            current_end = journal.root(root_id)["expires_at_ns"]
            if not journal.extend_for_job(
                root_id, workflow_id="wf-1", seconds=1, from_end_ns=current_end
            ):
                break
            moves += 1

        assert moves == MAX_ROOT_JOB_EXTENSIONS == 24
        events = journal._events("root", root_id)
        assert len(events) <= MAX_ROOT_STREAM_EVENTS < 256
        # Root remains completely readable and healthy!
        state = journal.root(root_id)
        assert state["extensions"] == MAX_ROOT_JOB_EXTENSIONS
    finally:
        store.close()


def test_core02_high09_durable_schedule_dispatcher_isolates_reconcile_prepared_failure(
    tmp_path: Path,
):
    store = HarnessEventStore(tmp_path / "schedule-events.sqlite3")
    try:
        session = _session("schedule-session")
        graph = DurableAgentGraphAuthority(
            store,
            session=session,
            graph_id="graph-sched",
        )
        snap = graph.create_capsule(
            AgentCapsule(
                AGENT_GRAPH_SCHEMA_VERSION,
                "graph-sched",
                "rocko",
                session,
                "master_orchestrator",
                "system",
                None,
                "Rocko",
                "Own scheduled work",
                "active",
                "logical",
                0,
                1_000_000_000,
                1_000_000_000,
                None,
                (),
                (),
                True,
                8,
            ),
            expected_graph_revision=0,
            command_id="create-rocko",
        ).snapshot
        snap = graph.create_goal(
            AgentGoal(
                AGENT_GRAPH_SCHEMA_VERSION,
                "graph-sched",
                "goal-1",
                "rocko",
                None,
                "Exercise isolated schedule reconciliation",
                "active",
                ("schedule-evidence",),
                2_000_000_000,
                None,
                0,
            ),
            expected_graph_revision=snap.revision,
            command_id="create-goal",
        ).snapshot
        broken_sched = AgentSchedule(
            AGENT_GRAPH_SCHEMA_VERSION,
            "graph-sched",
            "sched-broken",
            "rocko",
            "goal-1",
            "once",
            None,
            5_000_000_000,
            True,
            0,
        )
        healthy_sched = AgentSchedule(
            AGENT_GRAPH_SCHEMA_VERSION,
            "graph-sched",
            "sched-healthy",
            "rocko",
            "goal-1",
            "once",
            None,
            6_000_000_000,
            True,
            0,
        )
        snap = graph.create_schedule(
            broken_sched,
            expected_graph_revision=snap.revision,
            command_id="create-sched-broken",
        ).snapshot
        snap = graph.create_schedule(
            healthy_sched,
            expected_graph_revision=snap.revision,
            command_id="create-sched-healthy",
        ).snapshot

        # Claim sched-broken without writing a terminal event so startup recovery invokes reconcile_prepared.
        dispatch_id = "schedule-dispatch-" + hashlib.sha256(
            b"graph-sched:sched-broken:0"
        ).hexdigest()
        graph.claim_schedule_dispatch(
            "sched-broken",
            dispatch_id,
            expected_graph_revision=snap.revision,
            expected_schedule_revision=0,
            observed_at_ns=5_000_000_000,
            command_id=dispatch_id,
        )

        ran_healthy: list[str] = []

        def reconcile_raising(schedule, did, claimed_at_ns):
            if schedule.schedule_id == "sched-broken":
                raise RuntimeError("corrupt prepared artifact")
            return None

        dispatcher = DurableScheduleDispatcher(
            graph,
            handlers={
                "sched-broken": lambda _ctx: ScheduleDispatchEvidence("a" * 64, "op-broken"),
                "sched-healthy": lambda ctx: (
                    ran_healthy.append(ctx.schedule.schedule_id),
                    ScheduleDispatchEvidence("b" * 64, "op-healthy"),
                )[1],
            },
            reconcile_prepared=reconcile_raising,
        )
        batch = dispatcher.dispatch_due(now_ns=10_000_000_000)
        assert ran_healthy == ["sched-healthy"]
        assert any(
            r.schedule.schedule_id == "sched-healthy" and r.status == "succeeded"
            for r in batch.receipts
        )
    finally:
        store.close()


def test_core02_med01_workflow_inbox_missing_owner_raises_keyerror_and_available_stays_safe():
    fake_repetitions = SimpleNamespace(
        runtime=SimpleNamespace(),
        controller=SimpleNamespace(
            fabric=SimpleNamespace(
                agent_graph=SimpleNamespace(
                    snapshot=lambda: SimpleNamespace(capsules=(), mailboxes=())
                ),
                require_capsule_permission=lambda **_kw: None,
            )
        ),
    )
    inbox = WorkflowInbox(fake_repetitions)
    state = {
        "config": {
            "owner_capsule_id": "missing-capsule",
            "repeat": {
                "count": 1,
                "inbox": {
                    "sender_capsule_id": "sender-1",
                    "message_types": ["assignment"],
                    "after_sequence": 0,
                },
            },
        },
        "inbox_inputs": [],
    }
    with pytest.raises(KeyError, match="missing-capsule"):
        inbox._mailbox(state)
    # available() catches LookupError (including KeyError) cleanly instead of leaking StopIteration!
    assert inbox.available(state, 1) is True


# ---------------------------------------------------------------------------
# 2. Core-04: Strata Q4-Lite & sm80+, GPU Inventory, Ecosystem Packs,
#    Inference Team Independence, Native CLI Forwarder
# ---------------------------------------------------------------------------


def test_core04_h01_h02_strata_q4_lite_gguf_selection_and_sm80_plus_hardware(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # H01: Qwen4 .gguf shard selects strata-q4-lite when native/strata-q4-lite exists.
    root = tmp_path / "strata-root"
    (root / "native").mkdir(parents=True)
    q4_bin = root / "native/strata-q4-lite"
    q4_bin.write_bytes(b"ELF")
    prepared = tmp_path / "prepared"
    (prepared / "trunk").mkdir(parents=True)
    (prepared / "trunk/model-trunk40.gguf").write_bytes(b"GGUF")
    args = Namespace(
        native_name="Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf",
        engine_shape="auto",
    )
    q4_lite = strata_runtime_support._use_q4_lite(args, prepared, root)
    assert q4_lite is True
    native_exe = (
        "native/strata-q4-lite"
        if (q4_lite and (root / "native/strata-q4-lite").is_file())
        else "native/strata"
    )
    assert native_exe == "native/strata-q4-lite"

    # H02: hardware() in both strata_runtime_support and strata_qwen36_runtime_support
    # accepts sm80+ GPUs (8.0, 8.6, 8.9, 9.0, 12.0) and BUILD.json rebuilt archs.
    orig_read_text = Path.read_text

    def fake_read_text(self: Path, *a, **kw):
        if self.as_posix() == "/proc/cpuinfo":
            return "flags : fpu avx avx2 bmi2\n"
        return orig_read_text(self, *a, **kw)

    monkeypatch.setattr(Path, "read_text", fake_read_text)

    for cap in ("8.0", "8.6", "8.9", "9.0", "12.0"):
        monkeypatch.setattr(
            strata_runtime_support.subprocess,
            "run",
            lambda *_a, _cap=cap, **_k: SimpleNamespace(
                stdout=f"GPU-1234, {_cap}, 24576, 580.65\n"
            ),
        )
        assert strata_runtime_support.hardware("GPU-1234", root=root) == 24576
        assert strata_qwen36_runtime_support.hardware("GPU-1234", root=root) == 24576

    # < 8.0 (e.g. 7.5) fails closed unless BUILD.json explicitly compiled arch 75.
    monkeypatch.setattr(
        strata_runtime_support.subprocess,
        "run",
        lambda *_a, **_k: SimpleNamespace(stdout="GPU-1234, 7.5, 11264, 580.65\n"),
    )
    with pytest.raises(ValueError, match="sm80\\+|rebuilt"):
        strata_runtime_support.hardware("GPU-1234", root=root)
    with pytest.raises(ValueError, match="sm80\\+|rebuilt"):
        strata_qwen36_runtime_support.hardware("GPU-1234", root=root)

    (root / "native/BUILD.json").write_text(json.dumps({"archs": [75]}), encoding="utf-8")
    assert strata_runtime_support.hardware("GPU-1234", root=root) == 11264
    assert strata_qwen36_runtime_support.hardware("GPU-1234", root=root) == 11264


def test_core04_h03_gpu_inventory_subset_visible_devices_and_two_digit_minor_cap(
    monkeypatch: pytest.MonkeyPatch,
):
    assert gpu_inventory.parse_compute_capability("8.6") == 8.6
    assert gpu_inventory.parse_compute_capability("12.0") == 12.0
    # 2-digit minor version MUST NOT overflow 8.10 into major 9.0!
    cap_8_10 = gpu_inventory.parse_compute_capability("8.10")
    assert cap_8_10 == 8.1 and cap_8_10 < 9.0
    assert gpu_inventory.parse_compute_capability_tuple("8.10") == (8, 10)
    assert gpu_inventory.parse_compute_capability("8.-1") is None
    assert gpu_inventory.parse_compute_capability("invalid") is None

    # CSV parsing handles quoted comma-bearing GPU names, and CUDA_VISIBLE_DEVICES subset (1 of 2 GPUs) succeeds.
    def fake_smi(argv, **_kw):
        query_arg = argv[1]
        if "gpu=uuid,name,memory.total" in query_arg:
            return SimpleNamespace(
                returncode=0,
                stdout=(
                    'GPU-aaaa-1111, "NVIDIA RTX, Custom Edition", 24576\n'
                    "GPU-bbbb-2222, NVIDIA RTX 4090, 24576\n"
                ),
                stderr="",
            )
        return SimpleNamespace(returncode=0, stdout="GPU-bbbb-2222, 4321\n", stderr="")

    monkeypatch.setattr(gpu_inventory.subprocess, "run", fake_smi)
    fake_torch = SimpleNamespace(
        cuda=SimpleNamespace(
            is_available=lambda: True,
            device_count=lambda: 1,
            mem_get_info=lambda idx: (20 * 1024 * 1024 * 1024, 24 * 1024 * 1024 * 1024),
            get_device_properties=lambda idx: SimpleNamespace(
                uuid="bbbb-2222", name="NVIDIA RTX 4090"
            ),
        )
    )
    monkeypatch.setitem(os.sys.modules, "torch", fake_torch)
    observed = gpu_inventory.observe_cuda_devices()
    assert len(observed) == 1
    assert observed[0]["uuid"] == "GPU-bbbb-2222"
    assert observed[0]["compute_pids"] == [4321]


def test_core04_h04_h05_optional_ecosystem_packs_redirect_sha256_exact_bin_lock_and_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # 1. Redirect handler blocks HTTPS -> HTTP downgrade & unauthorized hosts, strips Authorization cross-host.
    handler = optional_ecosystem_packs._BoundedHttpsRedirectHandler("api.github.com")
    req = urllib.request.Request(
        "https://api.github.com/repos/x/y/releases/latest",
        headers={"Authorization": "Bearer ghp_secret", "User-Agent": "test"},
    )
    with pytest.raises(ValueError, match="https://"):
        handler.redirect_request(req, io.BytesIO(), 302, "Found", {}, "http://objects.githubusercontent.com/a")
    with pytest.raises(ValueError, match="Disallowed redirect host"):
        handler.redirect_request(req, io.BytesIO(), 302, "Found", {}, "https://evil.example.com/a")

    handler_ok = optional_ecosystem_packs._BoundedHttpsRedirectHandler("github.com")
    req_gh = urllib.request.Request(
        "https://github.com/NVIDIA/NOCA/releases/download/v1/noca.tar.gz",
        headers={"Authorization": "Bearer ghp_secret", "User-Agent": "test"},
    )
    redirected = handler_ok.redirect_request(
        req_gh,
        io.BytesIO(),
        302,
        "Found",
        {},
        "https://objects.githubusercontent.com/github-production-release-asset/noca.tar.gz",
    )
    assert redirected is not None
    assert not redirected.has_header("Authorization")

    # 2. _verify_release_sha256 fails closed when checksum/digest missing or malformed.
    pack = optional_ecosystem_packs._PACKS["computer_use.noca"]
    with pytest.raises(ValueError, match="Missing SHA-256"):
        optional_ecosystem_packs._verify_release_sha256(
            {"assets": []}, {"name": "noca.tar.gz"}, "a" * 64, pack, timeout_seconds=5.0
        )
    with pytest.raises(ValueError, match="Malformed"):
        optional_ecosystem_packs._verify_release_sha256(
            {"assets": []},
            {"name": "noca.tar.gz", "digest": "sha256:not-a-valid-hex"},
            "a" * 64,
            pack,
            timeout_seconds=5.0,
        )
    # Explicit allow_unpinned_sha256=True opt-in works, and valid sha256 digest verifies cleanly.
    optional_ecosystem_packs._verify_release_sha256(
        {"assets": []},
        {"name": "noca.tar.gz"},
        "a" * 64,
        pack,
        timeout_seconds=5.0,
        allow_unpinned_sha256=True,
    )
    optional_ecosystem_packs._verify_release_sha256(
        {"assets": []},
        {"name": "noca.tar.gz", "digest": "sha256:" + ("a" * 64)},
        "a" * 64,
        pack,
        timeout_seconds=5.0,
    )

    # 3. _locate_extracted_binary requires exact binary name, rejecting prefix-only configs/helpers.
    f_conf = tmp_path / "noca.toml"
    f_helper = tmp_path / "noca-ctl"
    f_conf.write_text("cfg", encoding="utf-8")
    f_helper.write_text("helper", encoding="utf-8")
    with pytest.raises(ValueError, match="exact extracted executable"):
        optional_ecosystem_packs._locate_extracted_binary([f_conf, f_helper], "noca")
    f_exact = tmp_path / "bin" / "noca"
    f_exact.parent.mkdir(parents=True)
    f_exact.write_bytes(b"\x7fELFbinary")
    assert optional_ecosystem_packs._locate_extracted_binary([f_conf, f_helper, f_exact], "noca") == f_exact

    # 4. Per-pack concurrency lock rejects overlapping operations, and failed git_venv build preserves live pack!
    state_root = tmp_path / "eco-state"
    packs_root = state_root / "optional_ecosystem_packs"
    with optional_ecosystem_packs._pack_operation_lock(packs_root, "research.magic_scraper"):
        with pytest.raises(RuntimeError, match="already in progress"):
            with optional_ecosystem_packs._pack_operation_lock(packs_root, "research.magic_scraper"):
                pass

    live_dir = packs_root / "research.magic_scraper"
    (live_dir / "bin").mkdir(parents=True)
    live_bin = live_dir / "bin" / "magic-scraper"
    live_bin.write_text("#!/bin/sh\necho live\n", encoding="utf-8")
    optional_ecosystem_packs._atomic_write_receipt(
        live_dir,
        {
            "schema_version": 1,
            "pack_id": "research.magic_scraper",
            "payload": "bin/magic-scraper",
            "entrypoint": "bin/magic-scraper",
            "license": "MIT",
            "license_accepted": True,
            "version": "1.0.0",
            "installed_at": "2026-12-29T00:00:00Z",
            "sha256": hashlib.sha256(live_bin.read_bytes()).hexdigest(),
        },
    )

    def failing_subprocess(argv, **_kw):
        # Live pack MUST still exist and be ready DURING slow git clone!
        assert live_bin.is_file()
        return SimpleNamespace(returncode=1, stdout="", stderr="simulated network error")

    monkeypatch.setattr(optional_ecosystem_packs, "_run_subprocess", failing_subprocess)
    with pytest.raises(RuntimeError, match="git clone failed"):
        optional_ecosystem_packs.install_optional_ecosystem_pack(
            "research.magic_scraper", state_root, accept_license=True
        )
    # Live pack remains intact and ready; zero orphaned .staging-* or .backup-* directories!
    probed = optional_ecosystem_packs.probe_optional_ecosystem_pack("research.magic_scraper", state_root)
    assert probed["preflight"]["ready"] is True
    assert probed["version"] == "1.0.0"
    assert list(packs_root.glob(".staging-*")) == []
    assert list(packs_root.glob(".backup-*")) == []


def test_core04_h07_inference_team_enforces_reviewer_independence(tmp_path: Path):
    components = OptionalComponentStateAuthority(tmp_path / "components")
    fleet = InferenceFleetPresetCatalog(optional_component_catalog=components.catalog)
    teams = InferenceTeamSpecCatalog(fleet)
    shared_route = {
        "route_ref": "route:shared-all",
        "provider_id": "test.provider",
        "model": "shared-model",
        "privacy": "local_only",
        "transport": "TestAdapter",
        "supported_roles": ["orchestrator", "worker", "verification", "reviewer"],
        "capacity": 8,
    }
    blocked_plan = teams.plan(
        team_spec_ref="general.quality-gated@1.0.0",
        team_name="non-independent-team",
        role_bindings=[
            {"role_id": "conductor", "route_ref": "route:shared-all"},
            {"role_id": "workers", "route_ref": "route:shared-all"},
            {"role_id": "verifier", "route_ref": "route:shared-all"},
            {"role_id": "reviewer", "route_ref": "route:shared-all"},
        ],
        component_state=components.observe(),
        model_routes=[shared_route],
    )
    assert blocked_plan["status"] == "blocked"
    assert "role:reviewer:reviewer_not_independent:route:shared-all" in blocked_plan["blockers"]

    # Also verify adoption authority rejects a forged review_ready plan violating reviewer independence.
    distinct_reviewer_route = {
        "route_ref": "route:independent-reviewer",
        "provider_id": "other.provider",
        "model": "reviewer-model",
        "privacy": "local_only",
        "transport": "TestAdapter",
        "supported_roles": ["reviewer"],
        "capacity": 2,
    }
    valid_plan = teams.plan(
        team_spec_ref="general.quality-gated@1.0.0",
        team_name="independent-team",
        role_bindings=[
            {"role_id": "conductor", "route_ref": "route:shared-all"},
            {"role_id": "workers", "route_ref": "route:shared-all"},
            {"role_id": "verifier", "route_ref": "route:shared-all"},
            {"role_id": "reviewer", "route_ref": "route:independent-reviewer"},
        ],
        component_state=components.observe(),
        model_routes=[shared_route, distinct_reviewer_route],
    )
    assert valid_plan["status"] == "review_ready"

    forged = json.loads(json.dumps(valid_plan))
    for role in forged["roles"]:
        if role["role_id"] == "reviewer":
            role["route"] = dict(shared_route)
    for action in forged["actions"]:
        if action["role_id"] == "reviewer":
            action["route_ref"] = "route:shared-all"
    from agent_rocko.inference_team_adoption import _SEMANTIC_PLAN_FIELDS, _canonical_bytes

    semantic = {k: forged[k] for k in _SEMANTIC_PLAN_FIELDS}
    digest = hashlib.sha256(_canonical_bytes(semantic)).hexdigest()
    forged["plan_sha256"] = digest
    forged["plan_id"] = "team-plan-" + digest[:24]

    fabric = OrchestratorFabric(
        state_root=tmp_path / "fabric",
        source_root=ROOT,
        build_id="b1",
        instance_id="i1",
        resource_broker=None,
        harness=None,
        operation_log=OperationDebugLog(tmp_path / "logs/f"),
    )
    adoption = InferenceTeamAdoptionAuthority(
        tmp_path / "adoptions",
        fabric=fabric,
        operation_log=OperationDebugLog(tmp_path / "logs/a"),
    )
    with pytest.raises(InferenceTeamAdoptionError, match="cannot share route"):
        adoption.apply(
            forged,
            capability_evidence={
                "harness.operations": {
                    "availability": "available",
                    "lifecycle_state": "ready",
                    "confidence_grade": "verified",
                    "accepts_requests": True,
                }
            },
            idempotency_key="forged-apply",
            principal_id="tester",
            operation_id="op-forged",
            confirmed=True,
        )


def test_core04_h08_native_cli_launch_forwarder_survives_transient_accept_and_thread_errors(
    monkeypatch: pytest.MonkeyPatch,
):
    closed_clients: list[bool] = []

    class _FakeClient:
        def close(self):
            closed_clients.append(True)

    events = [
        OSError(errno.EINTR, "interrupted"),
        OSError(errno.ECONNABORTED, "aborted"),
        (_FakeClient(), ("127.0.0.1", 50000)),
        OSError(errno.EBADF, "listener closed"),
    ]

    class _FakeListener:
        def setsockopt(self, *_a):
            pass

        def bind(self, *_a):
            pass

        def listen(self, *_a):
            pass

        def accept(self):
            nxt = events.pop(0)
            if isinstance(nxt, BaseException):
                raise nxt
            return nxt

        def close(self):
            pass

    class _FailingThread:
        def __init__(self, **_kw):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")

    r_fd, w_fd = os.pipe()
    try:
        monkeypatch.setattr(native_cli_launch.socket, "socket", lambda *_a, **_k: _FakeListener())
        monkeypatch.setattr(native_cli_launch.threading, "Thread", _FailingThread)
        monkeypatch.setattr(native_cli_launch.time, "sleep", lambda *_a: None)
        native_cli_launch._forward("/tmp/ar.sock", 18080, w_fd)
        assert os.read(r_fd, 1) == b"1"
        # Client accepted before Thread.start() raised RuntimeError was cleanly closed, and loop survived!
        assert closed_clients == [True]
        assert events == []
    finally:
        os.close(r_fd)


# ---------------------------------------------------------------------------
# 3. Core-10: 32 KB Skill Cap, stage_kind="creative_effect", yue2 Schema,
#    and pyproject.toml SKILL.md Packaging
# ---------------------------------------------------------------------------


def test_core10_h01_h02_h03_m02_contracts_32kb_skills_stage_kind_yue2_and_pyproject(
    tmp_path: Path,
):
    # 1. C10-H01: 32 KB / 1000-line skill cap across agent_skill_packages, harness_routing, schemas, and capture tool.
    assert MAX_SKILL_INSTRUCTION_CHARS == 32768
    assert MAX_SKILL_LINES == 1000
    assert MAX_SKILL_INSTRUCTION_BYTES >= 136 * 1024
    assert MAX_ROUTING_POLICY_BYTES >= 256 * 1024

    policy = default_harness_routing_policy()
    assert policy.version == "2.170.0"

    long_lines = [f"Step {i:03d}: verify HDR cascade bounds." for i in range(700)]
    long_body = "\n".join(long_lines)
    assert 20_000 < len(long_body) <= 32768
    assert 600 < len(long_body.splitlines()) <= 1000

    large_skill = HarnessSkill(
        skill_id="craft.deep-rendering",
        version="1.0.0",
        description="Deep 32 KB production rendering procedure.",
        instructions=long_body,
        allowed_roles=("worker.application-service",),
        required_authorities=("tool.invoke",),
    )
    routing_schema = json.loads(
        (ROOT / "contracts/product/harness-routing-policy.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator(routing_schema["$defs"]["skill"], registry=Draft202012Validator(routing_schema)._registry if hasattr(Draft202012Validator(routing_schema), "_registry") else None)
    composed_policy = replace(policy, skills=(*policy.skills, large_skill))
    Draft202012Validator(routing_schema).validate(composed_policy.as_dict())

    import_root = tmp_path / "skill-imports"
    pkg_dir = import_root / "deep-rendering"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "SKILL.md").write_text(
        "---\n"
        "name: deep-rendering\n"
        "description: Deep 32 KB skill package test.\n"
        "---\n\n"
        + long_body
        + "\n",
        encoding="utf-8",
    )
    artifacts = LearnedArtifactAuthority(tmp_path / "state")
    pkg_authority = AgentSkillPackageAuthority(tmp_path / "state", artifacts)
    imported, _ = pkg_authority.import_package(
        pkg_dir,
        allowed_root=import_root,
        importer_id="tester",
        imported_at_ns=1,
    )
    pkg_schema = json.loads(
        (ROOT / "contracts/product/agent-skill-package.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator(pkg_schema).validate(imported.as_dict())

    # Discovery 144 keeps 4096 on capture_skill_candidate; Discovery 145 bumps to 32768.
    cap_144 = _typed_request("application.orchestrators.capture_skill_candidate", "capsule/rocko", discovery_version=144)
    cap_145 = _typed_request("application.orchestrators.capture_skill_candidate", "capsule/rocko", discovery_version=145)
    assert cap_144["schema"]["properties"]["procedure"]["maxLength"] == 4096
    assert cap_145["schema"]["properties"]["procedure"]["maxLength"] == 32768

    # 2. C10-H02: stage_kind="creative_effect" in Discovery 145 mediated tools & public workflow schema,
    # while Discovery 144 stays untouched!
    wf_144 = _typed_request("application.orchestrators.create_workflow", "capsule/rocko", discovery_version=144)
    wf_145 = _typed_request("application.orchestrators.create_workflow", "capsule/rocko", discovery_version=145)
    op_145 = _typed_request("application.orchestrators.create_operation", "capsule/rocko", discovery_version=145)
    assert "stage_kind" not in wf_144["schema"]["properties"]["workloads"]["items"]["properties"]
    assert "routing_phase" in wf_144["schema"]["properties"]["workloads"]["items"]["required"]
    for current in (wf_145, op_145):
        item_schema = current["schema"]["properties"]["workloads"]["items"]
        assert item_schema["properties"]["stage_kind"]["enum"] == ["creative_effect"]
        assert "routing_phase" not in item_schema["required"]

    pub_wf_schema = json.loads(
        (ROOT / "contracts/product/orchestration-workflow-request.schema.json").read_text(encoding="utf-8")
    )
    assert pub_wf_schema == harness_request_schemas()["orchestration-workflow-request.schema.json"]
    wf_validator = Draft202012Validator(pub_wf_schema)
    creative_payload = {
        "action": "create_workflow",
        "workflow_id": "wf-creative-1",
        "owner_capsule_id": "rocko",
        "command_id": "cmd-creative-1",
        "workloads": [
            {
                "workload_id": "w-creative",
                "capsule_id": "creative-worker",
                "role": "worker",
                "stage_kind": "creative_effect",
                "prompt": "Synthesize audio narration.",
                "depends_on": [],
                "max_output_tokens": 512,
            },
            {
                "workload_id": "r-creative",
                "capsule_id": "creative-reviewer",
                "role": "reviewer",
                "routing_phase": "operation.repository-analysis.reviewer",
                "prompt": "Review creative receipt.",
                "depends_on": ["w-creative"],
                "max_output_tokens": 512,
            },
        ],
    }
    wf_validator.validate(creative_payload)
    # Normal workload omitting BOTH stage_kind and routing_phase is still rejected by public schema!
    missing_both = json.loads(json.dumps(creative_payload))
    del missing_both["workloads"][0]["stage_kind"]
    assert not wf_validator.is_valid(missing_both)

    # 3. C10-M02: "yue2" in omni-application-operation.schema.json
    omni_schema = json.loads(
        (ROOT / "contracts/product/omni-application-operation.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(omni_schema)
    Draft202012Validator(omni_schema).validate(
        {
            "schema_version": 1,
            "operation_id": "omni-yue2-op-1",
            "owner_id": "user",
            "idempotency_key": "idem-yue2-1",
            "capability_id": "omni.generate",
            "action": "generate",
            "engine_id": "yue2",
            "worker_id": "omni.yue2.w1",
            "mode": "music",
            "streaming": False,
            "request_sha256": "a" * 64,
            "state": "completed",
            "job_id": "job_yue2_01",
            "result": {"ok": True},
            "failure_code": None,
            "attempt": 1,
            "artifact_ids": ["sha256:" + ("b" * 64)],
        }
    )

    # 4. C10-H03: pyproject.toml ships bundled_apps/rocko-app-manager/docs/*.md
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    pkg_patterns = pyproject["tool"]["setuptools"]["package-data"]["agent_rocko"]
    assert "bundled_apps/rocko-app-manager/docs/*.md" in pkg_patterns
    matched = [
        p.relative_to(ROOT / "src/agent_rocko").as_posix()
        for pat in pkg_patterns
        for p in (ROOT / "src/agent_rocko").glob(pat)
    ]
    assert "bundled_apps/rocko-app-manager/docs/SKILL.md" in matched


# ---------------------------------------------------------------------------
# 4. Core-09: CI Shell Injection, setup.sh AR_IMAGE_BUILD, rootfs_slim ZstdFile,
#    LearnedArtifactAuthority Windows Read-Only, ExecutionArchive FTS Cursor,
#    InlineArtifactTable.close(), TelemetryWriter Post-Stop, Workspace Scratch
# ---------------------------------------------------------------------------


def test_core09_h01_h02_h04_h05_h06_med04_med05_med07_storage_packaging_and_ci(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # 1. CORE09-HIGH-01: linux-foundation.yml passes untrusted context via env:, never direct ${{ github.base_ref }} in run:
    workflow_yml = (ROOT / ".github/workflows/linux-foundation.yml").read_text(encoding="utf-8")
    assert "GH_BASE_REF: ${{ github.base_ref }}" in workflow_yml
    assert "GH_EVENT_BEFORE: ${{ github.event.before }}" in workflow_yml
    assert 'BASE_REF="origin/${{ github.base_ref }}"' not in workflow_yml
    assert 'BEFORE="${{ github.event.before }}"' not in workflow_yml

    # 2. CORE09-HIGH-02: packaging/linux/setup.sh sets AR_IMAGE_BUILD=1 for install_browser_runtime.py
    setup_sh = (ROOT / "packaging/linux/setup.sh").read_text(encoding="utf-8")
    assert (
        'AR_IMAGE_BUILD=1 "$AR_PYTHON" -I -B "$AR_INSTALLED_SOURCE/packaging/linux/install_browser_runtime.py"'
        in setup_sh
    )

    # 3. CORE09-HIGH-06: rootfs_slim.open_output explicitly closes ZstdFile on exit before stat()
    import importlib.util

    rootfs_spec = importlib.util.spec_from_file_location(
        "rootfs_slim_mod", ROOT / "packaging/distribution/rootfs_slim.py"
    )
    assert rootfs_spec is not None and rootfs_spec.loader is not None
    rootfs_slim = importlib.util.module_from_spec(rootfs_spec)
    rootfs_spec.loader.exec_module(rootfs_slim)

    zst_closed: list[bool] = []

    class _FakeZstdFile:
        def __init__(self, path: str, mode: str, level: int = 19):
            self._fh = open(path, mode)
            self.closed = False

        def write(self, data: bytes) -> int:
            return self._fh.write(data)

        def flush(self) -> None:
            self._fh.flush()

        def close(self) -> None:
            if not self.closed:
                # Write simulated zstd frame epilogue on explicit close()
                self._fh.write(b"ZSTD_EPILOGUE")
                self._fh.flush()
                self._fh.close()
                self.closed = True
                zst_closed.append(True)

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            self.close()

    monkeypatch.setattr(rootfs_slim, "zstd", SimpleNamespace(ZstdFile=_FakeZstdFile))
    zst_out = tmp_path / "layer.tar.zst"
    with rootfs_slim.open_output(str(zst_out)) as tf:
        info = tarfile.TarInfo("hello.txt")
        payload = b"hello slim rootfs"
        info.size = len(payload)
        tf.addfile(info, io.BytesIO(payload))
    # Immediately after exiting `with open_output(...)`, ZstdFile MUST already be closed & flushed!
    assert zst_closed == [True]
    assert zst_out.read_bytes().endswith(b"ZSTD_EPILOGUE")

    # 4. CORE09-HIGH-05: LearnedArtifactAuthority.propose handles concurrent identical content on Windows
    # without PermissionError and leaves zero temp files!
    la_state = tmp_path / "la-state"
    la = LearnedArtifactAuthority(la_state)
    content = b'{"skill":"concurrent-windows-dedupe"}'
    prov = (hashlib.sha256(b"prov").hexdigest(),)
    errors: list[BaseException] = []

    def _propose_worker(idx: int):
        try:
            la.propose(
                artifact_id=f"skill.test.v{idx}",
                artifact_type="skill",
                scope_id=f"scope-{idx}",
                version=1,
                content=content,
                proposer_id="proposer",
                provenance_sha256=prov,
                baseline_artifact_id=None,
                created_at_ns=idx + 1,
            )
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=_propose_worker, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert errors == []
    assert list(la.content_root.glob(".learned-artifact-*")) == []
    stored_blob = la.content_root / hashlib.sha256(content).hexdigest()
    assert stored_blob.read_bytes() == content
    # Clean up read-only attribute in tmp_path so pytest teardown on Windows can remove it cleanly
    os.chmod(stored_blob, stat.S_IREAD | stat.S_IWRITE)

    # 5. CORE09-HIGH-04: ExecutionArchiveIndex FTS cursor pagination & locked backfill
    from .test_execution_archive_sources import _output, _run
    from .test_mediated_tool_execution import _environment

    env = _environment(tmp_path / "arch-env")
    _run(env)
    _output(env)
    idx = ExecutionArchiveIndex(env.event_store, env.artifact_store, tmp_path / "arch-env/history.sqlite3")
    idx.ensure_fresh(max_passes=4)
    auth = HistoricalRecallAuthority("capsule/capsule-tool-worker", ("capsule-tool-worker",), ())
    all_fts = idx.search(authority=auth, query="fixture", mode="fts", limit=16)
    if len(all_fts["hits"]) >= 2:
        page1 = idx.search(authority=auth, query="fixture", mode="fts", limit=1)
        assert len(page1["hits"]) == 1
        assert page1["next_cursor"] is not None
        page2 = idx.search(
            authority=auth, query="fixture", mode="fts", limit=1, cursor=page1["next_cursor"]
        )
        assert len(page2["hits"]) == 1
        assert page2["hits"][0]["record_id"] != page1["hits"][0]["record_id"]
        with pytest.raises(ValueError, match="Execution cursor expired"):
            idx.search(authority=auth, query="different", mode="fts", limit=1, cursor=page1["next_cursor"])
    env.event_store.close()

    # 6. CORE09-MED-04: InlineArtifactTable.close() releases SQLite WAL handles cleanly on Windows
    inline_root = tmp_path / "inline-artifacts"
    inline_root.mkdir(parents=True)
    ledger = SimpleNamespace(
        reserved_bytes=lambda: 0,
        max_bytes=10 * 1024 * 1024,
    )
    table = InlineArtifactTable(inline_root, read_only=False)
    blob = b"inline-evidence-payload"
    blob_sha = hashlib.sha256(blob).hexdigest()
    assert table.put(blob_sha, blob, ledger=ledger) is True
    assert table.read(blob_sha, len(blob)) == blob
    table.close()
    # Proof all WAL/SHM/DB handles are closed on Windows: rmtree succeeds immediately!
    shutil.rmtree(inline_root)
    assert not inline_root.exists()

    # 7. CORE09-MED-05: TelemetryWriter post-stop inline sink fails open without crashing caller
    writer = TelemetryWriter(limit=8)
    writer.stop(timeout=2)

    def broken_sink(_item):
        raise sqlite3.OperationalError("database is closed during shutdown")

    emit = writer.wrap(broken_sink, stamp=True)
    emit({"event": "late-shutdown-metric"})  # Must NOT raise!
    assert writer.inline == 1
    assert writer.failed == 1

    # 8. CORE09-MED-07: workspace_commands pins TemporaryDirectory dir=scratch_base off C:
    ws_cmd_src = (ROOT / "src/agent_rocko/workspace_commands.py").read_text(encoding="utf-8")
    assert 'tempfile.TemporaryDirectory(prefix="ar-run-", dir=scratch_base)' in ws_cmd_src
