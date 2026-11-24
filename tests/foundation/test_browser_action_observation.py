"""An atomic post-action view saves a round without repeating committed effects."""
import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.browser_control import build_browser_control_application_service_binding
from .test_browser_control import _runtime, _context, _FakeFactory


@pytest.mark.parametrize('observation_fails', [False, True])
def test_action_commits_once_and_old_refs_stay_invalid(tmp_path, monkeypatch, observation_fails):
    factory = _FakeFactory()
    runtime = _runtime(tmp_path, factory)
    binding = build_browser_control_application_service_binding(runtime)
    context = _context()
    try:
        session = binding.handler(context, {'action': 'session.open'})['session_id']
        view = binding.handler(context, {'action': 'snapshot', 'session_id': session})
        ref = next(n['ref'] for n in view['nodes'] if n.get('kind') == 'interactive')
        driver = factory.drivers[0]
        original = driver.snapshot
        if observation_fails:
            def failed(**_):
                raise RuntimeError('injected observation failure')
            monkeypatch.setattr(driver, 'snapshot', failed)
        request = {'action': 'interact', 'session_id': session, 'ref': ref,
                   'interaction': 'click', 'confirm': True, 'observe_after': True}
        result = binding.handler(context, request)
        assert len(driver.actions) == 1
        assert result['refs_invalidated'] is True
        with pytest.raises(ApplicationServiceError):
            binding.handler(context, request)
        assert len(driver.actions) == 1
        if observation_fails:
            assert 'observation' not in result
            assert result['observation_error']['action_completed'] is True
            monkeypatch.setattr(driver, 'snapshot', original)
            fresh = binding.handler(context, {'action': 'snapshot', 'session_id': session})
        else:
            assert 'observation_error' not in result
            fresh = result['observation']
        next_ref = next(n['ref'] for n in fresh['nodes'] if n.get('kind') == 'interactive')
        binding.handler(context, {**request, 'ref': next_ref, 'observe_after': False})
        assert len(driver.actions) == 2
    finally:
        assert runtime.stop_all()['clean']


def test_observation_option_cannot_smuggle_non_boolean_values(tmp_path):
    factory = _FakeFactory()
    runtime = _runtime(tmp_path, factory)
    binding = build_browser_control_application_service_binding(runtime)
    context = _context()
    try:
        session = binding.handler(context, {'action': 'session.open'})['session_id']
        for value in (1, 'true', {}, None):
            with pytest.raises(ApplicationServiceError, match='boolean'):
                binding.handler(context, {'action': 'interact', 'session_id': session,
                    'ref': 's1-n1', 'interaction': 'click', 'confirm': True, 'observe_after': value})
        assert not factory.drivers[0].actions
    finally:
        runtime.stop_all()


@pytest.mark.parametrize('key,expected', [('+', 'Shift+Equal'), ('-', 'Minus')])
def test_literal_game_punctuation_is_normalized_before_driver_dispatch(tmp_path, key, expected):
    factory = _FakeFactory()
    runtime = _runtime(tmp_path, factory)
    binding = build_browser_control_application_service_binding(runtime)
    context = _context()
    try:
        session = binding.handler(context, {'action': 'session.open'})['session_id']
        view = binding.handler(context, {'action': 'snapshot', 'session_id': session})
        ref = next(n['ref'] for n in view['nodes'] if n.get('kind') == 'interactive')
        binding.handler(context, {'action': 'interact', 'session_id': session,
            'ref': ref, 'interaction': 'press', 'key': key, 'confirm': True, 'observe_after': True})
        assert factory.drivers[0].actions[-1][2] == {'key': expected}
    finally:
        assert runtime.stop_all()['clean']
