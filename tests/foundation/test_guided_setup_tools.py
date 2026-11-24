"""Guided setup uses the real settings authority and ordinary tool approval."""
import json
import time

import pytest

from agent_rocko.application_services import (ApplicationServiceRegistry, ApplicationServiceContext,
    ApplicationPrincipal, build_application_service_registry)
from agent_rocko.endpoint_configuration_service import EndpointConfigurationManager, handle_endpoint_configuration
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.provider_credentials import ProviderCredentialAuthority
from .test_mediated_application_services import _specialist_service, _status
from .test_orchestrator_fabric import _mediated_chat_fabric, _ToolExecutor


def _registry(version, calls):
    return default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        _specialist_service("models.fleet", calls), principal_id="capsule/rocko",
        discovery_version=version), discovery_version=version)


@pytest.mark.parametrize("version", [1, 45, 46])
def test_setup_actions_are_versioned_and_secrets_never_enter_model_tools(tmp_path, version):
    calls = []
    registry = _registry(version, calls)
    tool_version = "1.1.0" if version == 46 else "1.0.0"
    read = registry.resolve("application.models.fleet", tool_version)
    effect = registry.resolve("application.models.fleet.effects", tool_version)
    context = MediatedToolContext(workspace_root=tmp_path, operation_id="setup", workload_id="setup",
        invocation_id="call", lease_id="lease", fencing_token=1, started_at_ns=time.time_ns())
    assert not read.definition.approval_required and read.definition.effect == "read_only"
    assert effect.definition.approval_required and effect.definition.effect == "external_effect"
    for action, expected_tool in (("cli.auth.status", read), ("endpoints.models", effect),
                                  ("endpoints.harness_save", effect)):
        for tool in (read, effect):
            args = {"payload_json": json.dumps({"action": action})}
            if version == 46 and tool is expected_tool:
                tool.handler(context, args)
            else:
                with pytest.raises(ValueError, match="not permitted"):
                    tool.handler(context, args)
    for action in ("cli.auth.start", "cli.auth.complete", "cli.auth.cancel", "endpoints.credential_save"):
        for tool in (read, effect):
            with pytest.raises(ValueError, match="not permitted"):
                tool.handler(context, {"payload_json": json.dumps({"action": action})})
    assert len(calls) == (3 if version == 46 else 0)


def test_model_settings_change_waits_for_exact_approval_then_replays_without_mutation(tmp_path):
    manager = EndpointConfigurationManager(tmp_path / "settings", ProviderCredentialAuthority(tmp_path / "keys"),
                                           provider_limits={})
    settings = manager.harness_settings.snapshot()["settings"]
    settings = {**settings, "lm_studio": {"endpoint": "http://127.0.0.1:1234", "windows_python": ""}}
    payload = {"action": "endpoints.harness_save", "settings": settings,
               "expected_revision": 0, "command_id": "setup-lmstudio"}
    worker = _ToolExecutor((("Proposing LM Studio setup.", (ModelToolCall("setup", "application_models_fleet_effects",
        {"payload": payload}),)), ("Saved; a restart is needed.", ())))
    fabric, broker, _ = _mediated_chat_fabric(tmp_path / "fabric", worker)
    services = ApplicationServiceRegistry()
    services.declare(_specialist_service("models.fleet", []).definition("models.fleet"))
    services.bind("models.fleet", lambda ctx, body: handle_endpoint_configuration(manager, ctx, body),
                  lambda: _status("models.fleet"))
    services.freeze()
    fabric.reconcile_capabilities(services)
    prompt = "Configure the saved LM Studio server; do not load anything."
    waiting = fabric.chat(capsule_id="rocko", request_id="setup", prompt=prompt)
    assert waiting["status"] == "waiting_approval"
    assert manager.harness_settings.snapshot()["revision"] == 0
    pending = waiting["pause"]["details"]["tool"]["pending"]
    assert pending["invocation"]["tool_id"] == "application.models.fleet.effects"
    control = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    approved = control.invoke("orchestrators.chat", ApplicationServiceContext("setup-control",
        ApplicationPrincipal.internal("user", ("orchestrators:chat",))),
        {"action": "approve", "capsule_id": "rocko", "request_id": "setup",
         "invocation_id": pending["invocation"]["invocation_id"],
         "expected_invocation_sha256": pending["invocation_sha256"], "approval_id": "setup-approved",
         "expires_at_ns": time.time_ns() + 30_000_000_000})
    assert approved.ok
    result = fabric.chat(capsule_id="rocko", request_id="setup", prompt=prompt)
    assert result["status"] == "completed"
    saved = manager.harness_settings.snapshot()
    assert saved["revision"] == 1 and saved["settings"] == settings
    assert len(worker.requests) == 2
    assert fabric.chat(capsule_id="rocko", request_id="setup", prompt=prompt)["status"] == "completed"
    assert manager.harness_settings.snapshot() == saved and len(worker.requests) == 2
    assert broker.snapshot()["active_count"] == 0
