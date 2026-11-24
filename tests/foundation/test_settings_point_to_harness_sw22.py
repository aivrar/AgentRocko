"""sw22 (the user's decision 8, 2026-11-16): asked to set the near-limit choice, Rocko tried the generic Settings
service about 20 times and never learned where AR's own settings live. Every refusal of that service for a scope, view
or action it does not hold, and its tool use text, now say it: read with models.fleet endpoints.status, save with
endpoints.harness_save. A setting only the person may change keeps its plain refusal there."""
from __future__ import annotations

from dataclasses import replace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError
from agent_rocko.cli_route_spread import NEAR_LIMIT_CHOICES
from agent_rocko.endpoint_configuration_service import EndpointConfigurationManager, handle_endpoint_configuration
from agent_rocko.harness_settings import PERSON_ONLY_SETTINGS
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.provider_credentials import ProviderCredentialAuthority
from agent_rocko.settings_application_services import (
    HARNESS_SETTINGS_ELSEWHERE, build_settings_application_service_bindings,
)
from agent_rocko.settings_authority import SettingsAuthority
from .test_mediated_application_services import _specialist_service

SCOPES = ("settings:manage", "settings:read")


def _bindings(tmp_path):
    return {binding.capability_id: binding.handler
            for binding in build_settings_application_service_bindings(SettingsAuthority(tmp_path / "settings"))}


def _context(principal_id="alice", **kwargs):
    return ApplicationServiceContext("sw22-request", ApplicationPrincipal.internal(principal_id, SCOPES), **kwargs)


def _refusal(handler, context, payload):
    with pytest.raises(ApplicationServiceError) as refused:
        handler(context, payload)
    return refused.value


@pytest.mark.parametrize(("capability", "payload", "code"), [
    ("settings.read", {"scopes": ["harness:agent-rocko"]}, "settings.invalid_request"),  # A kind it does not hold.
    ("settings.read", {"scopes": ["app:harness"]}, "settings.scope_forbidden"),  # A scope it does not hold.
    ("settings.read", {"scopes": ["user:bob"]}, "settings.scope_forbidden"),  # Another person's scope.
    ("settings.read", {"scopes": ["near limit"]}, "settings.invalid_request"),  # Not a scope token at all.
    ("settings.read", {"view": "harness"}, "settings.invalid_request"),  # No scopes.
    ("settings.read", {"view": "harness", "scopes": ["user:alice"]}, "settings.invalid_request"),  # A view.
    ("settings.manage", {"action": "harness_save"}, "settings.action_unsupported"),  # An action (sw27: its code).
    ("settings.manage", {"action": "apply", "scope": "harness:agent-rocko", "expected_revision": 0,
                         "idempotency_key": "k", "dry_run": True, "changes": []}, "settings.invalid_request"),
])
def test_each_refusal_for_what_the_service_does_not_hold_says_where_harness_settings_live(
        tmp_path, capability, payload, code):
    refused = _refusal(_bindings(tmp_path)[capability], _context(), payload)
    assert refused.code == code
    assert HARNESS_SETTINGS_ELSEWHERE in refused.message  # Whole: the transport keeps 1024 characters.


def test_its_own_requests_and_its_other_refusals_are_unchanged(tmp_path):
    handlers = _bindings(tmp_path)
    assert handlers["settings.read"](_context(), {"scopes": ["app:agent-rocko", "user:alice"]})["scope_revisions"]
    refused = _refusal(handlers["settings.read"], _context(), {"scopes": ["user:alice"], "limit": 0})
    assert refused.code == "settings.invalid_request" and HARNESS_SETTINGS_ELSEWHERE not in refused.message


def test_the_pointer_names_the_read_the_save_and_what_a_save_needs():
    for text in ('application.models.fleet {"action":"endpoints.status"}', "harness.saved.settings",
                 "application.models.fleet.effects", '"action":"endpoints.harness_save"', '"expected_revision"',
                 '"command_id"', "A save that is refused names the allowed values, so read the refusal and save again",
                 "only the person may change"):
        assert text in HARNESS_SETTINGS_ELSEWHERE, text


@pytest.mark.parametrize("capability", ["settings.read", "settings.manage"])
def test_the_settings_tools_use_text_says_where_harness_settings_live(capability):
    registry = MediatedToolRegistry()  # Each tool is built and checked here, its description's bound included.
    application_service_tool_catalog(_specialist_service(capability, []), principal_id="system",
                                     discovery_version=121).register_into(registry)
    registry.seal()
    told = [entry.definition.description for entry in registry._entries.values()]
    assert told and all(HARNESS_SETTINGS_ELSEWHERE in text for text in told)


def test_a_model_refused_by_settings_finds_and_saves_the_near_limit_choice_through_the_real_services(tmp_path):
    """From a model caller's side, no stand-in for either service: the refusal, the read it names, a refused save
    naming the allowed values, the save again, and a person-only setting's plain refusal."""
    model = _context("rocko-agent", operation_id="operation-1", mediated_workload_id="workload-1",
                     mediated_lease_id="lease-1", mediated_fencing_token=1)  # A model's mediated call, as the host makes.
    refused = _refusal(_bindings(tmp_path)["settings.read"], model, {"scopes": ["harness:agent-rocko"]})
    assert '"action":"endpoints.status"' in refused.message and "endpoints.harness_save" in refused.message

    endpoints = EndpointConfigurationManager(tmp_path / "endpoints",
                                             ProviderCredentialAuthority(tmp_path / "credentials"), provider_limits={})
    status = handle_endpoint_configuration(endpoints, model, {"action": "endpoints.status"})
    saved = status["harness"]["saved"]
    settings = {**saved["settings"], "cli_avoid_near_limit": "save it for last"}
    wrong = _refusal(lambda c, p: handle_endpoint_configuration(endpoints, c, p), model,
                     {"action": "endpoints.harness_save", "settings": settings,
                      "expected_revision": saved["revision"], "command_id": "near-limit-1"})
    assert wrong.code == "models.endpoints.invalid_request"
    assert all(choice in wrong.message for choice in NEAR_LIMIT_CHOICES)  # What "read the refusal" finds.

    settings["cli_avoid_near_limit"] = "saved_last"
    receipt = handle_endpoint_configuration(endpoints, model, {
        "action": "endpoints.harness_save", "settings": settings, "expected_revision": saved["revision"],
        "command_id": "near-limit-2"})
    assert receipt["apply_mode"] == "live" and receipt["restart_fields"] == []  # Read live: no restart.
    after = handle_endpoint_configuration(endpoints, model, {"action": "endpoints.status"})["harness"]["saved"]
    assert after["settings"]["cli_avoid_near_limit"] == "saved_last" and after["revision"] == saved["revision"] + 1

    person_only = {**after["settings"], "safety_self_install": not after["settings"].get("safety_self_install", False)}
    granted = replace(model, task_grant={"stream_id": "s", "event_id": "e", "event_hash": "a" * 64})  # setparity1
    plain = _refusal(lambda c, p: handle_endpoint_configuration(endpoints, c, p), granted,
                     {"action": "endpoints.harness_save", "settings": person_only,
                      "expected_revision": after["revision"], "command_id": "person-only-1"})
    assert plain.code == "models.endpoints.person_approval_required"
    assert plain.message == PERSON_ONLY_SETTINGS["safety_self_install"]  # Plain: no pointer, nothing added.
