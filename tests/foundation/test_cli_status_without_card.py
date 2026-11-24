"""Source228: from catalog 106 the CLI route status read runs without a card; a route change keeps its card."""
import json
from dataclasses import replace

import pytest

from agent_rocko.application_services import ApplicationServiceDefinition, ApplicationServiceRegistry
from agent_rocko.mediated_application_services import SERVER_CLI_STATUS_DISCOVERY, application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolApprovalRequired, MediatedToolError, _canonical_json
from agent_rocko.mediated_tool_execution import MediatedToolExecutor
from .test_mediated_application_services import _status
from .test_mediated_tool_execution import _environment
from .test_reads_never_card import _NoGrant
from .test_start_change import _chat_binding


def _registry(calls, discovery):
    services = ApplicationServiceRegistry()
    services.declare(ApplicationServiceDefinition('server.cli', 'Test server.cli.', required_scopes=('fixture:read',)))

    def handler(context, payload):
        calls.append(json.loads(_canonical_json(payload, name='fixture payload')))
        return {'routes': []}
    services.bind('server.cli', handler, lambda: _status('server.cli'))
    services.freeze()
    catalog = application_service_tool_catalog(services, principal_id='capsule/rocko', discovery_version=discovery)
    return default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=discovery)


def _cards(registry):
    return {tool_id: entry.definition.approval_required for tool_id, entry in registry._entries.items()
            if tool_id.startswith('application.server.cli')}


def test_status_is_offered_without_a_card_from_106_and_older_catalogs_keep_theirs():
    assert _cards(_registry([], SERVER_CLI_STATUS_DISCOVERY)) == {
        'application.server.cli': False, 'application.server.cli.effects': True}
    assert _cards(_registry([], SERVER_CLI_STATUS_DISCOVERY - 1)) == {'application.server.cli': True}


def _call(tmp_path, tool, payload, name, calls):
    environment = replace(_environment(tmp_path), binding=_chat_binding())
    registry = _registry(calls, SERVER_CLI_STATUS_DISCOVERY)
    authority = _NoGrant()
    executor = MediatedToolExecutor(registry, environment.graph, environment.broker, workspace_root=environment.root,
                                    task_approval_authority=authority)
    call = environment.invocation(name, tool_id=tool, tool_version=registry._entries[tool].definition.version,
                                  arguments={'payload': payload})
    return executor, environment, call, authority


def test_the_status_read_runs_with_no_card_and_a_route_change_still_needs_one(tmp_path):
    calls = []
    executor, environment, call, authority = _call(tmp_path, 'application.server.cli', {'action': 'status'},
                                                   'status-1', calls)
    assert executor.execute(call, environment.binding).result['result'] == {'routes': ()}  # Results freeze lists.
    assert calls == [{'action': 'status'}] and authority.asked == []
    change = {'action': 'configure', 'routes': [], 'confirmed': True}
    executor, environment, call, authority = _call(tmp_path / 'read', 'application.server.cli', change, 'change-1', calls)
    with pytest.raises(MediatedToolError) as refused:  # The read tool does not carry the change.
        executor.execute(call, environment.binding)
    assert not isinstance(refused.value, MediatedToolApprovalRequired)
    executor, environment, call, authority = _call(tmp_path / 'effects', 'application.server.cli.effects', change,
                                                   'change-2', calls)
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(call, environment.binding)
    assert calls == [{'action': 'status'}]
