"""sw27 (the card before the refusal): asked to set a harness setting, Rocko called application.settings.manage with
a harness_save payload; AR raised an approval card, the person approved it, and only then was the call refused as
something that tool does not do. Now settings.manage states its actions beside its dispatcher, and a service may
state the words its own refusal carries: the check before the card refuses the call with them, so nobody is asked
to approve a call that cannot run. Real settings service and real mediated execution path."""
from __future__ import annotations

from dataclasses import replace
import json

import pytest

from agent_rocko.application_services import (ApplicationServiceBinding, ApplicationServiceError,
                                              build_application_service_registry)
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolApprovalRequired, MediatedToolExecutionError
from agent_rocko.settings_application_services import (HARNESS_SETTINGS_ELSEWHERE, SETTINGS_MANAGE_ACTIONS,
                                                       build_settings_application_service_bindings)
from agent_rocko.settings_authority import SettingsAuthority
from .test_mediated_application_services import _status
from .test_mediated_tool_execution import _environment, _executor

DISCOVERY = 123
TOOL = "application.settings.manage"
# What Rocko sent tonight (its values shortened).
HARNESS_SAVE = {"action": "harness_save", "settings": {"near_limit": "ask"}, "expected_revision": 3,
                "command_id": "rocko-near-limit-1"}
APPLY = {"action": "apply", "scope": "user:capsule/rocko", "expected_revision": 0, "idempotency_key": "k-1",
         "dry_run": True, "changes": []}


def _tools(tmp_path):
    authority = SettingsAuthority(tmp_path / "settings")
    services = build_application_service_registry(build_settings_application_service_bindings(authority))
    catalog = application_service_tool_catalog(services, principal_id="capsule/rocko", discovery_version=DISCOVERY)
    return authority, default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=DISCOVERY)


def _call(tmp_path, payload):
    authority, tools = _tools(tmp_path)
    env = _environment(tmp_path)
    env = replace(env, binding=default_harness_routing_policy().bind("chat", env.binding.route,
                                                                     core_system_prompt="Agent Rocko test"))
    assert tools._entries[TOOL].definition.approval_required
    invocation = env.invocation("sw27-" + payload["action"], tool_id=TOOL, arguments={"payload": payload},
                                tool_version=tools._entries[TOOL].definition.version)
    executor = _executor(env, tools)
    with pytest.raises((MediatedToolExecutionError, MediatedToolApprovalRequired)) as outcome:
        executor.execute(invocation, env.binding)
    return outcome.value, [event.event_type for event in executor._events(invocation.invocation_id)], authority


def test_a_harness_save_sent_to_settings_manage_is_refused_before_any_card_with_where_to_go(tmp_path):
    error, events, authority = _call(tmp_path, HARNESS_SAVE)
    assert events == ["mediated_tool.failed"]  # Before: mediated_tool.approval_required, a card for the person.
    assert isinstance(error, MediatedToolExecutionError) and error.code == "invalid_arguments"
    detail = json.loads(error.failure_detail)["message"]  # What the model reads, its quotes unescaped.
    assert "application-service action is not permitted by this mediated tool projection" in detail
    # The pointer, whole: where the harness settings are read and saved.
    assert HARNESS_SETTINGS_ELSEWHERE.rstrip(".") in detail
    assert "Nothing was approved or executed" in detail


def test_a_right_call_on_the_same_tool_still_gets_its_card(tmp_path):
    error, events, _authority = _call(tmp_path, APPLY)
    assert isinstance(error, MediatedToolApprovalRequired) and events == ["mediated_tool.approval_required"]


def test_the_service_refuses_any_other_action_first_with_the_same_words(tmp_path):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
    manage = {b.capability_id: b for b in build_settings_application_service_bindings(
        SettingsAuthority(tmp_path / "settings"))}["settings.manage"]
    assert manage.actions == SETTINGS_MANAGE_ACTIONS == frozenset({"apply", "migrate_local_preferences"})
    assert manage.refusal_words == HARNESS_SETTINGS_ELSEWHERE
    context = ApplicationServiceContext("sw27", ApplicationPrincipal.internal("alice", ("settings:manage",)))
    for action in ("harness_save", None, 1):
        with pytest.raises(ApplicationServiceError) as refused:
            manage.handler(context, {**HARNESS_SAVE, "action": action})
        assert refused.value.code == "settings.action_unsupported"
        assert HARNESS_SETTINGS_ELSEWHERE in refused.value.message


def test_refusal_words_are_bounded_text_and_need_stated_actions():
    def handler(context, payload):
        return {}
    for words, actions in (("", frozenset({"a"})), ("x" * 901, frozenset({"a"})), (1, frozenset({"a"})),
                           ("Go elsewhere.", None)):
        with pytest.raises(TypeError):
            ApplicationServiceBinding("settings.manage", handler, lambda: _status("settings.manage"),
                                      actions=actions, refusal_words=words)
    assert len(HARNESS_SETTINGS_ELSEWHERE) <= 900


def test_stating_actions_and_words_changes_no_tool_definition(tmp_path):
    def unstated(authority):
        return tuple(replace(b, actions=None, refusal_words=None)
                     for b in build_settings_application_service_bindings(authority))
    authority = SettingsAuthority(tmp_path / "settings")
    pages = []
    for bindings in (build_settings_application_service_bindings(authority), unstated(authority)):
        catalog = application_service_tool_catalog(build_application_service_registry(bindings),
                                                   principal_id="capsule/rocko", discovery_version=DISCOVERY)
        tools = default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=DISCOVERY)
        pages.append((tools.catalog_sha256, {tool_id: entry.definition.as_dict()
                                             for tool_id, entry in tools._entries.items()}))
    assert pages[0] == pages[1]
