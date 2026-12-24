"""Published browser examples must reach the actual strict action handlers."""
import pytest

from agent_rocko.api_contracts import load_api_examples
from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.browser_control import (
    BrowserControlInvalidRequest, build_browser_control_application_service_binding,
    validate_browser_interaction,
)
from .test_browser_control import _runtime, _context


def test_quickstart_examples_execute_in_order_with_real_refs_and_unchanged_fences(tmp_path):
    rows = {row['id']: row['payload'] for row in load_api_examples()['examples']}
    runtime = _runtime(tmp_path)
    binding = build_browser_control_application_service_binding(runtime)
    context = _context()
    try:
        opened = binding.handler(context, rows['browser-session-open'])
        session = opened['session_id']
        navigate = {**rows['browser-private-preview'], 'session_id': session}
        with pytest.raises(ApplicationServiceError):
            binding.handler(context, {**navigate, 'navigation_policy': 'public'})
        with pytest.raises(ApplicationServiceError):
            binding.handler(context, {**navigate, 'confirm_private': False})
        with pytest.raises(ApplicationServiceError):
            binding.handler(context, {**navigate, 'url': 'http://127.0.0.1:10191/'})
        assert binding.handler(context, navigate)['refs_invalidated'] is True
        observed = binding.handler(context, {**rows['browser-page-snapshot'], 'session_id': session})
        ref = next(n['ref'] for n in observed['nodes'] if n['kind'] == 'interactive')
        action = {**rows['browser-page-interact'], 'session_id': session, 'ref': ref}
        with pytest.raises(ApplicationServiceError):
            binding.handler(context, {**action, 'confirm': False})
        assert binding.handler(context, action)['refs_invalidated'] is True
        with pytest.raises(ApplicationServiceError):
            binding.handler(context, action)
    finally:
        runtime.stop_all()


def test_invalid_open_reports_allowed_fields_without_opening_a_session(tmp_path):
    runtime = _runtime(tmp_path)
    binding = build_browser_control_application_service_binding(runtime)
    try:
        with pytest.raises(ApplicationServiceError) as error:
            binding.handler(_context(), {'action': 'session.open', 'url': 'http://127.0.0.1:10190'})
        assert 'allowed fields: action, device, policy, preview_origins, record_video, viewport' in str(error.value)
        assert runtime.list_sessions(_context())['sessions'] == []
    finally:
        runtime.stop_all()


def test_page_hotkeys_allow_plain_alphanumerics_and_reverse_tab_but_not_system_chords():
    request = {'action': 'interact', 'session_id': 'browser-' + 'a' * 32,
               'ref': 's1-n1', 'interaction': 'press', 'confirm': True}
    for key in ('p', 'P', '1', '3', 'Shift+Tab', 'Space'):
        assert validate_browser_interaction({**request, 'key': key})['arguments'] == {'key': key}
    for key in ('Control+w', 'Alt+F4', 'Meta+r', 'Shift+P', 'p1', '', '\n'):
        with pytest.raises(BrowserControlInvalidRequest):
            validate_browser_interaction({**request, 'key': key})
