from __future__ import annotations

import time
from types import MappingProxyType

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from .test_mediated_application_services import _chat_binding, _specialist_service


# Exercise the actual projection and restricted tool-schema validator together.
# A JSON Schema union alone is valid JSON Schema but unsupported by this boundary.
# These additions require external execution.
OMITTED = object()
REFS = ('model-route:worker', 'model-route:reviewer')


def _arguments():
    return {
        'capsule_id': 'scout',
        'capsule_kind': 'sub_orchestrator',
        'name': 'Scout',
        'objective': 'Inspect supplied evidence.',
        'capability_ids': [],
        'command_id': 'create-scout',
    }


def _catalog():
    calls = []
    services = _specialist_service('orchestrators.manage', calls)
    catalog = application_service_tool_catalog(services, principal_id='capsule/rocko')
    registry = default_mediated_tool_registry(application_tool_catalog=catalog)
    return services, catalog, registry, calls


def _context(tmp_path):
    return MediatedToolContext(
        workspace_root=tmp_path,
        operation_id='chat-op',
        workload_id='chat-work',
        invocation_id='call',
        lease_id='lease',
        fencing_token=1,
        started_at_ns=time.time_ns(),
    )


@pytest.mark.parametrize('route', [OMITTED, *REFS], ids=['automatic', 'worker', 'reviewer'])
def test_actual_catalog_dispatches_exact_optional_route(tmp_path, route):
    _, catalog, registry, calls = _catalog()
    # manage, memory_save (durable capsule memory writes), create_operation, run_operation
    assert catalog.summary()['approval_required_tool_count'] == 4
    create = registry.resolve('application.orchestrators.create', '1.0.0')
    assert create.definition.approval_required is False
    assert create.definition.effect == 'coordination'
    schema = create.definition.argument_schema
    assert 'model_route_ref' not in schema['required']
    assert schema['properties']['model_route_ref']['type'] == 'string'
    assert schema['properties']['model_route_ref']['maxLength'] == 256
    assert schema['properties']['capability_ids']['items']['enum'] == ('orchestrators.manage',)

    arguments = _arguments()
    if route is not OMITTED:
        arguments['model_route_ref'] = route
    validated = create.definition.validate_arguments(arguments)
    assert calls == []
    create.handler(_context(tmp_path), MappingProxyType(validated))
    assert calls == [{
        'principal_id': 'capsule/rocko',
        'payload': {
            **arguments,
            'action': 'create',
            'origin': 'delegated',
            'isolation_level': 'logical',
            'parent_capsule_id': 'rocko',
            'project_ids': [],
            'can_create_children': False,
            'max_descendant_depth': 0,
        },
    }]


@pytest.mark.parametrize('route', [
    None, '', 'x' * 257,
    0, 1.5, True, [], ['model-route:worker'], {},
])
def test_invalid_typed_routes_fail_before_service_dispatch(tmp_path, route):
    _, _, registry, calls = _catalog()
    create = registry.resolve('application.orchestrators.create', '1.0.0')
    with pytest.raises(ValueError):
        validated = create.definition.validate_arguments({**_arguments(), 'model_route_ref': route})
        create.handler(_context(tmp_path), MappingProxyType(validated))
    assert calls == []


def test_route_selection_preserves_parent_and_capability_limits(tmp_path):
    services, _, registry, calls = _catalog()
    create = registry.resolve('application.orchestrators.create', '1.0.0')
    for route in REFS:
        for unauthorized in (
            {'parent_capsule_id': 'someone-else'},
            {'capability_ids': ['application.service.read', 'tool.invoke']},
        ):
            with pytest.raises(ValueError):
                validated = create.definition.validate_arguments({
                    **_arguments(), 'model_route_ref': route, **unauthorized,
                })
                create.handler(_context(tmp_path), MappingProxyType(validated))
    assert calls == []
    child_registry = default_mediated_tool_registry(
        application_tool_catalog=application_service_tool_catalog(
            services, principal_id='capsule/scout', allowed_capability_ids=(),
        ),
    )
    assert not any(
        item['tool_id'].startswith('application.orchestrators.')
        for item in child_registry.manifest(_chat_binding())['tools']
    )


def test_public_projection_schema_rejects_null_and_accepts_omission():
    from agent_rocko.mediated_orchestrator_tools import ORCHESTRATOR_TYPED_REQUESTS

    schema = ORCHESTRATOR_TYPED_REQUESTS['application.orchestrators.create']['schema']
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    arguments = {**_arguments(), 'parent_capsule_id': 'rocko'}
    validator.validate(arguments)
    for route in REFS:
        validator.validate({**arguments, 'model_route_ref': route})
    errors = list(validator.iter_errors({**arguments, 'model_route_ref': None}))
    assert any(
        list(error.path) == ['model_route_ref'] and error.validator == 'type'
        for error in errors
    )
