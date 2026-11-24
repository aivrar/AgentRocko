"""Source211: a read never needs the person's card, in Ask mode or Full auto; effects keep theirs."""
import json
from dataclasses import replace

import pytest

from agent_rocko.application_services import ApplicationServiceDefinition, ApplicationServiceRegistry
from agent_rocko.mediated_application_services import READS_WITHOUT_CARD_DISCOVERY, application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolApprovalRequired, MediatedToolError, _canonical_json
from agent_rocko.mediated_tool_execution import MediatedToolExecutor
from .test_mediated_application_services import _status
from .test_mediated_tool_execution import _environment
from .test_start_change import _chat_binding

READS = ('product.state', 'product.state.supplemental', 'models.catalog')


def _services(calls):
    registry = ApplicationServiceRegistry()
    for capability in READS + ('harness.operations', 'operations.control'):
        registry.declare(ApplicationServiceDefinition(capability, f'Test {capability}.',
                                                      required_scopes=('fixture:read',)))

        def handler(context, payload, capability=capability):
            calls.append((capability, json.loads(_canonical_json(payload, name='fixture payload'))))
            return {'read': capability}
        registry.bind(capability, handler, lambda capability=capability: _status(capability))
    registry.freeze()
    return registry


def _registry(calls, discovery):
    catalog = application_service_tool_catalog(_services(calls), principal_id='capsule/rocko',
                                               discovery_version=discovery)
    return default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=discovery)


def _cards(registry):
    return {tool_id: entry.definition.approval_required for tool_id, entry in registry._entries.items()
            if tool_id.split('.')[1] in ('product', 'models', 'harness', 'operations')
            and not tool_id.endswith('-observe')}  # The specialist observers were read-only already.


def test_reads_are_offered_without_a_card_from_discovery_104_and_older_runs_keep_theirs():
    new = _cards(_registry([], READS_WITHOUT_CARD_DISCOVERY))
    assert new == {'application.product.state': False, 'application.product.state.supplemental': False,
                   'application.models.catalog': False, 'application.harness.operations': False,
                   'application.harness.operations.effects': True, 'application.operations.control': True}
    old = _cards(_registry([], READS_WITHOUT_CARD_DISCOVERY - 1))
    assert old == {'application.product.state': True, 'application.product.state.supplemental': True,
                   'application.models.catalog': True, 'application.harness.operations': True,
                   'application.operations.control': True}


class _NoGrant:
    """Full auto or Ask mode with nothing that covers the call: an effect would become a card."""
    def __init__(self):
        self.asked = []

    def authorize(self, invocation, *, previous=None):
        self.asked.append(invocation.tool_id)
        return None

    def full_auto_refusal(self, invocation):
        self.asked.append(invocation.tool_id)
        return None


def _run(tmp_path, tool, payload, name):
    calls = []
    environment = replace(_environment(tmp_path), binding=_chat_binding())
    registry = _registry(calls, READS_WITHOUT_CARD_DISCOVERY)
    authority = _NoGrant()
    executor = MediatedToolExecutor(registry, environment.graph, environment.broker, workspace_root=environment.root,
                                    task_approval_authority=authority)
    call = environment.invocation(name, tool_id=tool, tool_version=registry._entries[tool].definition.version,
                                  arguments={'payload': payload})
    return executor, environment, call, calls, authority


@pytest.mark.parametrize('tool,payload', [
    ('application.product.state', {}),
    ('application.models.catalog', {}),
    ('application.harness.operations', {'action': 'status', 'operation_id': 'op-1'}),
])
def test_a_read_runs_with_no_card_and_no_grant(tmp_path, tool, payload):
    executor, environment, call, calls, authority = _run(tmp_path, tool, payload, 'read-1')
    outcome = executor.execute(call, environment.binding)
    assert outcome.result['result'] == {'read': tool.split('.', 1)[1]}
    assert len(calls) == 1 and authority.asked == []


def test_an_effect_of_a_mixed_read_tool_still_needs_its_card(tmp_path):
    executor, environment, call, calls, authority = _run(
        tmp_path, 'application.harness.operations', {'action': 'cancel', 'operation_id': 'op-1'}, 'cancel-1')
    with pytest.raises(MediatedToolError) as refused:  # The read tool does not carry the effect.
        executor.execute(call, environment.binding)
    assert not isinstance(refused.value, MediatedToolApprovalRequired) and calls == []
    executor, environment, call, calls, authority = _run(
        tmp_path / 'effects', 'application.harness.operations.effects',
        {'action': 'cancel', 'operation_id': 'op-1'}, 'cancel-2')
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(call, environment.binding)
    assert calls == []
