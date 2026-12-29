"""Tests for Full Auto Policy v87 (apps.actions), 48 KiB UTF-8 payloads (discovery 145), and Omni worker_unload."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
import json
from pathlib import Path
import time
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import (
    ApplicationCapabilityStatus,
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
    ApplicationServiceRegistry,
    load_application_service_catalog,
)
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import (
    MediatedApplicationServiceCatalog,
    _all_tool_projections,
    _tool_definition,
    application_service_tool_catalog,
)
from agent_rocko.mediated_tool_builtin import (
    default_mediated_tool_registry,
    tool_discovery_version_for_binding,
)
from agent_rocko.mediated_tool_contracts import (
    TOOL_DISCOVERY_SCHEMA_VERSIONS,
    MediatedToolApproval,
    MediatedToolApprovalRequired,
    MediatedToolExecutionError,
    MediatedToolInvalidArguments,
    MediatedToolPermissionDenied,
)
from agent_rocko.model_provider import ModelRoute
from agent_rocko.omni_application_services import (
    build_omni_management_application_service_binding,
)
from agent_rocko.optional_components import OptionalComponentStateAuthority
from agent_rocko.structured_application_inputs import (
    APPS_LARGE_PAYLOAD_BYTES,
    APPS_LARGE_PAYLOAD_CAPABILITIES,
    APPS_LARGE_PAYLOAD_DISCOVERY,
    VME_LARGE_PAYLOAD_BYTES,
    structured_payload_limit,
    uses_utf8_byte_payload_limit,
)
from agent_rocko.task_execution_authorization import (
    _ACTIONS_V86,
    _ACTIONS_V87,
    _LIFECYCLE_ACTIONS,
    _POLICY_VERSION,
    policy_actions_for_version,
)
from .test_full_auto_stop_switches import AT, _in_worker
from .test_mediated_tool_execution import _environment, _executor
from .test_omni_engine_catalog import _GenericManager, _installed_core_state
from .test_task_execution_authorization import USER, grant, invocation, task  # noqa: F401


ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = ROOT / "config" / "product" / "application-services.json"


def _ready_status(capability_id: str) -> ApplicationCapabilityStatus:
    return ApplicationCapabilityStatus(
        capability_id,
        "available",
        "ready",
        "verified",
        True,
        reason="test fixture",
        observed_at_unix_ns=time.time_ns(),
    )


def _exact_utf8_payload(base: dict, field: str, target_bytes: int, *, fill_char: str = "a") -> dict:
    probe = {**base, field: ""}
    overhead = len(
        json.dumps(probe, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )
    remaining = target_bytes - overhead
    assert remaining >= 0
    char_bytes = len(fill_char.encode("utf-8"))
    count = remaining // char_bytes
    pad = remaining - count * char_bytes
    payload = {**base, field: (fill_char * count) + ("x" * pad)}
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    assert len(encoded) == target_bytes, (len(encoded), target_bytes)
    return payload


def _service_registry_for_capabilities(capabilities: tuple[str, ...], handlers: dict):
    defs = {item.capability_id: item for item in load_application_service_catalog(CATALOG_PATH)}
    registry = ApplicationServiceRegistry()
    for capability in capabilities:
        registry.register(defs[capability], handlers[capability], lambda c=capability: _ready_status(c))
    registry.freeze()
    return registry


def _chat_env(tmp_path: Path, *, policy_version: str = "2.170.0"):
    env = _environment(tmp_path)
    policy = replace(default_harness_routing_policy(), version=policy_version)
    return replace(
        env,
        binding=policy.bind("chat", env.binding.route, core_system_prompt="Agent Rocko test"),
    )


# ---------------------------------------------------------------------------
# 1. Discovery 145 / policy 2.170.0 and 49,152-byte UTF-8 payloads for apps.actions
# ---------------------------------------------------------------------------


def test_discovery_145_and_policy_2_170_0_gating():
    assert APPS_LARGE_PAYLOAD_CAPABILITIES == frozenset({"apps.actions"})
    assert APPS_LARGE_PAYLOAD_DISCOVERY == 145
    assert APPS_LARGE_PAYLOAD_BYTES == 49152
    assert 145 in TOOL_DISCOVERY_SCHEMA_VERSIONS
    assert TOOL_DISCOVERY_SCHEMA_VERSIONS[145] == "1.9.0"

    base_policy = default_harness_routing_policy()
    route = ModelRoute("openai", "http://127.0.0.1:8080/v1", "test-model", "local_only")
    for policy_version, expected_discovery in (
        ("2.170.0", 145),
        ("2.169.0", 144),
        ("2.168.0", 143),
        ("2.167.0", 142),
    ):
        binding = replace(base_policy, version=policy_version).bind(
            "chat", route, core_system_prompt="discovery gating test"
        )
        assert tool_discovery_version_for_binding(binding) == expected_discovery

    assert uses_utf8_byte_payload_limit("apps.actions", discovery_version=145) is True
    assert uses_utf8_byte_payload_limit("apps.actions", discovery_version=144) is False
    assert structured_payload_limit("apps.actions", "external_effect", discovery_version=145) == 49152
    assert structured_payload_limit("apps.actions", "external_effect", discovery_version=144) == 4096
    assert structured_payload_limit("apps.read", "read_only", discovery_version=145) == 4096
    assert structured_payload_limit("vme.projects", "external_effect", discovery_version=145) == VME_LARGE_PAYLOAD_BYTES
    assert structured_payload_limit("vme.timeline", "external_effect", discovery_version=145) == VME_LARGE_PAYLOAD_BYTES


def test_discovery_144_stays_byte_identical_and_145_updates_only_apps_actions_and_omni_manage():
    defs = list(load_application_service_catalog(CATALOG_PATH))
    all_ids = tuple(sorted(d.capability_id for d in defs))
    changed_ids = set()
    for defn in defs:
        p144 = _all_tool_projections(defn, all_ids, "capsule/rocko", discovery_version=144)
        p145 = _all_tool_projections(defn, all_ids, "capsule/rocko", discovery_version=145)
        map_144 = {tool.tool_id: tool.as_dict() for tool, _, _ in p144}
        map_145 = {tool.tool_id: tool.as_dict() for tool, _, _ in p145}
        assert set(map_144) == set(map_145)
        for tool_id in map_144:
            if map_144[tool_id] != map_145[tool_id]:
                changed_ids.add(tool_id)
    assert changed_ids == {
        "application.apps.actions",
        "application.omni.manage",
        "application.orchestrators.create_workflow",
        "application.orchestrators.create_operation",
        "application.orchestrators.capture_skill_candidate",
    }

    defs_by_id = {d.capability_id: d for d in defs}
    pre_145 = _tool_definition(defs_by_id["apps.actions"], discovery_version=145)
    assert pre_145.argument_schema["properties"]["payload_json"]["maxLength"] == 49152
    pre_144 = _tool_definition(defs_by_id["apps.actions"], discovery_version=144)
    assert pre_144.argument_schema["properties"]["payload_json"]["maxLength"] == 4096

    apps_145 = _all_tool_projections(
        defs_by_id["apps.actions"], all_ids, "capsule/rocko", discovery_version=145
    )[0][0]
    assert "49152 serialized UTF-8 bytes" in apps_145.argument_schema["properties"]["payload"]["description"]
    assert "49152 serialized UTF-8 bytes" in apps_145.description
    for action_name in ("invoke", "start_job", "cancel_job", "promote_artifact", "relative_path"):
        assert action_name in apps_145.description

    omni_145 = next(
        tool
        for tool, _, _ in _all_tool_projections(
            defs_by_id["omni.manage"], all_ids, "capsule/rocko", discovery_version=145
        )
        if tool.tool_id == "application.omni.manage"
    )
    assert '"action":"worker_unload"' in omni_145.description
    assert '"confirmation":"unload:<worker_id>"' in omni_145.description
    assert "omni.confirmation_required" in omni_145.description


def test_apps_actions_accepts_large_raea_tsx_payload_at_145_and_rejects_over_limit(tmp_path: Path):
    received: list[dict] = []

    def apps_handler(_ctx, payload):
        received.append(dict(payload))
        return {"ok": True, "job": {"job_id": "job-tsx-1", "status": "queued"}}

    services = _service_registry_for_capabilities(("apps.actions",), {"apps.actions": apps_handler})
    tools_145 = default_mediated_tool_registry(
        application_tool_catalog=application_service_tool_catalog(
            services, principal_id="capsule/rocko", discovery_version=145
        ),
        discovery_version=145,
    )
    env = _chat_env(tmp_path, policy_version="2.170.0")
    executor = _executor(env, tools_145)
    tool_version = tools_145._entries["application.apps.actions"].definition.version

    # 16 KB multi-scene Raea TSX payload (well above 4096 chars).
    scene_chunk = (
        "export const Scene = () => <div className='raea-scene'>Scene payload — 日本語テスト</div>;\n"
    )
    tsx_source = scene_chunk * 180
    assert len(tsx_source.encode("utf-8")) > 16_000
    payload_16k = {
        "action": "start_job",
        "app_id": "raea-motion-studio",
        "tool": "render_composition",
        "arguments": {"tsx_source": tsx_source, "fps": 30, "duration_seconds": 12},
    }
    inv_16k = env.invocation(
        "apps-tsx-16k",
        tool_id="application.apps.actions",
        tool_version=tool_version,
        arguments={"payload": payload_16k},
    )
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(inv_16k, env.binding)
    now = time.time_ns()
    executor.approve(
        inv_16k,
        env.binding,
        MediatedToolApproval(
            "appr-apps-tsx-16k",
            inv_16k.invocation_sha256,
            "operator-test",
            now - 1_000_000,
            now + 60_000_000_000,
        ),
    )
    outcome = executor.execute(inv_16k, env.binding)
    assert outcome.receipt.status == "succeeded"
    assert received[-1]["action"] == "start_job"
    assert received[-1]["arguments"]["tsx_source"] == tsx_source

    # Exact 49,152-byte multibyte UTF-8 payload passes cleanly.
    exact_48k = _exact_utf8_payload(
        {"action": "start_job", "app_id": "raea-motion-studio", "tool": "render"},
        "tsx",
        49152,
        fill_char="\u4e2d",
    )
    inv_48k = env.invocation(
        "apps-tsx-48k",
        tool_id="application.apps.actions",
        tool_version=tool_version,
        arguments={"payload": exact_48k},
    )
    assert executor.validate_invocation_authority(inv_48k, env.binding).tool_id == "application.apps.actions"

    # Over-limit (49,153 ASCII bytes AND multibyte 54,000 bytes with <49,152 chars) fails BEFORE any card.
    over_ascii = _exact_utf8_payload(
        {"action": "start_job", "app_id": "raea-motion-studio", "tool": "render"},
        "tsx",
        49153,
        fill_char="a",
    )
    over_utf8 = _exact_utf8_payload(
        {"action": "start_job", "app_id": "raea-motion-studio", "tool": "render"},
        "tsx",
        54000,
        fill_char="\u4e2d",
    )
    assert len(json.dumps(over_utf8, ensure_ascii=False, separators=(",", ":"))) < 49152
    for inv_id, bad_payload in (("apps-over-ascii", over_ascii), ("apps-over-utf8", over_utf8)):
        bad_inv = env.invocation(
            inv_id,
            tool_id="application.apps.actions",
            tool_version=tool_version,
            arguments={"payload": bad_payload},
        )
        with pytest.raises(MediatedToolExecutionError) as err:
            executor.execute(bad_inv, env.binding)
        assert err.value.code == "invalid_arguments"
        assert "49152 UTF-8 bytes" in err.value.failure_detail
        assert [e.event_type for e in executor._events(inv_id)] == ["mediated_tool.failed"]

    # Discovery 144 still enforces the legacy 4096-char ceiling on apps.actions.
    tools_144 = default_mediated_tool_registry(
        application_tool_catalog=application_service_tool_catalog(
            services, principal_id="capsule/rocko", discovery_version=144
        ),
        discovery_version=144,
    )
    with pytest.raises(ValueError, match="limit is 4096"):
        tools_144._entries["application.apps.actions"].validate_arguments({"payload": payload_16k})


# ---------------------------------------------------------------------------
# 2. Full Auto Policy v87 for apps.actions & large payloads through authorize()
# ---------------------------------------------------------------------------


def test_policy_v87_tables_keep_v86_immutable_and_block_admin_actions():
    assert _POLICY_VERSION == 87
    assert _ACTIONS_V86["application.apps.actions"] == frozenset(
        {"invoke", "preflight", "install_preview"}
    )
    assert _ACTIONS_V87["application.apps.actions"] == frozenset(
        {"invoke", "preflight", "install_preview", "start_job", "cancel_job", "promote_artifact"}
    )
    assert policy_actions_for_version(86) is _ACTIONS_V86
    assert policy_actions_for_version(87) is _ACTIONS_V87
    forbidden = {
        "install",
        "update",
        "remove",
        "scaffold",
        "wrap_github",
        "enable",
        "disable",
        "publish",
        "publish_preview",
    }
    assert _ACTIONS_V87["application.apps.actions"].isdisjoint(forbidden)
    for tool, lifecycle in _LIFECYCLE_ACTIONS.items():
        assert not (_ACTIONS_V87.get(tool, frozenset()) & lifecycle)


def test_policy_v87_authorizes_apps_jobs_and_blocks_privileged_actions_under_full_auto(task, monkeypatch):  # noqa: F811
    monkeypatch.setattr(AT, frozenset())
    grant(task, maximum=16)

    allowed_actions = ("invoke", "preflight", "install_preview", "start_job", "cancel_job", "promote_artifact")
    blocked_actions = (
        "install",
        "update",
        "remove",
        "scaffold",
        "wrap_github",
        "enable",
        "disable",
        "publish",
        "publish_preview",
    )

    def check(scenario, document, authority):
        for action in allowed_actions:
            call = invocation(scenario, document, action, "application.apps.actions")
            approval = authority.authorize(call)
            assert approval is not None, action
            assert authority.authorize(call, previous=approval) == approval
        for action in blocked_actions:
            call = invocation(scenario, document, action, "application.apps.actions")
            assert authority.authorize(call) is None, action

    _in_worker(task, check)


def test_historical_policy_v86_grant_cannot_run_start_job_cancel_job_or_promote_artifact(task, monkeypatch):  # noqa: F811
    monkeypatch.setattr(AT, frozenset())
    monkeypatch.setattr("agent_rocko.task_execution_authorization._POLICY_VERSION", 86)
    grant(task, maximum=4)
    monkeypatch.undo()
    monkeypatch.setattr(AT, frozenset())

    def check(scenario, document, authority):
        assert authority.authorize(invocation(scenario, document, "invoke", "application.apps.actions")) is not None
        for v87_only in ("start_job", "cancel_job", "promote_artifact"):
            assert (
                authority.authorize(invocation(scenario, document, v87_only, "application.apps.actions"))
                is None
            )

    _in_worker(task, check)


def test_task_execution_authorization_respects_large_structured_payloads_for_apps_and_vme(task, monkeypatch):  # noqa: F811
    monkeypatch.setattr(AT, frozenset())
    grant(task, maximum=4)

    tsx_16k = ("export const Scene = () => <section>Raea 16KB payload — テスト</section>;\n") * 220
    assert len(tsx_16k.encode("utf-8")) > 16_000
    vme_12k = _exact_utf8_payload({"action": "apply", "project_id": "p1"}, "commands_note", 12_000)

    def check(scenario, document, authority):
        # 16 KB structured payload on application.apps.actions passes Full Auto authorize()!
        apps_call = invocation(scenario, document, "start_job", "application.apps.actions")
        apps_call.arguments = {
            "payload": {
                "action": "start_job",
                "app_id": "raea-motion-studio",
                "tool": "render_composition",
                "arguments": {"tsx_source": tsx_16k},
            }
        }
        apps_approval = authority.authorize(apps_call)
        assert apps_approval is not None
        assert authority.authorize(apps_call, previous=apps_approval) == apps_approval

        # 12 KB structured payload on application.vme.timeline also passes Full Auto authorize()!
        vme_call = invocation(scenario, document, "apply", "application.vme.timeline")
        vme_call.arguments = {"payload": vme_12k}
        vme_approval = authority.authorize(vme_call)
        assert vme_approval is not None

        # >49,152 UTF-8 bytes is still rejected cleanly by authorize().
        over_call = invocation(scenario, document, "start_job", "application.apps.actions")
        over_call.arguments = {
            "payload": _exact_utf8_payload(
                {"action": "start_job", "app_id": "raea", "tool": "render"},
                "tsx",
                49153,
            )
        }
        with pytest.raises(MediatedToolInvalidArguments):
            authority.authorize(over_call)

        # Ordinary 4096-capped tools still enforce 4096 inside authorize().
        comfy_over = invocation(scenario, document, "submit", "application.comfy.workflows")
        comfy_over.arguments = {"payload": {"action": "submit", "note": "x" * 5000}}
        with pytest.raises(MediatedToolInvalidArguments):
            authority.authorize(comfy_over)

    _in_worker(task, check)


# ---------------------------------------------------------------------------
# 3. Omni worker_unload confirmation pre-card validation & structured receipt
# ---------------------------------------------------------------------------


def test_omni_manage_worker_unload_confirmation_validated_before_card_and_succeeds_with_receipt(
    tmp_path: Path,
):
    manager = _GenericManager()
    binding = build_omni_management_application_service_binding(
        component_state=_installed_core_state(tmp_path),
        generic_manager=manager,
        device_provider=lambda: [],
        memory_provider=lambda: 32768,
    )
    worker_id = "omni.qwen_omni_3b.visuals-1"
    svc_ctx = ApplicationServiceContext(
        "omni-setup",
        ApplicationPrincipal.internal("operator-one", ("omni:manage",)),
    )
    binding.handler(
        svc_ctx,
        {
            "action": "worker_start",
            "engine_id": "qwen_omni_3b",
            "variant_id": "base",
            "instance_id": "visuals-1",
            "placement": {
                "mode": "single",
                "primary_device": "cpu",
                "cpu_memory_mb": 16384,
            },
        },
    )
    binding.handler(
        svc_ctx,
        {
            "action": "worker_load",
            "worker_id": worker_id,
            "request": {},
            "confirmation": f"load:{worker_id}",
        },
    )

    services = _service_registry_for_capabilities(("omni.manage",), {"omni.manage": binding.handler})
    tools_145 = default_mediated_tool_registry(
        application_tool_catalog=application_service_tool_catalog(
            services, principal_id="capsule/rocko", discovery_version=145
        ),
        discovery_version=145,
    )
    env = _chat_env(tmp_path, policy_version="2.170.0")
    executor = _executor(env, tools_145)
    tool_version = tools_145._entries["application.omni.manage"].definition.version

    # Missing confirmation is refused BEFORE any approval card is raised, naming the exact confirmation string!
    missing_conf = env.invocation(
        "omni-unload-no-conf",
        tool_id="application.omni.manage",
        tool_version=tool_version,
        arguments={"payload": {"action": "worker_unload", "worker_id": worker_id}},
    )
    with pytest.raises(MediatedToolExecutionError) as refused:
        executor.execute(missing_conf, env.binding)
    assert refused.value.code == "invalid_arguments"
    refused_message = json.loads(refused.value.failure_detail)["message"]
    assert f'"confirmation": "unload:{worker_id}"' in refused_message
    assert [e.event_type for e in executor._events("omni-unload-no-conf")] == ["mediated_tool.failed"]

    # With exact confirmation, card is raised, and approving succeeds on the first try with structured receipt!
    valid_unload = env.invocation(
        "omni-unload-ok",
        tool_id="application.omni.manage",
        tool_version=tool_version,
        arguments={
            "payload": {
                "action": "worker_unload",
                "worker_id": worker_id,
                "confirmation": f"unload:{worker_id}",
            }
        },
    )
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(valid_unload, env.binding)
    now = time.time_ns()
    executor.approve(
        valid_unload,
        env.binding,
        MediatedToolApproval(
            "appr-omni-unload",
            valid_unload.invocation_sha256,
            "operator-test",
            now - 1_000_000,
            now + 60_000_000_000,
        ),
    )
    outcome = executor.execute(valid_unload, env.binding)
    assert outcome.receipt.status == "succeeded"
    receipt = outcome.result["result"]
    assert receipt["schema_version"] == 1
    assert receipt["action"] == "worker_unload"
    assert receipt["worker_id"] == worker_id
    assert receipt["unloaded"] is True
    assert receipt["replayed"] is False
    assert isinstance(receipt["status"], Mapping)
    assert receipt["status"]["worker_id"] == worker_id
    assert receipt["status"]["state"] == "ready"


def test_omni_worker_unload_fails_closed_when_manager_returns_unverified_receipt(tmp_path: Path):
    class _EmptyUnloadManager(_GenericManager):
        def unload(self, worker_id):
            self.calls.append(("unload", worker_id))
            return {}

    manager = _EmptyUnloadManager()
    binding = build_omni_management_application_service_binding(
        component_state=_installed_core_state(tmp_path),
        generic_manager=manager,
        device_provider=lambda: [],
        memory_provider=lambda: 32768,
    )
    ctx = ApplicationServiceContext(
        "omni-empty",
        ApplicationPrincipal.internal("operator-one", ("omni:manage",)),
    )
    with pytest.raises(ApplicationServiceError) as err:
        binding.handler(
            ctx,
            {
                "action": "worker_unload",
                "worker_id": "omni.qwen_omni_3b.w1",
                "confirmation": "unload:omni.qwen_omni_3b.w1",
            },
        )
    assert err.value.status == 503
    assert err.value.code == "omni.unload_unverified"


def test_omni_worker_unload_stays_card_gated_by_default_and_lifts_only_with_runtime_stops(
    task, monkeypatch
):  # noqa: F811
    # Default Full auto keeps worker_unload card-gated (matching test_full_auto_lifecycle_safety).
    monkeypatch.setattr(AT, frozenset())
    grant(task, maximum=4)

    def check_default(scenario, document, authority):
        call = invocation(scenario, document, "worker_unload", "application.omni.manage")
        call.arguments = {
            "payload": {
                "action": "worker_unload",
                "worker_id": "omni.ace_step.w1",
                "confirmation": "unload:omni.ace_step.w1",
            }
        }
        assert authority.authorize(call) is None
        with pytest.raises(MediatedToolPermissionDenied, match="explicit approval"):
            authority.authorize(call, previous=object())

    _in_worker(task, check_default)


def test_omni_worker_unload_runs_under_full_auto_only_when_runtime_stops_switch_is_enabled(
    task, monkeypatch
):  # noqa: F811
    monkeypatch.setattr(AT, frozenset({"runtime_stops"}))
    grant(task, maximum=4)

    def check_switched(scenario, document, authority):
        call = invocation(scenario, document, "worker_unload", "application.omni.manage")
        call.arguments = {
            "payload": {
                "action": "worker_unload",
                "worker_id": "omni.ace_step.w1",
                "confirmation": "unload:omni.ace_step.w1",
            }
        }
        approval = authority.authorize(call)
        assert approval is not None
        assert authority.authorize(call, previous=approval) == approval

    _in_worker(task, check_switched)
