"""sw27b: a call with no "action" (and no default action) on a tool whose service states its actions is refused
before any card, with the binding's refusal_words; services that state none keep today's behaviour. Real settings
service and real mediated execution path, as test_settings_card_sw27."""
from __future__ import annotations

from dataclasses import replace
import json

import pytest

from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_tool_contracts import MediatedToolApprovalRequired, MediatedToolExecutionError
from agent_rocko.settings_application_services import HARNESS_SETTINGS_ELSEWHERE
from .test_mediated_tool_execution import _environment, _executor
from .test_settings_card_sw27 import APPLY, TOOL, _tools

NO_ACTION = {"settings": {"near_limit": "ask"}, "expected_revision": 3, "command_id": "rocko-near-limit-2"}


def _call(tmp_path, payload, name):
    _authority, tools = _tools(tmp_path)
    env = _environment(tmp_path)
    env = replace(env, binding=default_harness_routing_policy().bind("chat", env.binding.route,
                                                                     core_system_prompt="Agent Rocko test"))
    invocation = env.invocation("sw27b-" + name, tool_id=TOOL, arguments={"payload": payload},
                                tool_version=tools._entries[TOOL].definition.version)
    executor = _executor(env, tools)
    with pytest.raises((MediatedToolExecutionError, MediatedToolApprovalRequired)) as outcome:
        executor.execute(invocation, env.binding)
    return outcome.value, [event.event_type for event in executor._events(invocation.invocation_id)]


def test_a_settings_call_with_no_action_is_refused_before_any_card_with_the_pointer(tmp_path):
    error, events = _call(tmp_path, NO_ACTION, "none")
    assert events == ["mediated_tool.failed"]  # Before sw27b: mediated_tool.approval_required.
    assert isinstance(error, MediatedToolExecutionError) and error.code == "invalid_arguments"
    detail = json.loads(error.failure_detail)["message"]
    assert "application-service action is not permitted by this mediated tool projection" in detail
    assert HARNESS_SETTINGS_ELSEWHERE.rstrip(".") in detail
    assert "Nothing was approved or executed" in detail


def test_a_right_call_still_gets_its_card(tmp_path):
    error, events = _call(tmp_path, APPLY, "apply")
    assert isinstance(error, MediatedToolApprovalRequired) and events == ["mediated_tool.approval_required"]
