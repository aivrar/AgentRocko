"""Reject action/tool IDs distinctly from a real service with no examples."""
import json

import pytest

from agent_rocko.api_contracts import build_api_contract_application_service_binding, load_api_examples
from agent_rocko.application_services import build_application_service_registry, load_application_service_catalog
from .test_api_contracts import _context


@pytest.mark.parametrize('capability', ['orchestrators.create', 'orchestrators.create_workflow',
                                      'orchestrators.run_workflow', 'application.orchestrators.create'])
def test_action_or_tool_name_gets_actionable_rejection(capability):
    registry = build_application_service_registry((build_api_contract_application_service_binding(),))
    rejected = registry.invoke('contracts.read', _context('contracts:read'),
                               {'action': 'examples', 'capability_id': capability})
    assert not rejected.ok and rejected.status == 400
    assert 'orchestrators.manage' in json.dumps(rejected.as_dict())
    corrected = registry.invoke('contracts.read', _context('contracts:read'),
                                {'action': 'examples', 'capability_id': 'orchestrators.manage'})
    assert corrected.ok
    actions = {row['payload']['action'] for row in corrected.result['examples']}
    assert {'create', 'create_workflow', 'run_workflow'} <= actions


def test_absent_orchestrator_example_points_to_real_action_discovery_without_invoking_it():
    # Registry deliberately has no orchestrator binding or permission: this is
    # documentation only, never an automatic service call or grant.
    registry = build_application_service_registry((build_api_contract_application_service_binding(),))
    result = registry.invoke('contracts.read', _context('contracts:read'),
        {'action': 'examples', 'capability_id': 'orchestrators.read', 'example_action': 'grants'})
    assert result.ok and not result.result['examples']
    assert result.result['action_discovery'] == {
        'tool_id': 'application.orchestrators.read',
        'arguments': {'payload': {'action': 'capabilities'}},
    }
    assert 'grants no access' in result.result['guidance']
    other = registry.invoke('contracts.read', _context('contracts:read'),
        {'action': 'examples', 'capability_id': 'orchestrators.manage', 'example_action': 'not-an-action'})
    assert other.ok and 'action_discovery' not in other.result
    present = registry.invoke('contracts.read', _context('contracts:read'),
        {'action': 'examples', 'example_id': 'orchestrator-chat-transcript'})
    assert present.ok and present.result['examples'] and 'action_discovery' not in present.result
    elsewhere = registry.invoke('contracts.read', _context('contracts:read'),
        {'action': 'examples', 'capability_id': 'orchestrators.read', 'example_id': 'orchestrator-routing-rebind'})
    assert elsewhere.ok and elsewhere.result['example_capability_id'] == 'orchestrators.manage'
    assert 'action_discovery' not in elsewhere.result


def test_failed_chat_example_uses_readonly_saved_evidence_and_legacy_unknown_boundary():
    row, = (item for item in load_api_examples()['examples']
            if item['id'] == 'orchestrator-diagnose-failed-turn')
    assert row['capability_id'] == 'orchestrators.read' and row['method'] == 'GET'
    assert row['query']['action'] == 'saved_chat_activity'
    assert row['query']['after_sequence'] == '0' and row['payload'] == {}
    assert 'absent in legacy records' in row['notes']
    assert 'Access grants differ from execution_grants' in row['notes']


def test_valid_service_without_examples_keeps_empty_result():
    documented = {row['capability_id'] for row in load_api_examples()['examples']}
    known = next(row.capability_id for row in load_application_service_catalog() if row.capability_id not in documented)
    registry = build_application_service_registry((build_api_contract_application_service_binding(),))
    response = registry.invoke('contracts.read', _context('contracts:read'),
                               {'action': 'examples', 'capability_id': known})
    assert response.ok and not response.result['examples']


def test_exact_example_and_action_filter_avoid_unrelated_discovery_payloads():
    registry = build_application_service_registry((build_api_contract_application_service_binding(),))
    def read(**filters):
        return registry.invoke('contracts.read', _context('contracts:read'), {'action': 'examples', **filters})
    all_rows = read(capability_id='orchestrators.manage')
    focused = read(capability_id='orchestrators.manage', example_action='create_workflow')
    assert focused.ok
    assert focused.result['examples'] == tuple(r for r in all_rows.result['examples'] if r['payload'].get('action') == 'create_workflow')
    assert len(json.dumps(focused.as_dict()['result'])) < len(json.dumps(all_rows.as_dict()['result'])) / 2
    exact = read(example_id='orchestrator-workload-context')
    assert exact.ok and len(exact.result['examples']) == 1
    assert exact.result['examples'][0]['query']['action'] == 'workload_context'
    assert read(capability_id='orchestrators.read', example_action='workload_context').result == exact.result
    assert read(capability_id='orchestrators.manage', example_id='orchestrator-workload-context').ok
    assert read(example_id='not-an-example').ok


@pytest.mark.parametrize('filters', [
    {'example_action': 'create_workflow'}, {'example_id': ''}, {'example_id': None},
    {'example_id': 'x' * 193}, {'capability_id': 'orchestrators.manage', 'example_action': []},
])
def test_example_filters_are_bounded_and_require_unambiguous_service(filters):
    registry = build_application_service_registry((build_api_contract_application_service_binding(),))
    result = registry.invoke('contracts.read', _context('contracts:read'), {'action': 'examples', **filters})
    assert not result.ok and result.status == 400


@pytest.mark.parametrize('extra', [{'limit': 4}, {'offset': 1}])
def test_unsupported_example_pagination_explains_exact_retry(extra):
    registry = build_application_service_registry((build_api_contract_application_service_binding(),))
    payload = {'action': 'examples', 'capability_id': 'media.finish',
               'example_action': 'analyze'}
    rejected = registry.invoke('contracts.read', _context('contracts:read'), {**payload, **extra})
    assert not rejected.ok and rejected.status == 400
    message = json.dumps(rejected.as_dict())
    assert 'example_id' in message and 'example_action' in message
    assert 'limit' in message and 'offset' in message
    corrected = registry.invoke('contracts.read', _context('contracts:read'), payload)
    assert corrected.ok and corrected.result['examples']
    assert all(row['capability_id'] == 'media.finish' and row['payload']['action'] == 'analyze'
               for row in corrected.result['examples'])


def test_implementation_and_discovery_examples_are_discoverable():
    registry = build_application_service_registry((build_api_contract_application_service_binding(),))
    impl = registry.invoke('contracts.read', _context('contracts:read'),
                           {'action': 'examples', 'capability_id': 'implementation.read'})
    assert impl.ok
    impl_actions = {row['query']['action'] for row in impl.result['examples']}
    assert {'capabilities', 'status', 'self_model', 'map', 'search', 'source'} <= impl_actions

    live_browser = registry.invoke('contracts.read', _context('contracts:read'),
                                   {'action': 'examples', 'example_id': 'canvas-live-browser-status'})
    assert live_browser.ok and len(live_browser.result['examples']) == 1
    assert live_browser.result['examples'][0]['query']['action'] == 'live_browser.status'

    snap = registry.invoke('contracts.read', _context('contracts:read'),
                           {'action': 'examples', 'example_id': 'orchestrator-snapshot-directory'})
    assert snap.ok and len(snap.result['examples']) == 1
    assert snap.result['examples'][0]['query'] == {'action': 'snapshot', 'view': 'directory'}
