"""The host's execution boundary survives an empty final-turn tool catalog."""
import json
import sys
from contextlib import contextmanager

import pytest

import agent_rocko.native_cli_provider as cli
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.model_provider import ModelProviderError
from .test_mediated_tool_execution import _environment, _fixture_registry, _turn_runner
from .test_native_cli_provider import _captured


def _setup(tmp_path, monkeypatch, adapter_type, with_mcp, max_turns):
    env = _environment(tmp_path)
    isolated = tmp_path / 'mediated'
    isolated.mkdir()
    adapter = adapter_type(
        executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path,
        mcp_executable=sys.executable if with_mcp else None,
        **({'mediated_workspace_root': isolated} if adapter_type is cli.GrokCliModelAdapter else {}),
    )
    if with_mcp:
        config = isolated / '.grok' / 'config.toml'
        config.parent.mkdir()
        config.write_bytes(cli._grok_mcp_config_bytes(adapter.mcp_executable, enabled=False))
    adapter.route = env.binding.route
    monkeypatch.setattr(cli.NativeCliModelAdapter, 'process_group_recovery_supported', property(lambda _self: True))
    monkeypatch.setattr(cli, 'bounded_native_cpu_launch', lambda command, environment, **_kw: (command, environment))
    calls, effects = [], []

    def process(command, **kwargs):
        calls.append((command, kwargs))
        content = 'Done.'
        if max_turns == 2 and len(calls) == 1:
            content = json.dumps({'type': 'tool_calls', **({'content': ''} if adapter_type is cli.GrokCliModelAdapter else {}), 'calls': [
                {'call_id': 'read-once', 'name': 'fixture_operation', 'arguments': {'value': 1}},
            ]})
        if adapter_type is cli.CodexCliModelAdapter:
            stdout = (json.dumps({'type': 'item.completed', 'item': {'type': 'agent_message', 'text': content}})
                      + '\n{"type":"turn.completed"}\n').encode()
        else:
            stdout = json.dumps({'result': {'text': content, 'model': adapter.route.model,
                                          'stopReason': 'end_turn'}}).encode()
        return _captured(stdout)

    monkeypatch.setattr(cli, '_run_bounded_process', process)
    registry = _fixture_registry(lambda _ctx, args: effects.append(args['value']) or args)
    request = ModelRequest('mode-test', (ModelMessage('user', 'Read once if a tool turn is available, then finish.'),),
                           max_output_tokens=512, stream=False)
    return env, adapter, registry, request, calls, effects, isolated


@pytest.mark.parametrize('adapter_type', [cli.CodexCliModelAdapter, cli.GrokCliModelAdapter])
@pytest.mark.parametrize('with_mcp', [False, True])
@pytest.mark.parametrize('max_turns', [1, 2])
def test_final_answer_keeps_host_execution_boundary(tmp_path, monkeypatch, adapter_type, with_mcp, max_turns):
    env, adapter, registry, request, calls, effects, isolated = _setup(
        tmp_path, monkeypatch, adapter_type, with_mcp, max_turns)
    runner, _ = _turn_runner(env, adapter, registry, max_turns=max_turns)
    result = runner.run(request)
    assert result.final_result.content == 'Done.'
    assert len(calls) == max_turns and effects == ([1] if max_turns == 2 else [])
    for command, kwargs in calls:
        if adapter_type is cli.CodexCliModelAdapter:
            for feature in ('shell_tool', 'apps', 'plugins', 'goals'):
                assert f'features.{feature}=false' in command
            if with_mcp:
                assert 'mcp_servers.agent_rocko.enabled=false' in command
                assert 'mcp_servers.agent_rocko.required=false' in command
        else:
            assert kwargs['cwd'] == (isolated if with_mcp else tmp_path)
    # Running through the host never changes a shared adapter's native behavior.
    adapter.execute(request)
    native_command, native_kwargs = calls[-1]
    if adapter_type is cli.CodexCliModelAdapter:
        assert 'features.shell_tool=false' not in native_command
        if with_mcp:
            assert 'mcp_servers.agent_rocko.required=true' in native_command
    else:
        assert native_kwargs['cwd'] == tmp_path
    events = runner._events(request.request_id)
    restarted, _ = _turn_runner(env, adapter, registry, max_turns=max_turns)
    assert restarted.run(request).replayed
    assert restarted._events(request.request_id) == events and len(calls) == max_turns + 1


@pytest.mark.parametrize('adapter_type', [cli.CodexCliModelAdapter, cli.GrokCliModelAdapter])
def test_pre_fix_completed_request_replays_without_new_cli_call(tmp_path, monkeypatch, adapter_type):
    env, adapter, registry, request, calls, _effects, _isolated = _setup(
        tmp_path, monkeypatch, adapter_type, True, 1)
    original, _ = _turn_runner(env, adapter, registry, max_turns=1)
    # Exercise the old unbound dispatch to save the exact historical request.
    original.provider = adapter
    old_result = original.run(request)
    events = original._events(request.request_id)
    restarted, _ = _turn_runner(env, adapter, registry, max_turns=1)
    replay = restarted.run(request)
    assert replay.replayed and replay.final_result == old_result.final_result
    assert restarted._events(request.request_id) == events and len(calls) == 1


def test_managed_runtime_and_caller_binding_retain_mediated_mode(tmp_path, monkeypatch):
    from agent_rocko.native_cli_runtime import NativeCliRuntimeStore

    env, adapter, registry, request, calls, _effects, _isolated = _setup(
        tmp_path, monkeypatch, cli.CodexCliModelAdapter, True, 1)
    adapter.managed_cli_state_root = tmp_path / 'runtime'
    leases = []

    @contextmanager
    def execution(_store, component_id, _executable):
        leases.append(('start', component_id))
        try:
            yield sys.executable
        finally:
            leases.append(('stop', component_id))

    monkeypatch.setattr(NativeCliRuntimeStore, 'execution', execution)
    runner, _ = _turn_runner(env, adapter.bind_caller('capsule-worker'), registry, max_turns=1)
    runner.run(request)
    assert leases == [('start', 'cli.codex'), ('stop', 'cli.codex')]
    assert calls[0][1]['environment']['AR_MCP_CALLER_ID'] == 'capsule-worker'
    assert 'mcp_servers.agent_rocko.enabled=false' in calls[0][0]
    assert 'features.shell_tool=false' in calls[0][0]


def test_final_grok_turn_refuses_changed_isolation_before_process_start(tmp_path, monkeypatch):
    env, adapter, registry, request, calls, _effects, isolated = _setup(
        tmp_path, monkeypatch, cli.GrokCliModelAdapter, True, 1)
    (isolated / '.grok' / 'config.toml').write_text('enabled = true\n', encoding='utf8')
    runner, _ = _turn_runner(env, adapter, registry, max_turns=1)
    with pytest.raises(ModelProviderError, match='configuration changed'):
        runner.run(request)
    assert calls == []
