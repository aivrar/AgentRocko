"""Connection setup never implicitly changes an existing user's configuration."""
from copy import deepcopy

import pytest

from agent_rocko.task_connection_setup import permits


@pytest.fixture
def snapshot():
    return {'credentials': [{'credential_ref': 'groq:chat', 'provider': 'groq',
        'base_url': 'https://api.groq.com/openai/v1', 'configured': True}],
        'routes': {'revision': 2, 'routes': []},
        'harness': {'revision': 3, 'settings': {'schema_version': 1, 'provider_limits': {'other': 2},
            'cli': {}, 'background_slots': None, 'primary_route_ref': None}}}


def route():
    return {'route_ref': 'endpoint:groq', 'provider_id': 'groq',
        'endpoint': 'https://api.groq.com/openai/v1', 'model': 'advertised-model',
        'privacy': 'remote_allowed', 'context_tokens': 32768, 'capacity': 1,
        'credential_ref': 'groq:chat', 'timeout_seconds': 120.0, 'usage_policy': 'free_tier'}


@pytest.mark.parametrize('action', ['endpoints.models', 'endpoints.check'])
def test_small_checks_require_exact_saved_provider_endpoint_and_key(snapshot, action):
    payload = {'action': action, **{k: route()[k] for k in
        ('provider_id', 'endpoint', 'credential_ref', 'privacy')}}
    assert permits(payload, snapshot)
    for field, value in [('provider_id', 'other'), ('credential_ref', 'other:key'),
        ('endpoint', 'https://wrong.example/v1'), ('privacy', 'local_only'),
        ('endpoint', 'http://127.0.0.1:9000/v1')]:
        assert not permits({**payload, field: value}, snapshot)
    snapshot['credentials'][0]['configured'] = False
    assert not permits(payload, snapshot)


@pytest.mark.parametrize('action', ['endpoints.models', 'endpoints.check'])
def test_new_privacy_default_matches_handler_without_relaxing_origin_or_explicit_values(snapshot, action):
    payload = {'action': action, **{k: route()[k] for k in
        ('provider_id', 'endpoint', 'credential_ref')}}
    assert not permits(payload, snapshot)
    assert permits(payload, snapshot, allow_default_privacy=True)
    for changed in ({'privacy': 'local_only'}, {'privacy': None},
                    {'endpoint': 'https://wrong.example/v1'}, {'provider_id': 'other'}):
        assert not permits({**payload, **changed}, snapshot, allow_default_privacy=True)


def test_new_route_is_additive_and_replay_preserves_exact_config(snapshot):
    payload = {'action': 'endpoints.update', 'route': route(), 'expected_revision': 2}
    assert permits(payload, snapshot)
    assert not permits({**payload, 'expected_revision': 1}, snapshot)
    snapshot['routes']['routes'] = [route()]
    snapshot['routes']['revision'] = 3
    assert not permits(payload, snapshot)
    assert permits(payload, snapshot, previous=True)
    payload['route'] = {**route(), 'model': 'different-model'}
    assert not permits(payload, snapshot, previous=True)


def test_add_provider_budget_preserves_all_other_settings(snapshot):
    settings = deepcopy(snapshot['harness']['settings'])
    settings['provider_limits']['groq'] = 1
    payload = {'action': 'endpoints.harness_save', 'settings': settings, 'expected_revision': 3}
    assert permits(payload, snapshot)
    assert not permits({**payload, 'expected_revision': 2}, snapshot)
    assert snapshot['harness']['settings']['provider_limits'] == {'other': 2}
    for change in [
        {'provider_limits': {'other': 1, 'groq': 1}},
        {'provider_limits': {'other': 2, 'groq': 2}},
        {'provider_limits': {'other': 2, 'unknown': 1}},
        {'primary_route_ref': 'endpoint:groq'}, {'background_slots': 8},
        {'lm_studio': {'endpoint': 'http://localhost:1234', 'windows_python': '/mnt/c/new.exe'}},
        {'safety_self_install': True},  # G1 (Source161): a task grant can't turn safety self-install on.
    ]:
        assert not permits({**payload, 'settings': {**settings, **change}}, snapshot)
    snapshot['harness'] = {'revision': 4, 'settings': settings}
    assert permits(payload, snapshot, previous=True)
    assert not permits(payload, snapshot)


@pytest.mark.parametrize('action', ['endpoints.remove', 'endpoints.credential_save',
    'endpoints.credential_remove', 'endpoints.save', 'endpoints.chat_keys', 'route_release'])
def test_no_credential_removal_bulk_replacement_or_lifecycle_authority(snapshot, action):
    assert not permits({'action': action}, snapshot)


@pytest.mark.parametrize('snapshot', [None, {}, {'credentials': []}])
def test_missing_authority_metadata_never_falls_open(snapshot):
    assert not permits({'action': 'endpoints.check'}, snapshot)


def growth_snapshot(snapshot):
    snapshot['routes']['routes'] = [{**route(), 'context_tokens': 8192}]
    snapshot['primary_route_refs'] = []
    return {'action': 'endpoints.update', 'route': route(), 'expected_revision': 2}


def test_context_growth_requires_new_permission_and_preserves_exact_replay(snapshot):
    payload = growth_snapshot(snapshot)
    assert not permits(payload, snapshot)
    assert permits(payload, snapshot, allow_context_growth=True)
    assert not permits({**payload, 'expected_revision': 1}, snapshot, allow_context_growth=True)
    snapshot['routes'] = {'revision': 3, 'routes': [route()]}
    assert permits(payload, snapshot, previous=True, allow_context_growth=True)
    assert not permits(payload, snapshot, allow_context_growth=True)


@pytest.mark.parametrize('changed', [
    {'context_tokens': 8192}, {'context_tokens': 4096}, {'context_tokens': 65537},
    {'model': 'another'}, {'capacity': 2}, {'timeout_seconds': 121.0},
    {'usage_policy': 'metered'}, {'privacy': 'local_only'},
    {'credential_ref': 'groq:other'}, {'endpoint': 'https://other.example/v1'},
])
def test_context_growth_cannot_change_other_fields_or_expand_without_bound(snapshot, changed):
    payload = growth_snapshot(snapshot)
    assert not permits({**payload, 'route': {**payload['route'], **changed}},
        snapshot, allow_context_growth=True)


@pytest.mark.parametrize('protected', [None, 'endpoint:other', ['endpoint:groq'], [None]])
def test_primary_or_unknown_primary_metadata_refuses_growth(snapshot, protected):
    payload = growth_snapshot(snapshot)
    snapshot['primary_route_refs'] = protected
    assert not permits(payload, snapshot, allow_context_growth=True)


@pytest.mark.parametrize('usage', ['free_tier', 'trial', 'metered', 'unknown'])
def test_only_free_trial_workers_can_grow_context(snapshot, usage):
    payload = growth_snapshot(snapshot)
    snapshot['routes']['routes'][0]['usage_policy'] = usage
    payload['route']['usage_policy'] = usage
    assert permits(payload, snapshot, allow_context_growth=True) is (usage in {'free_tier', 'trial'})
