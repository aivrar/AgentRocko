"""Existing workflow controls remain discoverable to schema-validating clients."""
import pytest
from jsonschema import Draft202012Validator, ValidationError

from agent_rocko.api_contracts import generate_openapi_document, load_api_examples
from agent_rocko.application_services import ApplicationServiceRegistry, declare_application_service_catalog, load_application_service_catalog
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import _context, _invoke, _ok, _registry


@pytest.mark.parametrize('action', [
    'campaign', 'conversation', 'profiles', 'storage', 'workflow_draft',
    'workload_context', 'workspace_tasks', 'execution_grants', 'examples',
])
def test_published_read_schema_accepts_existing_action(action):
    document = generate_openapi_document(load_application_service_catalog(), load_api_examples())
    operation = document['paths']['/api/v1/orchestrators']['get']
    parameter = next(row for row in operation['parameters'] if row.get('name') == 'action')
    Draft202012Validator(parameter['schema']).validate(action)
    with pytest.raises(ValidationError):
        Draft202012Validator(parameter['schema']).validate('not_an_action')


def test_workspace_permission_inventory_is_discoverable_but_still_owner_scoped(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    registry = _registry(scenario)
    capabilities = _ok(_invoke(registry, 'orchestrators.read', {'action': 'capabilities'}))
    assert {'campaign', 'profiles', 'skill_candidates', 'skill_candidate', 'workspace_tasks'} <= set(capabilities['actions'])
    document = generate_openapi_document(load_application_service_catalog(), load_api_examples())
    parameter = next(row for row in document['paths']['/api/v1/orchestrators']['get']['parameters']
        if row.get('name') == 'action')
    assert set(parameter['schema']['enum']) == set(capabilities['actions'])
    request = {'action': 'workspace_tasks', 'capsule_id': 'rocko'}
    assert _invoke(registry, 'orchestrators.read', request).status == 200
    denied = _invoke(registry, 'orchestrators.read', request, _context(principal='outsider'))
    assert denied.status == 409 and denied.result is None
    assert 'explicit local user' in denied.error_message
    assert not scenario.worker.requests and not scenario.reviewer.requests


def test_an_agent_gets_examples_here_and_is_not_told_of_the_two_person_only_reads(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    registry = _registry(scenario)
    agent = _context(principal='capsule/rocko')
    wanted = {'workspace_tasks', 'execution_grants'}
    assert wanted <= set(_ok(_invoke(registry, 'orchestrators.read', {'action': 'capabilities'}))['actions'])
    assert not wanted & set(_ok(_invoke(registry, 'orchestrators.read', {'action': 'capabilities'}, agent))['actions'])
    all_rows = _ok(_invoke(registry, 'orchestrators.read', {'action': 'examples'}, agent))
    assert all_rows['example_count'] >= 1 and len(all_rows['examples']) <= 8
    assert {row['capability_id'] for row in all_rows['examples']} == {'orchestrators.manage'}
    one = _ok(_invoke(registry, 'orchestrators.read', {'action': 'examples', 'example_action': 'create_workflow'}, agent))
    assert one['example_count'] >= 1 and all(row['payload']['action'] == 'create_workflow' for row in one['examples'])
    none = _ok(_invoke(registry, 'orchestrators.read', {'action': 'examples', 'example_id': 'no-such-example'}, agent))
    assert none['example_count'] == 0 and not none['examples']
    assert _invoke(registry, 'orchestrators.read', {'action': 'examples', 'extra': 2}, agent).status == 400
    assert _invoke(registry, 'orchestrators.read', {'action': 'no_such_action'}, agent).status == 400


def test_every_get_example_action_conforms_to_its_public_schema():
    examples = load_api_examples()
    document = generate_openapi_document(load_application_service_catalog(), examples)
    registry = ApplicationServiceRegistry()
    declare_application_service_catalog(registry)
    registry.freeze()
    failures = []
    for example in examples['examples']:
        if example['method'] != 'GET' or 'action' not in example['query']:
            continue
        definition = registry.definition(example['capability_id'])
        route = next(route for route in definition.routes if route.method == 'GET' and
            registry.resolve_route(route.method, example['path']) is not None)
        operation = document['paths'][route.path]['get']
        parameter = next(row for row in operation['parameters'] if row.get('name') == 'action')
        errors = list(Draft202012Validator(parameter['schema']).iter_errors(example['query']['action']))
        failures.extend((example['id'], error.message) for error in errors)
    assert not failures, failures
