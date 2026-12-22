"""Step D tests: UI <-> Master Rocko parity, named permission blends,
plan_hash-bound Approval Cards for harness_save and standing autonomous grants,
and PERSON_ONLY_SETTINGS <-> UI parity."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from agent_rocko.endpoint_configuration_service import (
    EndpointConfigurationManager,
    _handle_endpoint_configuration,
)
from agent_rocko.harness_settings import (
    PERMISSION_BLENDS,
    PERSON_ONLY_SETTINGS,
    apply_permission_blend,
    defaults as harness_defaults,
    normalize_settings,
    permission_blend_diff,
)
from agent_rocko.permission_blend_plan import (
    PARITY_INTENTIONAL_UI_ONLY_SURFACES,
    settings_plan_hash,
    standing_grant_plan_hash,
)
from agent_rocko.standing_autonomous_grants import StandingAutonomousGrantAuthority


def _manager(tmp_path: Path) -> EndpointConfigurationManager:
    return EndpointConfigurationManager(
        tmp_path / "state",
        None,
        provider_limits={},
    )


def test_permission_blends_diff_and_plan_hash_tamper_detection():
    base = harness_defaults()
    strict_cfg = apply_permission_blend(base, "strict")
    blended_cfg = apply_permission_blend(base, "blended")
    free_cfg = apply_permission_blend(base, "full_auto_free_reign")

    assert strict_cfg["orchestrator_level_default"] == "ask"
    assert blended_cfg["orchestrator_level_default"] == "ask_risky"
    assert free_cfg["orchestrator_level_default"] == "full_auto"
    assert free_cfg["full_auto_never_asks"] == "UNLOCK"

    diff = permission_blend_diff(base, free_cfg)
    assert "full_auto_never_asks" in diff["person_only_keys"]
    assert "full_auto_skip_stops" in diff["person_only_keys"]
    assert diff["requires_approval_card"] is True

    h1 = settings_plan_hash(expected_revision=0, before=base, after=free_cfg)
    h2 = settings_plan_hash(expected_revision=0, before=base, after=free_cfg)
    h_rev = settings_plan_hash(expected_revision=1, before=base, after=free_cfg)
    h_tampered = settings_plan_hash(expected_revision=0, before=base, after=blended_cfg)
    assert h1 == h2 and len(h1) == 64
    assert h1 != h_rev
    assert h1 != h_tampered

    with pytest.raises(ValueError):
        apply_permission_blend(base, "unknown_blend")
    assert len(PARITY_INTENTIONAL_UI_ONLY_SURFACES) == 4


def test_harness_save_approved_card_requires_exact_plan_hash_and_applies_blend(tmp_path: Path):
    mgr = _manager(tmp_path)
    before = mgr.harness_settings.snapshot()
    rev = before["revision"]
    proposed = normalize_settings(apply_permission_blend(before["settings"], "full_auto_free_reign"))
    valid_hash = settings_plan_hash(expected_revision=rev, before=before["settings"], after=proposed)

    rocko_principal = ApplicationPrincipal.internal("capsule/rocko", ("models:fleet",))

    # 1. Missing expected_plan_hash with local_ui_approved=True -> preview_required (409)
    approved_ctx = ApplicationServiceContext(
        "req-card-1",
        rocko_principal,
        operation_id="op-card-1",
        mediated_workload_id="w-card-1",
        mediated_lease_id="l-card-1",
        mediated_fencing_token=1,
        mediated_tool_call=True,
        local_ui_approved=True,
    )
    with pytest.raises(ApplicationServiceError) as missing_exc:
        _handle_endpoint_configuration(
            mgr,
            approved_ctx,
            {
                "action": "endpoints.harness_save",
                "settings": {},
                "permission_blend": "full_auto_free_reign",
                "expected_revision": rev,
                "command_id": "blend-missing-hash",
            },
        )
    assert missing_exc.value.status == 409
    assert missing_exc.value.code == "models.endpoints.preview_required"

    # 2. Tampered plan_hash -> preview_required (409)
    with pytest.raises(ApplicationServiceError) as tamper_exc:
        _handle_endpoint_configuration(
            mgr,
            approved_ctx,
            {
                "action": "endpoints.harness_save",
                "settings": {},
                "permission_blend": "full_auto_free_reign",
                "expected_plan_hash": "0" * 64,
                "expected_revision": rev,
                "command_id": "blend-tampered",
            },
        )
    assert tamper_exc.value.status == 409

    # 3. Unapproved capsule call with expected_plan_hash -> refused (409)
    unapproved_ctx = ApplicationServiceContext(
        "req-no-card",
        rocko_principal,
        operation_id="op-no-card",
        mediated_workload_id="w-no-card",
        mediated_lease_id="l-no-card",
        mediated_fencing_token=1,
        mediated_tool_call=True,
        local_ui_approved=False,
    )
    with pytest.raises(ApplicationServiceError) as unapproved_exc:
        _handle_endpoint_configuration(
            mgr,
            unapproved_ctx,
            {
                "action": "endpoints.harness_save",
                "settings": {},
                "permission_blend": "full_auto_free_reign",
                "expected_plan_hash": valid_hash,
                "expected_revision": rev,
                "command_id": "blend-unapproved",
            },
        )
    assert unapproved_exc.value.status == 409

    # 4. Approved card with exact matching plan_hash succeeds and bumps revision by 1!
    ok = _handle_endpoint_configuration(
        mgr,
        approved_ctx,
        {
            "action": "endpoints.harness_save",
            "settings": {},
            "permission_blend": "full_auto_free_reign",
            "expected_plan_hash": valid_hash,
            "expected_revision": rev,
            "command_id": "blend-apply-1",
        },
    )
    assert ok["saved"]["revision"] == rev + 1
    assert ok["saved"]["settings"]["full_auto_never_asks"] == "UNLOCK"
    assert ok["saved"]["settings"]["orchestrator_level_default"] == "full_auto"

    # 5. Replay with exact same command_id is idempotent
    replay = _handle_endpoint_configuration(
        mgr,
        approved_ctx,
        {
            "action": "endpoints.harness_save",
            "settings": {},
            "permission_blend": "full_auto_free_reign",
            "expected_plan_hash": valid_hash,
            "expected_revision": rev,
            "command_id": "blend-apply-1",
        },
    )
    assert replay["saved"]["revision"] == rev + 1


@pytest.mark.parametrize(
    "key,patch",
    [
        ("safety_self_install", {"safety_self_install": True}),
        ("full_auto_skip_stops", {"full_auto_skip_stops": ["research"]}),
        ("full_auto_never_asks", {"full_auto_never_asks": "UNLOCK"}),
        ("unrestricted_browser", {"unrestricted_browser": True}),
        ("windows_python", {"lm_studio": {"endpoint": "http://127.0.0.1:1234", "windows_python": "/mnt/e/Python/python.exe"}}),
        ("payload_folder", {"payload_folder": r"E:\AgentRocko\payloads"}),
        ("payload_address", {"payload_address": "http://127.0.0.1:9999/payload"}),
    ],
)
def test_task_grant_never_changes_any_person_only_setting(tmp_path: Path, key: str, patch: dict):
    assert key in PERSON_ONLY_SETTINGS
    mgr = _manager(tmp_path)
    before = mgr.harness_settings.snapshot()
    merged = dict(before["settings"])
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = {**merged[k], **v}
        else:
            merged[k] = v

    grant_ctx = ApplicationServiceContext(
        "req-grant",
        ApplicationPrincipal.internal("capsule/rocko", ("models:fleet",)),
        operation_id="op-grant",
        mediated_workload_id="w-grant",
        mediated_lease_id="l-grant",
        mediated_fencing_token=1,
        mediated_tool_call=True,
        task_grant={"stream_id": "s-1", "event_id": "e-1", "event_hash": "a" * 64},
        local_ui_approved=False,
    )
    with pytest.raises(ApplicationServiceError) as exc_info:
        _handle_endpoint_configuration(
            mgr,
            grant_ctx,
            {
                "action": "endpoints.harness_save",
                "settings": merged,
                "expected_revision": before["revision"],
                "command_id": f"try-{key}",
            },
        )
    assert exc_info.value.status == 403
    assert exc_info.value.code == "models.endpoints.person_approval_required"


def test_standing_grant_from_card_requires_matching_plan_hash(tmp_path: Path):
    from agent_rocko.task_execution_authorization import TaskExecutionAuthorization
    from .test_orchestration_workflow import _Scenario
    fabric = _Scenario(tmp_path).fabric
    authority = StandingAutonomousGrantAuthority(
        TaskExecutionAuthorization(SimpleNamespace(controller=SimpleNamespace(fabric=fabric)))
    )
    rocko = ApplicationPrincipal.internal("capsule/rocko", ("orchestrators:manage",))

    params = dict(
        capsule_id="rocko",
        max_daily_effects=4,
        max_effects_per_wake=2,
        lifetime_seconds=3600,
        expires_at_ns=None,
        allowed_trigger_kinds=("schedule",),
        allowed_sender_ids=(),
        allowed_tools=("application.orchestrators.create_workflow",),
        note="Approved from chat card",
    )
    good_hash = standing_grant_plan_hash(**params)

    # Unapproved card refused
    with pytest.raises(PermissionError):
        authority.grant_from_card(
            rocko,
            approval=SimpleNamespace(local_ui_approved=False, expected_plan_hash=good_hash, task_grant=None),
            command_id="sg-card-1",
            **params,
        )

    # Task grant refused
    with pytest.raises(PermissionError):
        authority.grant_from_card(
            rocko,
            approval=SimpleNamespace(local_ui_approved=True, expected_plan_hash=good_hash, task_grant={"id": "t1"}),
            command_id="sg-card-1",
            **params,
        )

    # Mismatched hash refused
    with pytest.raises(PermissionError):
        authority.grant_from_card(
            rocko,
            approval=SimpleNamespace(local_ui_approved=True, expected_plan_hash="f" * 64, task_grant=None),
            command_id="sg-card-1",
            **params,
        )

    # Exact approved card succeeds!
    grant = authority.grant_from_card(
        rocko,
        approval=SimpleNamespace(local_ui_approved=True, expected_plan_hash=good_hash, task_grant=None),
        command_id="sg-card-1",
        **params,
    )
    assert grant["capsule_id"] == "rocko"
    assert grant["max_daily_effects"] == 4
    assert grant["status"] == "active"


def test_person_only_settings_ui_parity():
    ui_path = Path(__file__).resolve().parents[2] / "src" / "agent_rocko" / "ui" / "conversation-client.js"
    ui_text = ui_path.read_text(encoding="utf-8")
    for key in PERSON_ONLY_SETTINGS:
        assert key in ui_text, f"PERSON_ONLY_SETTINGS key {key!r} missing from conversation-client.js"
    for blend_name in PERMISSION_BLENDS:
        assert blend_name in ui_text, f"PERMISSION_BLENDS key {blend_name!r} missing from conversation-client.js"
