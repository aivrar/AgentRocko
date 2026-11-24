"""Thinking controls are explicit, local, identity-bearing and preserved end to end."""
import hashlib
import json
from dataclasses import replace

import pytest

from agent_rocko.model_provider import ModelMessage, ModelRequest, ModelRoute
from agent_rocko.model_request_context import encode_http_model_request
from agent_rocko.mediated_application_services import _typed_request
from agent_rocko.orchestration_workflow_plan import plan_sha256
from .test_orchestration_workflow import _Scenario


def test_local_reasoning_is_omitted_by_default_and_in_exact_request_identity():
    base = ModelRequest('thinking', (ModelMessage('user', 'Return a short result.'),), stream=False)
    route = ModelRoute('agent-rocko-local', 'http://127.0.0.1:19101/v1', 'local', privacy='local_only')
    old = base.as_dict()
    wire = encode_http_model_request(route, base)
    assert 'reasoning_effort' not in old and b'reasoning_effort' not in wire
    explicit = replace(base, reasoning_effort='none')
    assert explicit.as_dict() == {**old, 'reasoning_effort': 'none'}
    assert json.loads(encode_http_model_request(route, explicit)) == {
        **json.loads(wire), 'reasoning_effort': 'none'}
    assert hashlib.sha256(wire).digest() != hashlib.sha256(encode_http_model_request(route, explicit)).digest()
    # thinkfit1: another local route takes the request; its body leaves the field out (the load's probed form, applied
    # by the adapter, carries the level). A route that may leave the machine is still refused.
    for provider in ('lmstudio', 'openai', 'codex-cli'):
        assert encode_http_model_request(replace(route, provider_id=provider), explicit) == encode_http_model_request(
            replace(route, provider_id=provider), base)
        with pytest.raises(ValueError, match='local HTTP route'):
            encode_http_model_request(replace(route, provider_id=provider, endpoint='https://example.invalid/v1',
                                              privacy='remote_allowed'), explicit)


@pytest.mark.parametrize('value', ['', 'automatic', 'NONE', True, 0, [], {}])
def test_invalid_effort_is_rejected(value):
    with pytest.raises(ValueError, match='reasoning_effort'):
        ModelRequest('thinking', (ModelMessage('user', 'test'),), reasoning_effort=value)


def test_only_new_workflow_tools_advertise_optional_control():
    for name in ('create_workflow', 'create_operation'):
        key = 'application.orchestrators.' + name
        previous = _typed_request(key, discovery_version=77)
        current = _typed_request(key, discovery_version=78)
        assert 'reasoning_effort' not in previous['schema']['properties']['workloads']['items']['properties']
        item = current['schema']['properties']['workloads']['items']
        assert item['properties']['reasoning_effort']['enum'] == ['none', 'low', 'medium', 'high']
        assert 'reasoning_effort' not in item['required']


def test_workflow_persists_and_executes_exact_effort_without_affecting_reviewer(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.worker.route = replace(scenario.worker.route, provider_id='agent-rocko-local', privacy='local_only')
    original_execute = scenario.worker.execute
    def local_execute(*args, **kwargs):
        # The shared fixture normally constructs a remote worker result on a
        # provider-name-based port. Preserve this test's actual local identity.
        result = original_execute(*args, **kwargs)
        return replace(result, endpoint_origin=scenario.worker.route.endpoint_origin, privacy='local_only')
    monkeypatch.setattr(scenario.worker, 'execute', local_execute)
    before = plan_sha256(scenario.workloads)
    for spec in scenario.workloads:
        if spec['role'] == 'worker':
            spec['reasoning_effort'] = 'none'
    assert plan_sha256(scenario.workloads) != before
    scenario.create()
    outcome = scenario.run()
    assert outcome['status'] == 'accepted', outcome
    assert len(scenario.worker.requests) == len(scenario.reviewer.requests) == 2
    assert all(request.reasoning_effort == 'none' for request in scenario.worker.requests)
    assert all('reasoning_effort' not in request.as_dict() for request in scenario.reviewer.requests)
    prior = len(scenario.worker.requests)
    scenario.run()
    assert len(scenario.worker.requests) == prior


def test_unsupported_workflow_route_refused_before_model_or_journal(tmp_path):
    scenario = _Scenario(tmp_path)
    scenario.workloads[0]['reasoning_effort'] = 'none'
    with pytest.raises(ValueError, match='local HTTP route'):
        scenario.create()
    assert scenario.worker.requests == scenario.reviewer.requests == []
    assert scenario.controller._journal(scenario.workflow_id)._read() is None
