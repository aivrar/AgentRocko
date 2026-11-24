"""The observed route failure is actionable without disclosing private diagnostics."""
import pytest
from agent_rocko.comfy_workflow_runtime import _history_failure_message


def record(message, *, node='OmniRouteCLIP', kind='RuntimeError'):
    return {'status': {'messages': [['execution_error', {
        'node_id': '3', 'node_type': node, 'exception_type': kind,
        'exception_message': message, 'traceback': ['private stack with token-secret'],
        'current_inputs': {'text': 'private prompt'}, 'current_outputs': {'secret': 'key'}
    }]]}}


def test_observed_safe_reload_failure_has_recovery_guidance():
    message = _history_failure_message(record('This model cannot be safely reloaded on the requested GPU\n'))
    assert 'node 3 (OmniRouteCLIP): RuntimeError' in message
    assert 'supported component placement or compatible loader' in message
    assert 'do not repeat the unchanged graph' in message
    assert all(secret not in message for secret in ('token-secret', 'private prompt', 'private stack'))


@pytest.mark.parametrize('value', [
    'Stock Comfy routing could not create independent component weights',
    'Stock Comfy loader ignored independent component weights',
])
def test_independent_weight_failures_have_safe_recovery_guidance(value):
    message = _history_failure_message(record(value))
    assert 'supported component placement or compatible loader' in message
    assert all(secret not in message for secret in ('token-secret', 'private prompt', 'private stack'))


@pytest.mark.parametrize('value', [
    '/private/model/token-secret',
    'This model cannot be safely reloaded on the requested GPU: token-secret',
    'This model cannot be safely reloaded on the requested GPU' + ' ' * 4096,
    {'message': 'This model cannot be safely reloaded on the requested GPU', 'key': 'token-secret'},
])
def test_unknown_or_extended_exception_text_stays_private(value):
    message = _history_failure_message(record(value))
    assert message == 'ComfyUI failed at node 3 (OmniRouteCLIP): RuntimeError. See the instance log for details.'


@pytest.mark.parametrize('node,kind', [('SaveVideo','RuntimeError'),('OmniRouteCLIP','AttributeError')])
def test_known_words_on_another_node_or_exception_do_not_invent_a_cause(node, kind):
    message = _history_failure_message(record('This model cannot be safely reloaded on the requested GPU', node=node, kind=kind))
    assert 'supported component placement' not in message
