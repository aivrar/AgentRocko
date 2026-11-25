"""An incompatible SDK candidate must never replace the usable runtime."""
from contextlib import redirect_stdout
from dataclasses import make_dataclass
import importlib.metadata
import io
from pathlib import Path
import sys
from types import ModuleType

import pytest

from agent_rocko import claude_sdk_upgrade_worker as worker
from .test_claude_sdk_update_staging import LeaseStore, installed, releases, status


@pytest.mark.parametrize('missing', [None, 'include_partial_messages', 'message_id', 'StreamEvent'])
def test_installer_checks_required_streaming_surface_before_activation(tmp_path, monkeypatch, missing):
    store = LeaseStore(tmp_path)
    with store.lock(update=True, writer=True), store.lock(writer=True):
        old = installed(store.directory() / ('release-' + 'a' * 32), '0.2.160')
        store.activate(old)
    before = store.record()
    sdk = ModuleType('claude_agent_sdk')
    options = {'tools', 'allowed_tools', 'mcp_servers', 'strict_mcp_config', 'permission_mode',
               'setting_sources', 'effort', 'skills', 'plugins', 'verbatim_prompts',
               'output_format', 'cli_path', 'include_partial_messages'}
    sdk.ClaudeAgentOptions = make_dataclass('ClaudeAgentOptions',
        [(name, object) for name in sorted(options - {missing})])
    sdk.AssistantMessage = make_dataclass('AssistantMessage',
        [(name, object) for name in ['content', 'model', 'message_id'] if name != missing])
    types = ModuleType('claude_agent_sdk.types')
    if missing != 'StreamEvent':
        types.StreamEvent = make_dataclass('StreamEvent', [('event', dict)])
    cli_version = ModuleType('claude_agent_sdk._cli_version')
    cli_version.__cli_version__ = '2.1.283'
    for name, module in [('claude_agent_sdk', sdk), ('claude_agent_sdk.types', types),
                         ('claude_agent_sdk._cli_version', cli_version)]:
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(importlib.metadata, 'version', lambda name: '0.2.161')
    monkeypatch.setattr(worker, 'latest_version', lambda: '0.2.161')
    monkeypatch.setattr(worker, 'install_dependencies', lambda *args: '0.2.161')
    check_storage = worker.check_storage
    monkeypatch.setattr(worker, 'check_storage', lambda tree, **kwargs: check_storage(tree))
    commands = []

    def run(command, tree, environment, *, timeout=90):
        commands.append(command)
        if 'venv' in command:
            entry = installed(tree, '0.2.161')
            sdk.__file__ = str((tree / entry['cli_path']).parent.parent / '__init__.py')
            return b''
        if '-c' in command:
            # Execute the exact install probe; no copied probe or fake success.
            output = io.StringIO()
            try:
                with redirect_stdout(output):
                    exec(command[command.index('-c') + 1], {})
            except (AssertionError, ImportError) as error:
                raise RuntimeError('SDK installation or compatibility check failed') from error
            return output.getvalue().encode()
        assert command[-1] == '--version'
        assert Path(command[0]).is_file()
        return b'2.1.283 (Claude Code)\n'

    monkeypatch.setattr(worker, 'run', run)
    if missing is None:
        worker.update(store)
        after = store.record()
        assert after['current']['sdk_version'] == '0.2.161'
        assert after['previous'] == before['current']
        assert status(store)['phase'] == 'updated'
        assert len([command for command in commands if command[-1] == '--version']) == 1
    else:
        with pytest.raises(RuntimeError, match='compatibility check failed'):
            worker.update(store)
        assert store.record() == before
        assert releases(store) == {before['current']['directory']}
        assert status(store)['phase'] == 'failed'
        assert not [command for command in commands if command[-1] == '--version']
    assert len([command for command in commands if '-c' in command]) == 1
    with store.execution() as paths:
        assert all(path.is_file() for path in paths)
