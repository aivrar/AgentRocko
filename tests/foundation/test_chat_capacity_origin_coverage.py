"""Every concrete host capacity failure remains diagnosable in failed chats."""
import ast
from pathlib import Path

import pytest

from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.model_provider import ModelProviderError
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric


def _origins():
    root = Path(__file__).resolve().parents[2] / 'src' / 'agent_rocko'
    for name in ('mediated_model_tools', 'model_harness_runtime', 'model_provider', 'mediated_context_rollover'):
        tree = ast.parse((root / (name + '.py')).read_bytes())
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
                continue
            if node.func.id == 'ContextRolloverCapacityError':
                message = node.args[0]
            elif (node.func.id == 'ModelProviderError' and len(node.args) >= 2
                  and isinstance(node.args[0], ast.Constant)
                  and node.args[0].value == 'context_budget_exhausted'):
                message = node.args[1]
            else:
                continue
            if isinstance(message, ast.Constant):
                yield pytest.param(message.value, id=f'{name}-{node.lineno}')
            elif (isinstance(message, ast.BinOp) and isinstance(message.op, ast.Add)
                  and isinstance(message.left, ast.Constant)):
                yield pytest.param(message.left.value + 'PRIVATE_TOOL_ID', id=f'{name}-{node.lineno}-prefix')
            elif isinstance(message, ast.JoinedStr):
                text = ''.join(part.value for part in message.values if isinstance(part, ast.Constant))
                yield pytest.param(text, id=f'{name}-{node.lineno}-fstring')
            else:
                # Pass-through errors are tested at their concrete origin above.
                assert isinstance(message, ast.Call) and isinstance(message.func, ast.Name)
                assert message.func.id == 'str'


@pytest.mark.parametrize('message', list(_origins()))
def test_actual_capacity_origin_records_closed_reason(tmp_path, message):
    class Failing(_ToolExecutor):
        def execute(self, request, **options):
            raise ModelProviderError('context_budget_exhausted', message)
    fabric, broker, _ = _mediated_chat_fabric(tmp_path, Failing(()))
    with pytest.raises(ModelProviderError):
        fabric.chat(capsule_id='rocko', request_id='origin-reason', prompt='Check existing media.')
    capsule = fabric._chat_capsule('rocko')
    events = fabric.event_store.read_correlation(session_stream_id(capsule.session), 'origin-reason')
    failure = next(event for event in events if event.event_type == 'model.execution.failed')
    assert failure.payload['context_failure_reason'] != 'unspecified'
    assert 'PRIVATE_TOOL_ID' not in str(dict(failure.payload))
    assert broker.snapshot()['active_count'] == 0
