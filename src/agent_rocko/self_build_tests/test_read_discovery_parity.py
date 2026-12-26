"""Regression tests for history.read, artifacts.read, and settings.read discovery parity."""

from __future__ import annotations

from pathlib import Path
import tempfile

from agent_rocko.api_contracts import (
    MANIFEST_FILENAME,
    OPENAPI_FILENAME,
    _load_generated_document,
    generate_api_manifest,
    generate_openapi_document,
    load_api_examples,
)
from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.orchestrator_read_actions import HISTORY_READ_ACTIONS
from agent_rocko.product_application_services import (
    build_core_product_application_services,
)
from agent_rocko.product_artifacts import ARTIFACTS_READ_ACTIONS, ProductArtifactStore
from agent_rocko.settings_application_services import (
    build_settings_application_service_bindings,
)
from agent_rocko.settings_authority import SettingsAuthority
from agent_rocko.settings_contracts import SETTINGS_READ_ACTIONS


def _context(principal_id: str, scopes: tuple[str, ...]) -> ApplicationServiceContext:
    return ApplicationServiceContext(
        request_id=f"req-{principal_id}",
        principal=ApplicationPrincipal(
            principal_id=principal_id,
            transport="http",
            authenticated=True,
            remote=False,
            scopes=scopes,
        ),
    )


def test_artifacts_read_capabilities_and_unsupported_action_parity() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        store = ProductArtifactStore(Path(tmp_dir) / "artifacts")
        registry = build_core_product_application_services(
            lambda: {"ok": True}, artifact_store=store
        )
        ctx = _context("rocko", ("artifacts:read",))

        caps = registry.invoke("artifacts.read", ctx, {"action": "capabilities"})
        assert caps.ok and caps.status == 200
        assert set(caps.result) == {"actions"}
        assert tuple(caps.result["actions"]) == ARTIFACTS_READ_ACTIONS

        extra = registry.invoke(
            "artifacts.read", ctx, {"action": "capabilities", "unexpected": "x"}
        )
        assert extra.status == 400 and extra.error_code == "artifacts.invalid_request"

        bad = registry.invoke("artifacts.read", ctx, {"action": "not_an_artifact_action"})
        assert bad.status == 400 and bad.error_code == "artifacts.action_unsupported"
        expected_suffix = f"Supported actions: {', '.join(caps.result['actions'])}"
        assert (bad.error_message or "").endswith(expected_suffix)

        no_scope = registry.invoke(
            "artifacts.read", _context("rocko", ()), {"action": "capabilities"}
        )
        assert no_scope.status == 403 and no_scope.error_code == "capability.forbidden"


def test_settings_read_capabilities_and_authorization() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        authority = SettingsAuthority(Path(tmp_dir) / "settings.sqlite3")
        registry = build_application_service_registry(
            build_settings_application_service_bindings(authority)
        )
        ctx = _context("user:user", ("settings:read",))

        caps = registry.invoke("settings.read", ctx, {"action": "capabilities"})
        assert caps.ok and caps.status == 200
        assert set(caps.result) == {"actions"}
        assert tuple(caps.result["actions"]) == SETTINGS_READ_ACTIONS == ("capabilities",)

        extra = registry.invoke(
            "settings.read", ctx, {"action": "capabilities", "scopes": ["user:user"]}
        )
        assert extra.status == 400 and extra.error_code == "settings.invalid_request"

        bad = registry.invoke("settings.read", ctx, {"action": "not_a_settings_action"})
        assert bad.status == 400 and bad.error_code == "settings.invalid_request"
        expected_suffix = f"Supported actions: {', '.join(caps.result['actions'])}"
        assert (bad.error_message or "").endswith(expected_suffix)

        no_scope = registry.invoke(
            "settings.read", _context("user:user", ()), {"action": "capabilities"}
        )
        assert no_scope.status == 403 and no_scope.error_code == "capability.forbidden"

        foreign_scope = registry.invoke(
            "settings.read",
            _context("capsule/other", ("settings:read",)),
            {"view": "effective", "scopes": ["user:user"]},
        )
        assert foreign_scope.status == 403 and foreign_scope.error_code == "settings.scope_forbidden"


def test_history_artifacts_settings_openapi_and_manifest_parity() -> None:
    assert len(HISTORY_READ_ACTIONS) == 23
    assert {
        "memory_usage", "memory_cleanup_preview", "memory_cleanup_policy",
        "shared_lessons_search", "shared_lessons_facets", "shared_lessons_policy",
        "mine_skills",
        "distill_skills_preview", "role_packs_list", "role_packs_seasoning", "role_packs_search_github",
    } <= set(HISTORY_READ_ACTIONS)

    openapi = generate_openapi_document()

    history_params = {
        p["name"]: p
        for p in openapi["paths"]["/api/v1/history"]["get"]["parameters"]
        if "name" in p
    }
    assert history_params["action"]["schema"]["enum"] == list(HISTORY_READ_ACTIONS)

    curation_params = {
        p["name"]: p
        for p in openapi["paths"]["/api/v1/artifacts/curation"]["get"]["parameters"]
        if "name" in p
    }
    assert curation_params["action"]["schema"]["enum"] == list(ARTIFACTS_READ_ACTIONS)
    assert curation_params["action"]["schema"]["default"] == "curation_page"

    artifact_by_id_params = {
        p["name"]: p
        for p in openapi["paths"]["/api/v1/artifacts/{artifact_id}"]["get"]["parameters"]
        if "name" in p
    }
    assert "action" not in artifact_by_id_params

    settings_params = {
        p["name"]: p
        for p in openapi["paths"]["/api/v1/settings"]["get"]["parameters"]
        if "name" in p
    }
    assert settings_params["action"]["schema"]["enum"] == list(SETTINGS_READ_ACTIONS)
    assert settings_params["scopes"]["required"] is False

    examples_doc = load_api_examples()
    examples = {item["id"]: item for item in examples_doc["examples"]}
    assert examples["history-read-capabilities"]["capability_id"] == "history.read"
    assert examples["history-read-capabilities"]["path"] == "/api/v1/history"
    assert examples["history-read-capabilities"]["query"] == {"action": "capabilities"}
    assert examples["artifacts-read-capabilities"]["capability_id"] == "artifacts.read"
    assert examples["artifacts-read-capabilities"]["path"] == "/api/v1/artifacts/curation"
    assert examples["artifacts-read-capabilities"]["query"] == {"action": "capabilities"}
    assert examples["settings-read-capabilities"]["capability_id"] == "settings.read"
    assert examples["settings-read-capabilities"]["path"] == "/api/v1/settings"
    assert examples["settings-read-capabilities"]["query"] == {"action": "capabilities"}

    committed_openapi = _load_generated_document(OPENAPI_FILENAME)
    committed_manifest = _load_generated_document(MANIFEST_FILENAME)
    expected_manifest = generate_api_manifest(openapi, examples_doc)
    assert committed_openapi == openapi
    assert committed_manifest["openapi"] == expected_manifest["openapi"]
    assert committed_manifest["examples"] == expected_manifest["examples"]


def test_contracts_read_unsupported_action_error_lists_guide() -> None:
    from agent_rocko.api_contracts import build_api_contract_application_service_binding
    from agent_rocko.application_services import ApplicationServiceError

    binding = build_api_contract_application_service_binding()
    try:
        binding.handler(_context("user/local", ("contracts:read",)), {"action": "bogus_action"})
    except ApplicationServiceError as error:
        assert error.code == "contracts.invalid_request"
        assert error.status == 400
        assert "guide" in error.message
        return
    raise AssertionError("Expected contracts.invalid_request for unsupported action")


def test_logs_and_observability_capabilities_parity() -> None:
    import tempfile
    from pathlib import Path
    from agent_rocko.log_application_services import (
        ACTIONS as LOG_ACTIONS,
        build_log_application_service_binding,
    )
    from agent_rocko.observability import (
        ObservabilityAuthority,
        build_observability_application_service_bindings,
    )
    from agent_rocko.operation_debug_log import OperationDebugLog

    assert "capabilities" in LOG_ACTIONS
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        log_binding = build_log_application_service_binding(OperationDebugLog(tmp_path / "ops.jsonl"))
        log_caps = log_binding.handler(_context("user/local", ("logs:read",)), {"action": "capabilities"})
        authority = ObservabilityAuthority(tmp_path / "obs.sqlite3")
        obs_binding, res_binding = build_observability_application_service_bindings(authority)
        obs_caps = obs_binding.handler(_context("user/local", ("observability:read",)), {"action": "capabilities"})
        res_caps = res_binding.handler(_context("user/local", ("resources:read",)), {"action": "capabilities"})
    assert log_caps["actions"] == list(LOG_ACTIONS)
    assert log_caps["read_only"] is True
    assert obs_caps["actions"] == [
        "capabilities", "collectors", "events", "logs", "query", "snapshot", "storage", "trace"
    ]
    assert res_caps["actions"] == ["capabilities", "events", "hardware", "host", "snapshot"]

    openapi = generate_openapi_document()
    logs_params = {
        p["name"]: p
        for p in openapi["paths"]["/api/v1/logs"]["get"]["parameters"]
        if "name" in p
    }
    assert logs_params["action"]["schema"]["enum"] == list(LOG_ACTIONS)
    assert logs_params["action"]["schema"]["default"] == "records"
