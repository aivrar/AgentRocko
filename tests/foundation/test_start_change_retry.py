"""Source267: start_change's create and workflow command ids are scoped by project, so the retry a stopped change or
a taken name points to (the same command_id, a free project name) makes new agents instead of reusing a creation
command_id with other input; a change stopped after it made agents names them, the free project and, for review
independence, reviewer_routes and the reviewer connection tried."""
import json

import pytest

from agent_rocko.application_services import (ApplicationServiceDefinition, ApplicationServiceError,
                                              ApplicationServiceRegistry)
from agent_rocko.mediated_tool_contracts import _canonical_json
from agent_rocko.start_change import _scope, plan
from . import test_start_change as base
from .test_mediated_application_services import _status
from .test_start_change import ARGS, SEED, _Authority, _chat_binding, _run

OWNER = ARGS['project'] + '-owner'
FREE = ARGS['project'] + '-2'
INDEPENDENCE = ('reviewer_not_independent: reviewer review1 uses the same model as edit; select a different reviewer. '
                'No workflow was queued and no provider was called.')


class _Services:
    """The base fixture's services plus what the real ones enforce across calls: a creation or workflow command_id
    reused with other input is refused, and a created agent's id is then held."""

    def __init__(self, refuse_once=None):
        self.calls, self.held, self.ledger = [], set(), {}
        self.refuse_once = dict(refuse_once or {})

    def registry(self, calls, *, refuse=None):
        registry = ApplicationServiceRegistry()
        for capability in ('orchestrators.manage', 'workspaces.manage', 'workspaces.read'):
            registry.declare(ApplicationServiceDefinition(capability, f'Test {capability}.',
                                                          required_scopes=('fixture:read',)))
            registry.bind(capability, self.handler, lambda capability=capability: _status(capability))
        registry.freeze()
        return registry

    def handler(self, context, payload):
        payload = json.loads(_canonical_json(payload, name='fixture payload'))
        self.calls.append(payload)
        action = payload.get('action')
        if action in self.refuse_once:
            raise ApplicationServiceError('orchestrators.invalid_request', self.refuse_once.pop(action), status=400)
        if action == 'checkpoint_capture':
            return {'snapshot_id': SEED}
        if 'command_id' in payload and self.ledger.setdefault((action, payload['command_id']), payload) != payload:
            raise ApplicationServiceError('orchestrators.conflict', 'command_id was already used with different input',
                                          status=409)
        if action == 'create':
            self.held.add(payload['capsule_id'])
            return {'capsule': {'capsule_id': payload['capsule_id'], 'model_route_ref': payload.get('model_route_ref')}}
        return {'done': action}


class _Held(_Authority):
    """The Full auto stand-in, reporting the agents the services hold now."""

    def __init__(self, services):
        super().__init__()
        self.services = services

    def identities_in_use(self, capsule_ids):
        return sorted(set(capsule_ids) & self.services.held)


@pytest.fixture
def services(monkeypatch):
    def make(refuse_once=None):
        made = _Services(refuse_once)
        monkeypatch.setattr(base, '_services', made.registry)
        return made
    return make


def _environment(tmp_path):
    from dataclasses import replace
    from .test_mediated_tool_execution import _environment as environment
    return replace(environment(tmp_path), binding=_chat_binding())


def test_after_a_late_refusal_the_named_retry_with_a_free_project_starts(tmp_path, services):
    fixture, environment = services({'create_workflow': INDEPENDENCE}), _environment(tmp_path)
    _, _, first = _run(tmp_path, fixture.calls, authority=_Held(fixture), environment=environment)
    assert first.result['status'] == 'stopped'
    assert OWNER in first.result['next'] and repr(FREE) in first.result['next']
    _, _, again = _run(tmp_path, fixture.calls, authority=_Held(fixture), environment=environment,
                       arguments={**ARGS, 'project': FREE}, invocation_id='start-2', later_ns=10**6)
    assert again.result['status'] == 'started', again.result
    assert again.result['workflow_id'] == FREE
    creates = [call['command_id'] for call in fixture.calls if call.get('action') == 'create']
    assert len(creates) == len(set(creates)) == 4  # Two agents per project, none reusing the other's command_id.


def test_the_same_project_still_replays_every_step(tmp_path, services):
    fixture, environment = services(), _environment(tmp_path)
    _, _, first = _run(tmp_path, fixture.calls, authority=_Held(fixture), environment=environment)
    count = len(fixture.calls)
    _, _, again = _run(tmp_path, fixture.calls, authority=_Held(fixture), environment=environment,
                       invocation_id='start-2', later_ns=10**6)
    assert again.result['status'] == 'started' and all(step['replayed'] for step in again.result['steps_done'])
    assert len(fixture.calls) == count
    assert [s['receipt'] for s in again.result['steps_done']] == [s['receipt'] for s in first.result['steps_done']]


def _ids(arguments):
    return [step[2]['command_id'] for step in plan(arguments, SEED) if 'command_id' in step[2]]


def test_every_create_and_the_workflow_carry_the_project_scope_in_their_command_id():
    arguments = {**ARGS, 'reviewer_routes': ['model-route:cli/claude'], 'research': 'Look up the split rule.'}
    ids = _ids(arguments)
    scope = _scope(ARGS['command_id'], ARGS['project'])
    assert len(ids) == 5 and all(item.startswith(scope + '-') for item in ids)
    assert scope != _scope(ARGS['command_id'], FREE)


def test_command_and_project_pairs_that_join_alike_get_different_ids():
    first = _ids({**ARGS, 'command_id': 'a-b', 'project': 'c-2'})
    second = _ids({**ARGS, 'command_id': 'a', 'project': 'b-c-2'})
    assert not set(first) & set(second)


LONGEST = {**ARGS, 'command_id': 'c' * 96, 'project': 'p' * 48,
           'reviewer_routes': ['model-route:cli/claude', 'model-route:cli/codex'], 'research': 'Look up the rule.'}


def test_the_longest_command_and_project_fit_every_step_id():
    ids = _ids(LONGEST)
    assert len(ids) == 6 and max(len(item) for item in ids) <= 128


def test_the_longest_step_id_passes_the_real_create(tmp_path, monkeypatch):
    from .test_chat_new_project import create, project_fixture
    fabric, context, creation, config, origin = project_fixture(tmp_path, monkeypatch)
    longest = max(_ids(LONGEST), key=len)
    result = create((fabric, context, {**creation, 'command_id': longest}, config, origin))
    assert result['capsule']['capsule_id'] == creation['capsule_id']
    unscoped = LONGEST['command_id'] + '-' + LONGEST['project'] + '-researcher'  # The format cx17 refused.
    with pytest.raises(ValueError, match='command_id must be a bounded opaque identifier'):
        create((fabric, context, {**creation, 'capsule_id': 'another', 'command_id': unscoped}, config, origin))


def test_a_stopped_review_clash_names_the_agents_reviewer_routes_and_the_reviewer_tried(tmp_path, services):
    fixture = services({'create_workflow': INDEPENDENCE})
    arguments = {**ARGS, 'reviewer_routes': ['model-route:cli/claude']}
    _, _, outcome = _run(tmp_path, fixture.calls, authority=_Held(fixture), environment=_environment(tmp_path),
                         arguments=arguments)
    text = outcome.result['next']
    assert outcome.result['status'] == 'stopped'
    for agent, route in ((OWNER, "its role's default connection"),
                         (ARGS['project'] + '-worker', 'model-route:cli/grok'),
                         (ARGS['project'] + '-reviewer1', 'model-route:cli/claude')):
        assert f'{agent} ({route})' in text
    assert repr(FREE) in text and 'reviewer_routes (instead of default_reviewer)' in text
    assert 'reviewer connection tried was model-route:cli/claude;' in text
    assert 'refused with unchanged arguments is refused again' in text


def test_another_late_refusal_does_not_mention_reviewers(tmp_path, services):
    fixture = services({'create_workflow': 'deadline_seconds is out of range'})
    _, _, outcome = _run(tmp_path, fixture.calls, authority=_Held(fixture), environment=_environment(tmp_path))
    assert OWNER in outcome.result['next'] and 'reviewer_routes' not in outcome.result['next']


def test_a_refusal_before_any_agent_keeps_the_plain_next_step(tmp_path, services):
    fixture = services({'create': 'refused by the fixture'})
    _, _, outcome = _run(tmp_path, fixture.calls, authority=_Held(fixture), environment=_environment(tmp_path))
    assert outcome.result['status'] == 'stopped' and [s['step'] for s in outcome.result['steps_done']] == ['capture']
    assert outcome.result['next'].startswith('Nothing after the refused step ran') and 'already made' not in (
        outcome.result['next'])


def test_the_create_command_id_refusal_says_the_way_forward():
    from agent_rocko.orchestrator_application_services import _translate
    error = _translate(RuntimeError('command_id was already used with different input'), 'orchestrators.manage',
                       action='create')
    assert 'use a new command_id and a capsule_id no agent holds' in str(error)
