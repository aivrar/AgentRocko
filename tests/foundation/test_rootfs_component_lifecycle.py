from __future__ import annotations

import copy
import hashlib
import json
import shutil
from pathlib import Path

import pytest

from agent_rocko.component_application_services import _component_installability_projection
from agent_rocko.installed_product_replacement import (
    INSTALLED_PRODUCT_ENVELOPE_PATHS,
    InstalledProductReplacementApproval,
    InstalledProductReplacementAuthority,
    inspect_installed_product_manifest,
)
import inspect

from agent_rocko import rootfs_component_lifecycle as lifecycle_module
from agent_rocko import portable_qualification_profile as fresh_profile_module
from agent_rocko.mixed_rootfs_runtime import verify_mixed_dependency_requirements
from agent_rocko.optional_components import OptionalComponentStateAuthority
from agent_rocko.rootfs_component_lifecycle import (
    IMMUTABLE_BUILD_REQUEST_PATH,
    IMMUTABLE_GRAPH_RECEIPT_PATH,
    PORTABLE_ROOTFS_BUILDER_ENTRYPOINT,
    RootfsComponentLifecycleAuthority,
    RootfsComponentLifecycleConflict,
    RootfsComponentLifecycleError,
    create_portable_rootfs_build_receipt,
    create_rootfs_component_qualification_evidence,
    reconcile_rootfs_component_state_on_startup,
)
from agent_rocko.rootfs_component_replacement import (
    RootfsComponentReplacementApproval,
    RootfsComponentReplacementAuthority,
)
from agent_rocko.shared_dependency_graph import SharedPythonGraph


ROOT = Path(__file__).resolve().parents[2]


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, sort_keys=True, separators=(",", ":")),
        encoding="utf-8",
    )


def _write_plain_envelope(root: Path, marker: str) -> None:
    for index, relative_path in enumerate(INSTALLED_PRODUCT_ENVELOPE_PATHS):
        target = root / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(f"{marker}:{index}:{relative_path}\n".encode())


def _write_active(root: Path, build_id: str) -> None:
    manifest = inspect_installed_product_manifest(root, build_id=build_id)
    rows = [
        "AGENT_ROCKO_GUARDIAN_ACTIVE\t1",
        f"build_id\t{build_id}",
        "activated_at_ns\t1",
        "health_host\t127.0.0.1",
        "health_port\t10190",
        "health_timeout_ms\t300000",
        "max_restart_attempts\t3",
    ]
    rows.extend(
        f"file\t{item.relative_path}\t{item.bytes}\t{item.sha256}"
        for item in manifest.files
    )
    state = root / "guardian-state"
    state.mkdir(exist_ok=True)
    (state / "active.guard").write_text("\n".join(rows) + "\n", encoding="utf-8")


def _graph_environment(graph: SharedPythonGraph, groups: list[str]) -> dict:
    plan = graph.plan(groups)
    packages = []
    for requirement in plan["requirements"]:
        package, version = requirement.split("==", 1)
        packages.append(
            {
                "package": package,
                "expected_version": version,
                "installed_version": version,
                "status": "matched",
            }
        )
    return {
        "schema_version": 1,
        "plan_digest": plan["plan_digest"],
        "target_python": "3.14.7",
        "observed_python": "3.14.7",
        "direct_python": True,
        "virtual_environment_active": False,
        "packages": packages,
        "environment_ready": True,
        "imports_or_models_loaded": False,
    }


def _component_request(
    state: OptionalComponentStateAuthority,
    graph: SharedPythonGraph,
    tmp_path: Path,
    active: dict[str, str],
    *,
    component_ids: list[str],
    operation_id: str,
    time_base: int,
    mixed: bool = False,
) -> dict:
    authority = RootfsComponentReplacementAuthority(
        state,
        shared_python_graph=graph,
        active_build_id_provider=lambda: active["build_id"],
        journal_root=tmp_path / f"review-{operation_id}",
        repository_root=ROOT,
    )
    review_method = authority.review_dependencies if mixed else authority.review
    review = review_method(
        component_ids,
        expected_active_build_id=active["build_id"],
        operation_id=operation_id,
        confirmed=True,
        created_at_ns=time_base,
    )
    approval = RootfsComponentReplacementApproval(
        f"approval-{operation_id}",
        review["review_sha256"],
        "user",
        time_base + 1,
        time_base + 100,
    )
    return authority.prepare(
        review, approval, observed_at_ns=time_base + 2
    )["request"]


def _candidate(
    root: Path,
    request: dict,
    graph: SharedPythonGraph,
    *,
    marker: str,
    built_at_ns: int,
    dependency_observation: dict | None = None,
) -> tuple[dict, dict, dict]:
    root.mkdir()
    staged_request_path = root / "rootfs-component-build-request.json"
    _write_json(staged_request_path, request)
    groups = request["shared_python_group_ids"]
    environment = _graph_environment(graph, groups)
    graph_receipt = {
        "schema_version": 1,
        "mode": "execute",
        "plan": graph.plan(groups),
        "executed": True,
        "environment": environment,
    }
    graph_path = root / "rootfs-component-graph-receipt.json"
    _write_json(graph_path, graph_receipt)
    for relative_path in (
        "AgentRockoRuntime.exe",
        "app.json",
        "linux/rootfs.setup_hash",
        "webview.dll",
    ):
        target = root / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(f"{marker}:{relative_path}\n".encode())
    rootfs_path = root / "linux/rootfs.tar.gz"
    rootfs_path.write_bytes((f"immutable-rootfs:{marker}\n" * 20).encode())
    rootfs_sha256 = hashlib.sha256(rootfs_path.read_bytes()).hexdigest()
    component = request["component_request"]
    artifact = {
        "schema_version": "1.0.0",
        "product": "agent-rocko",
        "rootfs_sha256": rootfs_sha256,
        "rootfs_component_lifecycle": {
            "schema_version": 1,
            "builder_id": "agent-rocko.portable-rootfs-builder/1",
            "build_request_sha256": request["request_sha256"],
            "component_request_sha256": request["component_request_sha256"],
            "selected_component_ids": component["selected_component_ids"],
            "resolved_component_ids": component["resolved_component_ids"],
            "shared_python_group_ids": request["shared_python_group_ids"],
            "shared_python_plan_digest": request["shared_python_plan_digest"],
            "exact_lock_hashes": request["exact_lock_hashes"],
            "immutable_request_path": IMMUTABLE_BUILD_REQUEST_PATH,
            "immutable_request_sha256": hashlib.sha256(
                staged_request_path.read_bytes()
            ).hexdigest(),
            "immutable_graph_receipt_path": IMMUTABLE_GRAPH_RECEIPT_PATH,
            "immutable_graph_receipt_sha256": hashlib.sha256(
                graph_path.read_bytes()
            ).hexdigest(),
        },
    }
    _write_json(root / "artifact-manifest.json", artifact)
    receipt = create_portable_rootfs_build_receipt(
        request,
        candidate_root=root,
        built_at_ns=built_at_ns,
    )
    evidence = create_rootfs_component_qualification_evidence(
        request,
        receipt,
        evidence_id=f"evidence-{marker}",
        qualified_at_ns=built_at_ns + 1,
        dependency_observation=dependency_observation,
        python_version="3.14.7",
        python_executable="/usr/local/bin/python3.14",
        direct_python=True,
        virtual_environment_active=False,
        checks={
            "fresh_portable": True,
            "relocated_runtime": True,
            "pip_check": True,
            "graph_environment": True,
            "immutable_request": True,
            "immutable_graph_receipt": True,
            "owned_cleanup": True,
        },
    )
    return receipt, evidence, graph_receipt


def _activate_install_root(install: Path, candidate: Path, build_id: str) -> None:
    for relative_path in INSTALLED_PRODUCT_ENVELOPE_PATHS:
        target = install / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(candidate / relative_path, target)
    _write_active(install, build_id)
    (install / "guardian-state/pending.guard").unlink(missing_ok=True)


def _install_immutable_metadata(
    root: Path, request: dict, graph_receipt: dict
) -> None:
    _write_json(root / Path(IMMUTABLE_BUILD_REQUEST_PATH).name, request)
    _write_json(root / Path(IMMUTABLE_GRAPH_RECEIPT_PATH).name, graph_receipt)


def test_runtime_replacement_keeps_the_fifteen_minute_start_limit():
    parameters = inspect.signature(RootfsComponentLifecycleAuthority.replacement_request).parameters
    assert parameters["health_timeout_ms"].default == 900_000


def _bare_authority(tmp_path: Path, **options):
    return RootfsComponentLifecycleAuthority(
        OptionalComponentStateAuthority(tmp_path / "state"),
        shared_python_graph=SharedPythonGraph(),
        replacement_authority=None,
        active_build_id_provider=lambda: "build-current",
        installed_build_id_provider=lambda: "build-current",
        journal_root=tmp_path / "lifecycle",
        repository_root=ROOT,
        **options,
    )


def test_replacement_port_is_the_port_this_runtime_listens_on(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("AR_PORT", raising=False)
    assert _bare_authority(tmp_path / "plain").health_port == 10190
    # A copy listens on its own port; the plan carries that one, and no other.
    monkeypatch.setenv("AR_PORT", "10191")
    assert _bare_authority(tmp_path / "copy").health_port == 10191
    assert _bare_authority(tmp_path / "named", health_port=10191).health_port == 10191
    with pytest.raises(ValueError, match="retain the one AR ingress port"):
        _bare_authority(tmp_path / "other", health_port=10190)


def test_full_fixed_builder_qualification_guardian_and_runtime_projection_cycle(
    tmp_path: Path,
):
    state = OptionalComponentStateAuthority(tmp_path / "state")
    graph = SharedPythonGraph()
    active = {"build_id": "build-current"}
    running = {"build_id": "build-current"}
    runtime = {"observation": _graph_environment(graph, [])}
    install = tmp_path / "installed"
    install.mkdir()
    _write_plain_envelope(install, "current")
    _write_active(install, "build-current")
    replacement = InstalledProductReplacementAuthority(
        install, guardian_id="agent-rocko.windows-guardian/1"
    )
    immutable = tmp_path / "immutable"
    immutable.mkdir()
    lifecycle = RootfsComponentLifecycleAuthority(
        state,
        shared_python_graph=graph,
        replacement_authority=replacement,
        active_build_id_provider=lambda: active["build_id"],
        installed_build_id_provider=lambda: running["build_id"],
        journal_root=tmp_path / "lifecycle",
        repository_root=ROOT,
        immutable_metadata_root=immutable,
        runtime_observer=lambda _groups: runtime["observation"],
    )

    component_request = _component_request(
        state,
        graph,
        tmp_path,
        active,
        component_ids=["inference.vllm"],
        operation_id="rootfs-vllm",
        time_base=10,
    )
    handoff = lifecycle.prepare_builder_handoff(component_request)
    request = handoff["request"]
    assert handoff["builder_entrypoint"] == PORTABLE_ROOTFS_BUILDER_ENTRYPOINT
    assert handoff["fixed_argument_tokens"] == [
        "-RootfsBuildRequest",
        handoff["request_path"],
        "-RootfsBuildRequestFileSha256",
        handoff["request_file_sha256"],
    ]
    assert handoff["executes_commands"] is False
    assert lifecycle.prepare_builder_handoff(component_request)["replayed"] is True

    vllm_candidate = tmp_path / "candidate-vllm"
    vllm_receipt, vllm_evidence, vllm_graph_receipt = _candidate(
        vllm_candidate, request, graph, marker="vllm", built_at_ns=30
    )
    replacement_request = lifecycle.replacement_request(
        request, vllm_receipt, vllm_evidence, requested_at_ns=40
    )
    replacement_approval = InstalledProductReplacementApproval(
        "approval-vllm-envelope",
        replacement_request.sha256(),
        "user",
        41,
        100,
    )
    prepared_result = lifecycle.prepare_replacement(
        request,
        vllm_receipt,
        vllm_evidence,
        replacement_request,
        replacement_approval,
        observed_at_ns=42,
    )
    pending = lifecycle.arm_replacement(
        prepared_result["prepared"],
        candidate_build_id=vllm_receipt["candidate_build_id"],
        qualification_evidence_sha256=vllm_evidence["evidence_sha256"],
    )
    assert pending.is_file()
    assert prepared_result["promotion_performed"] is False

    _activate_install_root(
        install, vllm_candidate, vllm_receipt["candidate_build_id"]
    )
    active["build_id"] = vllm_receipt["candidate_build_id"]
    running["build_id"] = vllm_receipt["candidate_build_id"]
    runtime["observation"] = _graph_environment(
        graph, request["shared_python_group_ids"]
    )
    _install_immutable_metadata(immutable, request, vllm_graph_receipt)
    (immutable / Path(IMMUTABLE_BUILD_REQUEST_PATH).name).write_text(
        json.dumps(request, indent=2, sort_keys=True), encoding="utf-8"
    )
    with pytest.raises(
        RootfsComponentLifecycleConflict,
        match="request bytes differ from qualified record",
    ):
        lifecycle.reconcile_active_runtime(
            proof_id="proof-vllm-noncanonical-request",
            operation_id="reconcile-vllm-noncanonical-request",
            expected_state_revision=0,
            observed_at_ns=49,
        )
    assert state.observe()["revision"] == 0
    _install_immutable_metadata(immutable, request, vllm_graph_receipt)
    reconciled = lifecycle.reconcile_active_runtime(
        proof_id="proof-vllm",
        operation_id="reconcile-vllm",
        expected_state_revision=0,
        observed_at_ns=50,
    )
    assert reconciled["proof"]["environment_ready"] is True
    assert (
        reconciled["component_state"]["components"]["inference.vllm"]["status"]
        == "installed"
    )

    lean_component_request = _component_request(
        state,
        graph,
        tmp_path,
        active,
        component_ids=[],
        operation_id="rootfs-lean",
        time_base=60,
    )
    lean_request = lifecycle.prepare_builder_handoff(lean_component_request)["request"]
    lean_candidate = tmp_path / "candidate-lean"
    lean_receipt, lean_evidence, lean_graph_receipt = _candidate(
        lean_candidate, lean_request, graph, marker="lean", built_at_ns=80
    )
    lean_replacement = lifecycle.replacement_request(
        lean_request, lean_receipt, lean_evidence, requested_at_ns=90
    )
    lean_approval = InstalledProductReplacementApproval(
        "approval-lean-envelope", lean_replacement.sha256(), "user", 91, 150
    )
    lean_prepared = lifecycle.prepare_replacement(
        lean_request,
        lean_receipt,
        lean_evidence,
        lean_replacement,
        lean_approval,
        observed_at_ns=92,
    )
    with pytest.raises(
        RootfsComponentLifecycleConflict,
        match="differs from qualified rootfs projection",
    ):
        lifecycle.arm_replacement(
            prepared_result["prepared"],
            candidate_build_id=lean_receipt["candidate_build_id"],
            qualification_evidence_sha256=lean_evidence["evidence_sha256"],
        )
    assert lean_prepared["candidate_build_id"] == lean_receipt["candidate_build_id"]
    _activate_install_root(install, lean_candidate, lean_receipt["candidate_build_id"])
    active["build_id"] = lean_receipt["candidate_build_id"]
    running["build_id"] = lean_receipt["candidate_build_id"]
    runtime["observation"] = _graph_environment(graph, [])
    _install_immutable_metadata(immutable, lean_request, lean_graph_receipt)
    lean = lifecycle.reconcile_active_runtime(
        proof_id="proof-lean",
        operation_id="reconcile-lean",
        expected_state_revision=1,
        observed_at_ns=100,
    )
    assert lean["transition"] == "lean_reversal"
    assert (
        lean["component_state"]["components"]["inference.vllm"]["status"]
        == "absent"
    )

    active["build_id"] = vllm_receipt["candidate_build_id"]
    running["build_id"] = vllm_receipt["candidate_build_id"]
    runtime["observation"] = _graph_environment(
        graph, request["shared_python_group_ids"]
    )
    _install_immutable_metadata(immutable, request, vllm_graph_receipt)
    rolled_back = lifecycle.reconcile_active_runtime(
        proof_id="proof-guardian-rollback",
        operation_id="reconcile-guardian-rollback",
        expected_state_revision=2,
        observed_at_ns=110,
    )
    assert rolled_back["transition"] == "active_build_reversal_or_advance"
    assert (
        rolled_back["component_state"]["components"]["inference.vllm"]["status"]
        == "installed"
    )


def test_candidate_drift_or_runtime_proof_failure_never_mutates_component_state(
    tmp_path: Path,
):
    state = OptionalComponentStateAuthority(tmp_path / "state")
    graph = SharedPythonGraph()
    active = {"build_id": "build-current"}
    install = tmp_path / "installed"
    install.mkdir()
    _write_plain_envelope(install, "current")
    _write_active(install, "build-current")
    replacement = InstalledProductReplacementAuthority(
        install, guardian_id="agent-rocko.windows-guardian/1"
    )
    immutable = tmp_path / "immutable"
    immutable.mkdir()
    lifecycle = RootfsComponentLifecycleAuthority(
        state,
        shared_python_graph=graph,
        replacement_authority=replacement,
        active_build_id_provider=lambda: active["build_id"],
        installed_build_id_provider=lambda: active["build_id"],
        journal_root=tmp_path / "lifecycle",
        repository_root=ROOT,
        immutable_metadata_root=immutable,
        runtime_observer=lambda _groups: _graph_environment(graph, []),
    )
    component_request = _component_request(
        state,
        graph,
        tmp_path,
        active,
        component_ids=[],
        operation_id="rootfs-failure",
        time_base=10,
    )
    request = lifecycle.builder_request(component_request)
    candidate = tmp_path / "candidate"
    receipt, evidence, _graph_receipt = _candidate(
        candidate, request, graph, marker="failure", built_at_ns=30
    )
    (candidate / "app.json").write_bytes(b"candidate drift")
    with pytest.raises(RootfsComponentLifecycleConflict, match="changed"):
        lifecycle.review_qualification(request, receipt, evidence)
    assert state.observe()["revision"] == 0


def test_startup_hook_preserves_legacy_behavior_and_fails_closed_on_unproven_marker(
    tmp_path: Path,
):
    state = OptionalComponentStateAuthority(tmp_path / "state")
    metadata = tmp_path / "immutable"
    metadata.mkdir()
    installed_build = tmp_path / "agent-rocko-build-id"

    legacy = reconcile_rootfs_component_state_on_startup(
        state,
        state_root=tmp_path / "state",
        active_build_id="",
        installed_build_identity_path=installed_build,
        repository_root=ROOT,
        immutable_metadata_root=metadata,
        observed_at_ns=10,
    )
    assert legacy == {
        "schema_version": 1,
        "status": "not_applicable",
        "reason": "immutable_rootfs_component_request_absent",
        "component_state_mutated": False,
    }
    assert state.observe()["revision"] == 0


    (metadata / Path(IMMUTABLE_BUILD_REQUEST_PATH).name).write_text(
        "{}", encoding="utf-8"
    )
    build_id = "build-" + "a" * 64
    installed_build.write_text(build_id + "\n", encoding="ascii")
    with pytest.raises(
        RootfsComponentLifecycleError, match="qualified rootfs projection record"
    ):
        reconcile_rootfs_component_state_on_startup(
            state,
            state_root=tmp_path / "state",
            active_build_id=build_id,
            installed_build_identity_path=installed_build,
            repository_root=ROOT,
            immutable_metadata_root=metadata,
            observed_at_ns=11,
        )
    assert state.observe()["revision"] == 0


def _fresh_core_trial(tmp_path: Path, monkeypatch):
    graph = SharedPythonGraph()
    review_state = OptionalComponentStateAuthority(tmp_path / "review-state")
    component = _component_request(
        review_state, graph, tmp_path, {"build_id": "build-current"},
        component_ids=[], operation_id="fresh-core", time_base=10,
    )
    request = lifecycle_module.create_portable_rootfs_build_request(component)
    receipt, _unused_evidence, graph_receipt = _candidate(
        tmp_path / "candidate", request, graph, marker="fresh-core", built_at_ns=20,
    )
    metadata = tmp_path / "immutable"
    _install_immutable_metadata(metadata, request, graph_receipt)
    receipt_path = tmp_path / "candidate" / "rootfs-component-build-receipt.json"
    _write_json(receipt_path, receipt)
    profile_parent = tmp_path / "profiles"
    profile_parent.mkdir()
    monkeypatch.setattr(fresh_profile_module, "PROFILE_PARENT", profile_parent)
    distro = "linbox-Agent_Rocko-qualify-fresh-17-20260919-120000-1234567"
    context = {
        "schema_version": 1, "profile": "isolated_core_startup",
        "expected_distro": distro, "rootfs_sha256": receipt["rootfs_sha256"],
        "rootfs_bytes": (tmp_path / "candidate/linux/rootfs.tar.gz").stat().st_size,
        "build_receipt_path": str(receipt_path),
        "build_receipt_sha256": hashlib.sha256(receipt_path.read_bytes()).hexdigest(),
    }
    context_path = tmp_path / "fresh-core-context.json"
    _write_json(context_path, context)
    environment = {"WSL_DISTRO_NAME": distro, "AR_ENABLE_MODEL_HARNESS": "0", "AR_ENABLE_EMBEDDED_ENGINES": "0"}
    return {
        "context": context, "context_path": context_path, "receipt": receipt,
        "environment": environment, "metadata_root": metadata,
        "installed_build_identity_path": tmp_path / "installed-build-id",
        "profile_parent": profile_parent,
    }


def _prepare_fresh_trial(trial):
    return fresh_profile_module.prepare_fresh_core_profile(
        trial["context_path"], hashlib.sha256(trial["context_path"].read_bytes()).hexdigest(),
        environment=trial["environment"], metadata_root=trial["metadata_root"],
        installed_build_identity_path=trial["installed_build_identity_path"],
    )


def test_fresh_core_profile_defers_activation_without_fabricating_state(tmp_path, monkeypatch):
    trial = _fresh_core_trial(tmp_path, monkeypatch)
    prepared = _prepare_fresh_trial(trial)
    profile = fresh_profile_module.fresh_core_profile_from_environment(
        trial["environment"], metadata_root=trial["metadata_root"],
        installed_build_identity_path=trial["installed_build_identity_path"],
    )
    assert profile == prepared
    state = OptionalComponentStateAuthority(profile.roots()["state"])
    before = state.observe()
    result = fresh_profile_module.reconcile_component_startup(
        state, profile=profile, state_root=profile.roots()["state"], active_build_id=profile.build_id,
    )
    assert result["status"] == "activation_deferred"
    assert result["qualification_scope"]["activation_qualified"] is False
    assert result["qualification_scope"]["qualified_record_created"] is False
    assert result["component_state_mutated"] is False
    assert state.observe() == before
    assert before["shared_dependency_groups"] == {}
    assert not (profile.roots()["state"] / "rootfs-lifecycle").exists()
    # Restart validates the same input but never upgrades an isolated test to
    # installed activation. The ordinary entrypoint must still fail closed.
    assert fresh_profile_module.reconcile_component_startup(
        state, profile=profile, state_root=profile.roots()["state"], active_build_id=profile.build_id,
    ) == result
    with pytest.raises(RootfsComponentLifecycleError, match="qualified rootfs projection record"):
        fresh_profile_module.reconcile_component_startup(
            state, state_root=profile.roots()["state"], active_build_id=profile.build_id,
            installed_build_identity_path=trial["installed_build_identity_path"],
            immutable_metadata_root=trial["metadata_root"], repository_root=ROOT,
        )
    assert state.observe() == before


@pytest.mark.parametrize("defect", [
    "production_distro", "other_temporary_distro", "production_root", "guardian", "recovery",
    "rootfs_identity", "rootfs_size", "receipt_bytes", "request_bytes", "graph_bytes",
    "installed_identity", "enabled_models",
])
def test_fresh_core_profile_rejects_mismatched_inputs_before_initialization(tmp_path, monkeypatch, defect):
    trial = _fresh_core_trial(tmp_path, monkeypatch)
    environment = trial["environment"]
    if defect == "production_distro":
        environment["WSL_DISTRO_NAME"] = "linbox-Agent_Rocko"
    elif defect == "other_temporary_distro":
        environment["WSL_DISTRO_NAME"] = environment["WSL_DISTRO_NAME"].replace("-17-", "-18-")
    elif defect == "production_root":
        environment["AR_STATE_ROOT"] = "/var/lib/agent-rocko"
    elif defect == "guardian":
        environment["AGENT_ROCKO_EXPECTED_BUILD_ID"] = trial["receipt"]["candidate_build_id"]
    elif defect == "recovery":
        environment["AR_RECOVERY_HANDOFF_LOCAL"] = "/tmp/recovery.json"
    elif defect == "enabled_models":
        environment["AR_ENABLE_MODEL_HARNESS"] = "1"
    elif defect == "installed_identity":
        trial["installed_build_identity_path"].write_text("build-other\n", encoding="ascii")
    elif defect in {"rootfs_identity", "rootfs_size"}:
        field = "rootfs_sha256" if defect == "rootfs_identity" else "rootfs_bytes"
        trial["context"][field] = "a" * 64 if defect == "rootfs_identity" else trial["context"][field] + 1
        _write_json(trial["context_path"], trial["context"])
    else:
        path = {
            "receipt_bytes": Path(trial["context"]["build_receipt_path"]),
            "request_bytes": trial["metadata_root"] / Path(IMMUTABLE_BUILD_REQUEST_PATH).name,
            "graph_bytes": trial["metadata_root"] / Path(IMMUTABLE_GRAPH_RECEIPT_PATH).name,
        }[defect]
        path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError):
        _prepare_fresh_trial(trial)
    assert list(trial["profile_parent"].iterdir()) == []


def test_fresh_core_profile_rejects_context_tampering_and_active_state(tmp_path, monkeypatch):
    trial = _fresh_core_trial(tmp_path, monkeypatch)
    profile = _prepare_fresh_trial(trial)
    context_path = trial["context_path"]
    context_path.write_bytes(context_path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="hash differs"):
        fresh_profile_module.fresh_core_profile_from_environment(
            trial["environment"], metadata_root=trial["metadata_root"],
            installed_build_identity_path=trial["installed_build_identity_path"],
        )
    state = OptionalComponentStateAuthority(profile.roots()["state"])
    (profile.roots()["state"] / "rootfs-lifecycle").mkdir()
    with pytest.raises(ValueError, match="cannot reuse component activation state"):
        fresh_profile_module.reconcile_component_startup(
            state, profile=profile, state_root=profile.roots()["state"], active_build_id=profile.build_id,
        )

def _mixed_trial(tmp_path, monkeypatch, *, payload_installed=False):
    """Simulate generation/native observations; never deploy a portable runtime."""
    state = OptionalComponentStateAuthority(tmp_path / "mixed-state")
    graph = SharedPythonGraph()
    active = {"build_id": "build-" + "a" * 64}
    metadata = tmp_path / "mixed-immutable"
    calls = []
    expected_component = {}
    if payload_installed:
        whisper = next(
            item for item in state.catalog["components"] if item["id"] == "tts.whisper"
        )
        state.record_component_state(
            "tts.whisper",
            status="installed",
            expected_revision=state.observe()["revision"],
            installed_version=whisper["target"]["version"],
            installed_ref=whisper["target"]["ref"],
            shared_dependency_groups=whisper["shared_dependency_groups"],
            operation_id="fixture-whisper",
        )

    def simulated_native(component_request, *, catalog, graph, repository_root):
        assert component_request == expected_component["request"]
        assert catalog == state.catalog
        assert repository_root == ROOT
        report = verify_mixed_dependency_requirements(
            component_request, catalog=catalog, graph=graph,
            repository_root=repository_root,
        )
        calls.append(copy.deepcopy(report))
        return report

    monkeypatch.setattr(
        lifecycle_module, "observe_mixed_runtime_dependencies", simulated_native
    )

    def factory():
        return RootfsComponentLifecycleAuthority(
            state,
            shared_python_graph=graph,
            replacement_authority=None,
            active_build_id_provider=lambda: active["build_id"],
            installed_build_id_provider=lambda: active["build_id"],
            journal_root=tmp_path / "mixed-lifecycle",
            repository_root=ROOT,
            immutable_metadata_root=metadata,
            runtime_observer=lambda groups: _graph_environment(graph, list(groups)),
        )

    authority = factory()
    component = _component_request(
        state, graph, tmp_path, active, component_ids=["tts.whisper"],
        operation_id="mixed-whisper", time_base=10, mixed=True,
    )
    request = authority.builder_request(component)
    report = verify_mixed_dependency_requirements(
        component, catalog=state.catalog, graph=graph, repository_root=ROOT,
    )
    receipt, evidence, graph_receipt = _candidate(
        tmp_path / "mixed-candidate", request, graph,
        marker="mixed-whisper", built_at_ns=30, dependency_observation=report,
    )
    request, receipt, evidence = authority.review_qualification(request, receipt, evidence)
    record = authority._qualified_record(request, receipt, evidence, registered_at_ns=40)
    authority._write_qualified_record(record)
    _install_immutable_metadata(metadata, request, graph_receipt)
    active["build_id"] = receipt["candidate_build_id"]
    expected_component["request"] = component
    return {
        "state": state, "graph": graph, "active": active, "metadata": metadata,
        "authority": authority, "factory": factory, "calls": calls,
        "request": request, "receipt": receipt, "evidence": evidence,
        "record": record, "report": report, "graph_receipt": graph_receipt,
    }


def _trial_reconcile(trial, *, suffix, authority=None):
    return (authority or trial["authority"]).reconcile_active_runtime(
        proof_id="proof-" + suffix,
        operation_id="reconcile-" + suffix,
        expected_state_revision=trial["state"].observe()["revision"],
        observed_at_ns=100,
    )


def _state_bytes(state):
    return state.path.read_bytes() if state.path.exists() else None


def _rehash_evidence(evidence):
    evidence["evidence_sha256"] = lifecycle_module._digest(
        evidence, digest_field="evidence_sha256"
    )
    lifecycle_module.validate_rootfs_component_qualification_evidence(evidence)


def _rehash_record(record):
    evidence = record["qualification_evidence"]
    _rehash_evidence(evidence)
    record["qualification_evidence_sha256"] = evidence["evidence_sha256"]
    record["record_sha256"] = lifecycle_module._digest(record, digest_field="record_sha256")


def _different_sha(value):
    return ("0" if value[0] != "0" else "1") + value[1:]


def _recreate_evidence(request, receipt, template, report):
    return create_rootfs_component_qualification_evidence(
        request, receipt, evidence_id=template["evidence_id"],
        qualified_at_ns=template["qualified_at_ns"],
        python_version=template["python"]["version"],
        python_executable=template["python"]["executable"],
        direct_python=template["python"]["direct"],
        virtual_environment_active=template["python"]["virtual_environment_active"],
        checks=template["checks"], dependency_observation=report,
    )


def _retained_handoff_trial(tmp_path, monkeypatch):
    trial = _mixed_trial(tmp_path, monkeypatch)
    local_root = Path(trial["receipt"]["candidate_root"])
    receipt = create_portable_rootfs_build_receipt(
        trial["request"], candidate_root=local_root,
        receipt_candidate_root=r"Z:\portable\qualified-candidate",
        built_at_ns=trial["receipt"]["built_at_ns"],
    )
    evidence = _recreate_evidence(
        trial["request"], receipt, trial["evidence"], trial["report"]
    )
    authority = trial["factory"]()
    authority.journal_root = tmp_path / "receiving-lifecycle"
    authority.builder_request_root = authority.journal_root / "builder-requests"
    authority.qualified_root = authority.journal_root / "qualified"
    trial["active"]["build_id"] = trial["request"]["component_request"]["expected_active_build_id"]
    record = authority._qualified_record(
        trial["request"], receipt, evidence, registered_at_ns=evidence["qualified_at_ns"]
    )
    return trial, authority, local_root, record


def test_retained_handoff_preserves_host_paths_and_survives_receiver_restart(tmp_path, monkeypatch):
    trial, receiver, local_root, record = _retained_handoff_trial(tmp_path, monkeypatch)
    before = trial["state"].observe()
    before_bytes = _state_bytes(trial["state"])
    result = receiver.register_retained_handoff(
        record, expected_record_sha256=record["record_sha256"], local_candidate_root=local_root,
    )
    assert result["registered"] and not result["projection_performed"] and not result["guardian_plan_armed"]
    stored = Path(result["record_path"]).read_bytes()
    assert json.loads(stored)["build_receipt"]["candidate_root"] == r"Z:\portable\qualified-candidate"
    restarted = trial["factory"]()
    restarted.journal_root = receiver.journal_root
    restarted.builder_request_root = receiver.builder_request_root
    restarted.qualified_root = receiver.qualified_root
    assert restarted._load_qualified_record(record["candidate_build_id"]) == record
    assert restarted.register_retained_handoff(
        record, expected_record_sha256=record["record_sha256"], local_candidate_root=local_root,
    ) == result
    assert Path(result["record_path"]).read_bytes() == stored
    assert trial["state"].observe() == before
    assert _state_bytes(trial["state"]) == before_bytes


def test_host_state_observer_uses_fresh_owned_observation_and_propagates_errors(tmp_path, monkeypatch):
    trial, receiver, _local_root, _record = _retained_handoff_trial(tmp_path, monkeypatch)
    initial = trial["state"].observe()
    calls = []

    def observe():
        calls.append(True)
        return trial["state"].observe()

    receiver.component_state_observer = observe
    receiver._assert_state_and_active(trial["request"])
    assert calls == [True]
    trial["state"].record_dependency_group_state(
        "system.native-build", status="absent", expected_revision=initial["revision"],
        operation_id="changed-state-after-host-read",
    )
    with pytest.raises(RootfsComponentLifecycleError, match="state changed"):
        receiver._assert_state_and_active(trial["request"])
    assert len(calls) == 2

    def unavailable():
        raise OSError("Linux state authority unavailable")

    receiver.component_state_observer = unavailable
    with pytest.raises(OSError, match="unavailable"):
        receiver._assert_state_and_active(trial["request"])


@pytest.mark.parametrize("defect", ["digest", "envelope", "state", "active", "running", "relative_root"])
def test_retained_handoff_rejects_unbound_or_stale_input_before_registration(tmp_path, monkeypatch, defect):
    trial, receiver, local_root, record = _retained_handoff_trial(tmp_path, monkeypatch)
    expected = record["record_sha256"]
    if defect == "digest":
        expected = _different_sha(expected)
    elif defect == "envelope":
        (local_root / "webview.dll").write_bytes(b"changed after qualification")
    elif defect == "state":
        trial["state"].record_dependency_group_state(
            "system.native-build", status="absent", expected_revision=trial["state"].observe()["revision"],
            operation_id="changed-state",
        )
    elif defect == "active":
        trial["active"]["build_id"] = "build-another"
    elif defect == "running":
        receiver.installed_build_id_provider = lambda: "build-another"
    else:
        local_root = Path("relative-candidate")
    before = trial["state"].observe()
    with pytest.raises((RootfsComponentLifecycleError, ValueError)):
        receiver.register_retained_handoff(
            record, expected_record_sha256=expected, local_candidate_root=local_root,
        )
    assert not receiver.qualified_root.exists()
    assert trial["state"].observe() == before


def test_mixed_activation_projects_complete_media_readiness_atomically(tmp_path, monkeypatch):
    trial = _mixed_trial(tmp_path, monkeypatch)
    state = trial["state"]
    initial = state.record_dependency_group_state(
        "system.native-build", status="absent",
        expected_revision=state.observe()["revision"], operation_id="unrelated-fixture",
    )

    def readiness(value):
        return _component_installability_projection(
            state.catalog, value, qualified_native_ids=frozenset(),
            qualified_pack_ids=frozenset({"tts.whisper"}),
            shared_python_group_ids=frozenset(trial["request"]["shared_python_group_ids"]),
            native_driver_composed=False, pack_driver_composed=True,
        )

    before = readiness(initial)
    for component_id in ("tts.core", "tts.whisper", "omni.core"):
        assert before[component_id]["status"] == "blocked"
    result = _trial_reconcile(trial, suffix="complete-media")
    active = result["component_state"]
    assert active["revision"] == initial["revision"] + 1
    assert state.observe() == active
    assert active["shared_dependency_groups"]["system.native-build"] == (
        initial["shared_dependency_groups"]["system.native-build"]
    )
    media = active["shared_dependency_groups"]["system.media-core"]
    identity = next(
        item for item in result["proof"]["dependency_observation"]["dependency_identities"]
        if item["entry_id"] == "system.media-core"
    )
    assert media["status"] == "installed"
    assert media["installed_ref"] == "sha256:" + identity["sha256"]
    assert all(
        active["shared_dependency_groups"][group_id]["status"] == "installed"
        for group_id in trial["request"]["shared_python_group_ids"]
    )
    after = readiness(active)
    for component_id in ("tts.core", "tts.whisper", "omni.core"):
        assert after[component_id]["status"] == "ready"
        assert after[component_id]["shared_groups_ready"] is True
        assert after[component_id]["blockers"] == []
    # Native and Python proof does not claim the managed Whisper model payload.
    assert "tts.whisper" not in active["components"]
    assert after["tts.whisper"]["action_required"] is True


@pytest.mark.parametrize("payload_installed", [False, True])
def test_mixed_projection_restart_lean_and_restore(tmp_path, monkeypatch, payload_installed):
    trial = _mixed_trial(tmp_path, monkeypatch, payload_installed=payload_installed)
    state = trial["state"]
    initial = state.observe()
    component = trial["request"]["component_request"]
    assert component["rootfs_component_ids"] == []
    groups = {
        "python.media-core", "python.service-core",
        "python.accelerated-inference", "python.speech-transcription",
    }
    assert set(component["shared_python_group_ids"]) == groups
    python_ids = {
        item["id"] for item in state.catalog["components"]
        if item["install_method"] in {"python_package", "python_bundle"}
    }
    preserved = copy.deepcopy({
        key: value for key, value in initial["components"].items() if key not in python_ids
    })

    def assert_projection(value, installed):
        assert {
            key: entry for key, entry in value["components"].items() if key not in python_ids
        } == preserved
        assert value["components"]["tts.core"] == initial["components"]["tts.core"]
        if payload_installed:
            assert value["components"]["tts.whisper"] == initial["components"]["tts.whisper"]
            assert value["components"]["tts.whisper"]["status"] == "installed"
        else:
            assert "tts.whisper" not in value["components"]
        assert {
            key for key, entry in value["shared_dependency_groups"].items()
            if key.startswith("python.") and entry["status"] == "installed"
        } == (groups if installed else set())

    first = _trial_reconcile(trial, suffix="mixed-first")
    assert first["proof"]["schema_version"] == 2
    assert first["proof"]["dependency_observation"] == trial["report"]
    assert first["proof"]["proof_sha256"] == lifecycle_module._digest(
        first["proof"], digest_field="proof_sha256"
    )
    assert_projection(first["component_state"], True)
    before_restart = _state_bytes(state)
    restarted = _trial_reconcile(trial, suffix="mixed-restart", authority=trial["factory"]())
    assert restarted["component_state"] == first["component_state"]
    assert _state_bytes(state) == before_restart
    assert len(trial["calls"]) == 2

    authority = trial["authority"]
    lean_component = _component_request(
        state, trial["graph"], tmp_path, trial["active"], component_ids=[],
        operation_id="ordinary-lean", time_base=110,
    )
    lean_request = authority.builder_request(lean_component)
    lean_receipt, lean_evidence, lean_graph = _candidate(
        tmp_path / "lean-candidate", lean_request, trial["graph"],
        marker="ordinary-lean", built_at_ns=130,
    )
    authority.review_qualification(lean_request, lean_receipt, lean_evidence)
    authority._write_qualified_record(authority._qualified_record(
        lean_request, lean_receipt, lean_evidence, registered_at_ns=140,
    ))
    _install_immutable_metadata(trial["metadata"], lean_request, lean_graph)
    trial["active"]["build_id"] = lean_receipt["candidate_build_id"]
    lean = authority.reconcile_active_runtime(
        proof_id="proof-lean", operation_id="reconcile-lean",
        expected_state_revision=state.observe()["revision"], observed_at_ns=150,
    )
    assert lean["proof"]["schema_version"] == 1
    assert "dependency_observation" not in lean["proof"]
    assert_projection(lean["component_state"], False)
    assert lean["component_state"]["shared_dependency_groups"]["system.media-core"] == (
        first["component_state"]["shared_dependency_groups"]["system.media-core"]
    )
    for group_id in groups:
        entry = lean["component_state"]["shared_dependency_groups"][group_id]
        assert entry["status"] == "absent"
        assert entry["installed_version"] is None
        assert entry["installed_ref"] is None
    assert len(trial["calls"]) == 2

    _install_immutable_metadata(trial["metadata"], trial["request"], trial["graph_receipt"])
    trial["active"]["build_id"] = trial["receipt"]["candidate_build_id"]
    restored = trial["factory"]().reconcile_active_runtime(
        proof_id="proof-restored", operation_id="reconcile-restored",
        expected_state_revision=state.observe()["revision"], observed_at_ns=160,
    )
    assert_projection(restored["component_state"], True)
    assert len(trial["calls"]) == 3


def test_mixed_qualification_requires_report_and_exact_native_bytes(tmp_path, monkeypatch):
    trial = _mixed_trial(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="requires dependency observation"):
        _recreate_evidence(trial["request"], trial["receipt"], trial["evidence"], None)
    downgraded = copy.deepcopy(trial["evidence"])
    downgraded["schema_version"] = 1
    del downgraded["dependency_observation"]
    _rehash_evidence(downgraded)
    with pytest.raises(RootfsComponentLifecycleConflict, match="version differs"):
        trial["authority"].review_qualification(trial["request"], trial["receipt"], downgraded)
    wrong = copy.deepcopy(trial["evidence"])
    row = wrong["dependency_observation"]["native_executables"][0]
    row["sha256"] = _different_sha(row["sha256"])
    _rehash_evidence(wrong)
    with pytest.raises(RootfsComponentLifecycleConflict, match="required bytes"):
        trial["authority"].review_qualification(trial["request"], trial["receipt"], wrong)
    assert trial["calls"] == []


def test_v1_rejects_report_and_retained_v2_evidence(tmp_path, monkeypatch):
    trial = _mixed_trial(tmp_path, monkeypatch)
    component = _component_request(
        trial["state"], trial["graph"], tmp_path, trial["active"], component_ids=[],
        operation_id="v1-evidence", time_base=50,
    )
    request = trial["authority"].builder_request(component)
    receipt, evidence, _graph = _candidate(
        tmp_path / "v1-evidence-candidate", request, trial["graph"],
        marker="v1-evidence", built_at_ns=70,
    )
    empty = {"dependency_identities": [], "native_executables": []}
    with pytest.raises(ValueError, match="v1 qualification"):
        _recreate_evidence(request, receipt, evidence, empty)
    evidence["schema_version"] = 2
    evidence["dependency_observation"] = empty
    _rehash_evidence(evidence)
    record = trial["authority"]._qualified_record(request, receipt, evidence, registered_at_ns=80)
    with pytest.raises(ValueError, match="qualification version differs"):
        trial["authority"]._validate_record(record)


@pytest.mark.parametrize("defect", [
    "downgrade", "build_request_sha256", "component_request_sha256",
    "selected_component_ids", "resolved_component_ids", "shared_python_group_ids",
    "shared_python_plan_digest", "exact_lock_hashes", "dependency_identities",
    "qualified_at_ns", "registered_at_ns",
])
def test_retained_mixed_record_exact_bindings(tmp_path, monkeypatch, defect):
    trial = _mixed_trial(tmp_path, monkeypatch)
    record = copy.deepcopy(trial["record"])
    evidence = record["qualification_evidence"]
    if defect == "downgrade":
        evidence["schema_version"] = 1
        del evidence["dependency_observation"]
    elif defect in {"build_request_sha256", "component_request_sha256"}:
        evidence[defect] = _different_sha(evidence[defect])
    elif defect == "selected_component_ids":
        evidence[defect] = []
    elif defect == "resolved_component_ids":
        evidence[defect] = list(reversed(evidence[defect]))
    elif defect == "shared_python_group_ids":
        evidence[defect] = list(reversed(evidence[defect]))
    elif defect == "shared_python_plan_digest":
        evidence[defect] = "sha256:" + _different_sha(evidence[defect].removeprefix("sha256:"))
    elif defect == "exact_lock_hashes":
        row = evidence[defect][0]
        row["sha256"] = _different_sha(row["sha256"])
    elif defect == "dependency_identities":
        row = next(
            row for row in evidence["dependency_observation"]["dependency_identities"]
            if row["kind"] == "bundled_source"
        )
        row["sha256"] = _different_sha(row["sha256"])
    elif defect == "qualified_at_ns":
        evidence[defect] = record["build_receipt"]["built_at_ns"]
    else:
        record[defect] = evidence["qualified_at_ns"] - 1
    _rehash_record(record)
    with pytest.raises(ValueError, match="qualified projection"):
        trial["authority"]._validate_record(record)
    assert trial["calls"] == []


@pytest.mark.parametrize("defect", ["retained_native_sha", "observer_failure"])
@pytest.mark.parametrize("reconciled_before", [False, True])
def test_mixed_restart_rejects_unproved_native_bytes_before_state_write(
    tmp_path, monkeypatch, defect, reconciled_before,
):
    trial = _mixed_trial(tmp_path, monkeypatch)
    state = trial["state"]
    if reconciled_before:
        _trial_reconcile(trial, suffix="baseline")
    before_state = copy.deepcopy(state.observe())
    before_bytes = _state_bytes(state)
    projection_path = trial["authority"].journal_root / "active-projection.json"
    before_projection = projection_path.read_bytes() if projection_path.exists() else None
    if defect == "retained_native_sha":
        record = copy.deepcopy(trial["record"])
        row = record["qualification_evidence"]["dependency_observation"]["native_executables"][0]
        row["sha256"] = _different_sha(row["sha256"])
        _rehash_record(record)
        # Static shape/bindings are valid; fresh observation must reject this report.
        assert trial["authority"]._validate_record(record) == record
        _write_json(trial["authority"]._record_path(record["candidate_build_id"]), record)
        reason = "observation differs from qualification"
    else:
        def failed_observer(component_request, **kwargs):
            assert component_request == trial["request"]["component_request"]
            verify_mixed_dependency_requirements(component_request, **kwargs)
            raise ValueError("simulated native byte mismatch")

        monkeypatch.setattr(lifecycle_module, "observe_mixed_runtime_dependencies", failed_observer)
        reason = "running mixed dependencies differ"
    with pytest.raises(RootfsComponentLifecycleConflict, match=reason):
        _trial_reconcile(trial, suffix="rejected", authority=trial["factory"]())
    assert state.observe() == before_state
    assert _state_bytes(state) == before_bytes
    assert (projection_path.read_bytes() if projection_path.exists() else None) == before_projection
    if defect == "retained_native_sha":
        assert len(trial["calls"]) == 1 + int(reconciled_before)
