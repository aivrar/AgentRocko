import hashlib
import os
import shutil
import sys
import threading
from types import SimpleNamespace

import pytest

from agent_rocko import claude_sdk_upgrade_worker as worker
from agent_rocko.claude_sdk_runtime import ClaudeSdkRuntimeStore
from agent_rocko.native_cli_runtime import write_document

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Linux runtime locks and process lifetime")


def installed(tree, version):
    python = tree / 'bin/python'
    cli = tree / 'lib/python3.14/site-packages/claude_agent_sdk/_bundled/claude'
    for path in (python, cli):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'fixture-executable')
    return {'directory': tree.name, 'sdk_version': version, 'cli_version': '2.1.283',
            'cli_path': cli.relative_to(tree).as_posix(), 'cli_bytes': cli.stat().st_size,
            'cli_sha256': hashlib.sha256(cli.read_bytes()).hexdigest()}


def test_startup_checks_each_time_installs_only_changes_and_preserves_failed_update(tmp_path, monkeypatch):
    store = ClaudeSdkRuntimeStore(tmp_path)
    checks, installs = [], []
    version = ['0.2.160']
    def latest():
        checks.append(1)
        return version[0]
    def install(tree, chosen):
        installs.append(chosen)
        return installed(tree, chosen)
    monkeypatch.setattr(worker, 'latest_version', latest)
    monkeypatch.setattr(worker, 'install', install)
    worker.update(store)
    first = store.record()
    worker.update(store)
    assert len(checks) == 2 and installs == ['0.2.160'] and store.record() == first
    version[0] = '0.2.161'
    worker.update(store)
    second = store.record()
    assert second['previous'] == first['current']
    version[0] = '0.2.162'
    def failed(tree, chosen):
        (tree / 'partial').write_bytes(b'incomplete')
        raise RuntimeError('fixture install failure')
    monkeypatch.setattr(worker, 'install', failed)
    with pytest.raises(RuntimeError, match='fixture install failure'):
        worker.update(store)
    assert store.record() == second
    assert {p.name for p in store.root.glob('release-*')} == {second['current']['directory'], second['previous']['directory']}


def test_update_during_a_call_publishes_and_lease_survives_relocation(tmp_path, monkeypatch):
    store = ClaudeSdkRuntimeStore(tmp_path / 'original')
    version = ['0.2.160']
    monkeypatch.setattr(worker, 'latest_version', lambda: version[0])
    monkeypatch.setattr(worker, 'install', installed)
    worker.update(store)
    original = store.record()
    version[0] = '0.2.161'
    installs = []
    def install(tree, chosen):
        installs.append(chosen)
        return installed(tree, chosen)
    monkeypatch.setattr(worker, 'install', install)
    with store.execution() as (python, cli):
        assert python.is_file() and cli.is_file()
        worker.update(store)
        assert installs == ['0.2.161']
        assert store.record()['current']['sdk_version'] == '0.2.161'
        assert store.record()['previous'] == original['current']
        assert __import__('json').loads((store.root / 'status.json').read_text())['phase'] == 'updated'
        assert python.is_file() and cli.is_file()
    moved = tmp_path / 'moved'
    shutil.copytree(tmp_path / 'original', moved)
    shutil.rmtree(tmp_path / 'original')
    with ClaudeSdkRuntimeStore(moved).execution() as paths:
        assert all(path.is_relative_to(moved) and path.is_file() for path in paths)


def test_publication_error_after_replace_never_deletes_published_release(tmp_path, monkeypatch):
    store = ClaudeSdkRuntimeStore(tmp_path)
    monkeypatch.setattr(worker, 'latest_version', lambda: '0.2.160')
    monkeypatch.setattr(worker, 'install', installed)
    activate = store.activate
    def interrupted(entry):
        activate(entry)
        raise OSError('fsync failure after replacement')
    monkeypatch.setattr(store, 'activate', interrupted)
    worker.update(store)
    assert store.record()['current']['sdk_version'] == '0.2.160'
    with store.execution() as paths:
        assert all(path.is_file() for path in paths)


@pytest.mark.parametrize('change', ['null_current', 'escape', 'link'])
def test_release_record_rejects_invalid_or_escaping_paths(tmp_path, change):
    store = ClaudeSdkRuntimeStore(tmp_path)
    tree = store.directory() / ('release-' + 'a' * 32)
    entry = installed(tree, '0.2.160')
    if change == 'null_current':
        entry = None
    elif change == 'escape':
        entry['cli_path'] = '../lib/python3.14/site-packages/claude_agent_sdk/_bundled/claude'
    else:
        cli = tree / entry['cli_path']
        cli.unlink()
        cli.symlink_to(sys.executable)
    write_document(store.directory() / 'active.json', {'schema_version': 1, 'current': entry, 'previous': None})
    with pytest.raises(ValueError):
        store.record()


def test_install_storage_guard_stops_a_running_command(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, 'MAX_ENV_BYTES', 32)
    with pytest.raises(ValueError, match='storage bound'):
        worker.run([sys.executable, '-I', '-c',
                    "from pathlib import Path; import time; Path('large').write_bytes(b'x'*64); time.sleep(10)"],
                   tmp_path, {'PATH': '/usr/bin:/bin'}, timeout=3)


def test_managed_adapter_pins_python_and_bundle_until_call_cleanup(tmp_path, monkeypatch):
    from agent_rocko.claude_sdk_provider import ClaudeSdkModelAdapter
    from agent_rocko.native_cli_provider import NativeCliModelAdapter
    store = ClaudeSdkRuntimeStore(tmp_path)
    tree = store.directory() / ('release-' + 'b' * 32)
    store.activate(installed(tree, '0.2.160'))
    (tmp_path / 'workspace').mkdir()
    (tmp_path / 'scratch').mkdir()
    adapter = ClaudeSdkModelAdapter(executable=sys.executable, managed_sdk_state_root=tmp_path,
                                   workspace_root=tmp_path / 'workspace', scratch_root=tmp_path / 'scratch')
    def execute(bound, request, **kwargs):
        with pytest.raises(BlockingIOError), store.lock(writer=True):
            pytest.fail('writer acquired while call is active')
        command = bound._command(SimpleNamespace(tools=(), require_json_object=False, max_output_tokens=128), None)
        assert command[0] == str(tree / 'bin/python')
        assert command[command.index('--cli-path') + 1] == str(tree / store.record()['current']['cli_path'])
        assert adapter.executable == sys.executable and adapter.sdk_cli_path is None
        return 'finished'
    monkeypatch.setattr(NativeCliModelAdapter, '_execute_pinned', execute)
    assert adapter._execute(None, cancellation=None, on_stream_event=None, process_observer=None) == 'finished'
    with store.lock(writer=True):
        pass


def test_requested_update_includes_sdk_in_the_owned_sequence(tmp_path, monkeypatch):
    from agent_rocko import native_cli_startup as startup
    from agent_rocko.resource_contracts import ResourceVector
    calls = []
    class Runner:
        def __init__(self, *args, **kwargs):
            assert kwargs['containment'] == 'containment'
        def run(self, request, argv, **kwargs):
            calls.append(argv[argv.index('--component') + 1])
            return SimpleNamespace(status='completed', log_path='bounded-log')
    monkeypatch.setattr(startup, 'ResourceGovernedNativeProcessRunner', Runner)
    config = SimpleNamespace(owner_instance_id='owner', activity_resources={
        'component_download': ResourceVector(100, 1048576, 1, 0, 0, {}),
        'component_probe': ResourceVector(250, 2097152, 1, 1048576, 1048576, {})})
    composition = SimpleNamespace(state_root=tmp_path, log_root=tmp_path / 'logs',
        resource_configuration=config, resource_broker='broker', containment='containment',
        operation_log=SimpleNamespace(emit=lambda **kwargs: None))
    authority = startup.NativeCliStartupUpdates(composition)
    authority.run_selected(['cli.codex', 'cli.grok', 'cli.claude'], threading.Event())
    assert calls == ['cli.codex', 'cli.grok', 'cli.claude']
    observed = authority.observe()['components']
    assert len(observed) == 4
    assert {item['component_id'] for item in observed} == {'cli.codex', 'cli.grok', 'cli.claude', 'cli.antigravity'}
    authority.stop()
