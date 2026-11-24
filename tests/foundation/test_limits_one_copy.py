"""Limits piece 3: each duplicated number has one copy; the values are unchanged."""
from agent_rocko import (chat_model_backup, cli_route_spread, endpoint_configuration, mediated_model_tools,
                         model_route_selection, task_execution_authorization, workflow_failure_recovery)


def test_backup_context_floor_has_one_copy():
    floor = model_route_selection.BACKUP_MINIMUM_CONTEXT_TOKENS
    assert floor == 32_768
    assert chat_model_backup.MINIMUM_CONTEXT_TOKENS == floor
    assert cli_route_spread.MINIMUM_CONTEXT_TOKENS == floor
    assert workflow_failure_recovery.DEFAULT_RECOVERY["minimum_context_tokens"] == floor


def test_status_limits_are_the_checked_bounds():
    assert endpoint_configuration.endpoint_route_limits() == {
        "routes": 32, "context_tokens": [512, 2097152], "capacity": [1, 64], "timeout_seconds": [0.1, 3600]}
    limits = endpoint_configuration.endpoint_route_limits()
    assert limits["routes"] == endpoint_configuration.MAX_ENDPOINT_ROUTES
    assert tuple(limits["capacity"]) == endpoint_configuration.ROUTE_CAPACITY


def test_owner_chat_limits_come_from_mediated_model_tools():
    assert task_execution_authorization.OWNER_CHAT_LIMITS == {
        "max_turns": mediated_model_tools.MAX_OWNER_CHAT_MODEL_TURNS,
        "max_total_tool_calls": mediated_model_tools.MAX_OWNER_CHAT_TOOL_CALLS,
        "task_budget_seconds": mediated_model_tools.MAX_OWNER_CHAT_BUDGET_SECONDS}
    assert task_execution_authorization.OWNER_CHAT_LIMITS == {
        "max_turns": 48, "max_total_tool_calls": 128, "task_budget_seconds": 1740}
