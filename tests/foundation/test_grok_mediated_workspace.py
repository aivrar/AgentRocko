"""A shared Grok route must not toggle MCP access across concurrent requests."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import sys
import threading

import pytest

from agent_rocko.harness_bootstrap import _write_grok_project_mcp
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.model_tool_contracts import ModelToolDefinition
from agent_rocko.native_cli_provider import GrokCliModelAdapter
import agent_rocko.native_cli_provider as native


def setup(tmp_path):
    legacy, mediated = tmp_path/'native', tmp_path/'mediated'
    legacy.mkdir()
    mediated.mkdir()
    executable = str(Path(sys.executable).resolve())
    _write_grok_project_mcp(legacy, executable)
    _write_grok_project_mcp(mediated, executable, enabled=False)
    adapter = GrokCliModelAdapter(executable=sys.executable,workspace_root=legacy,
        scratch_root=tmp_path,mcp_executable=executable,mediated_workspace_root=mediated)
    request = ModelRequest('boundary', (ModelMessage('user','Return one tool call.'),),
        tools=(ModelToolDefinition('fixture_read','Read fixture',{
            'type':'object','properties':{},'required':[],'additionalProperties':False}),))
    return adapter,request


def test_mixed_siblings_keep_exact_cwd_caller_and_configs(tmp_path,monkeypatch):
    adapter,request = setup(tmp_path)
    config = [root/'.grok/config.toml' for root in (adapter.workspace_root,adapter.mediated_workspace_root)]
    original = [path.read_bytes() for path in config]
    barrier = threading.Barrier(2)
    observed = {}
    def run(command,**kwargs):
        barrier.wait(timeout=5)
        caller = kwargs['environment']['AR_MCP_CALLER_ID']
        observed[caller] = (kwargs['cwd'],command[command.index('--cwd')+1])
        assert [path.read_bytes() for path in config] == original
        raise ModelProviderError('fixture_stop','stop after configuration validation')
    monkeypatch.setattr(native,'_run_bounded_process',run)
    def call(caller):
        bound = adapter.bind_caller(caller)
        task = request if caller == 'mediated' else replace(request,tools=())
        with pytest.raises(ModelProviderError,match='configuration validation'):
            bound.execute(task)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(call,['mediated','plain']))
    assert observed == {
        'mediated':(adapter.mediated_workspace_root,str(adapter.mediated_workspace_root)),
        'plain':(adapter.workspace_root,str(adapter.workspace_root))}
    assert [path.read_bytes() for path in config] == original
    assert not list(tmp_path.glob('agent-rocko-grok-*.json'))


@pytest.mark.parametrize('change',['missing','enabled','extra','hardlink'])
def test_missing_or_changed_mediated_config_starts_no_process(tmp_path,monkeypatch,change):
    adapter,request = setup(tmp_path)
    config = adapter.mediated_workspace_root/'.grok/config.toml'
    if change == 'missing':
        config.unlink()
    elif change == 'enabled':
        config.write_bytes(config.read_bytes().replace(b'false',b'true'))
    elif change == 'extra':
        config.write_bytes(config.read_bytes()+b'\n[mcp_servers.other]\nenabled=true\n')
    else:
        (tmp_path/'config-link').hardlink_to(config)
    calls = []
    monkeypatch.setattr(native,'_run_bounded_process',lambda *a,**kw:calls.append(a))
    with pytest.raises(ModelProviderError) as caught:
        adapter.execute(request)
    assert caught.value.code == 'cli_tool_boundary_unavailable'
    assert calls == [] and not list(tmp_path.glob('agent-rocko-grok-*.json'))


def test_mediated_workspace_is_required_when_ar_mcp_is_configured(tmp_path):
    adapter,request = setup(tmp_path)
    adapter.mediated_workspace_root = None
    with pytest.raises(ModelProviderError,match='not configured'):
        adapter.execute(request)
    assert not list(tmp_path.glob('agent-rocko-grok-*.json'))


def test_bootstrap_config_is_idempotent_and_never_overwrites(tmp_path):
    adapter,_request = setup(tmp_path)
    root = adapter.mediated_workspace_root
    config = root/'.grok/config.toml'
    before = config.stat().st_mtime_ns
    _write_grok_project_mcp(root,adapter.mcp_executable,enabled=False)
    assert config.stat().st_mtime_ns == before
    with pytest.raises(ValueError,match='differs'):
        _write_grok_project_mcp(root,adapter.mcp_executable,enabled=True)
    assert b'enabled = false' in config.read_bytes()
