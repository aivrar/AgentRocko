"""Advertised catalogs cannot change execution, survive mismatches, or block updates."""
from contextlib import contextmanager
from copy import deepcopy
import json
import sys
from types import SimpleNamespace

import pytest

from agent_rocko import native_cli_model_catalog_store as catalogs
from agent_rocko import native_cli_upgrade_worker as worker
from agent_rocko.native_cli_runtime import write_document
from .test_native_cli_compatibility import updater_fixture
from .test_endpoint_configuration_service import manager, context
from agent_rocko.endpoint_configuration_service import handle_endpoint_configuration


ROWS = [{'model': 'future-model', 'display_name': 'Future model',
         'reasoning_efforts': ['low', 'medium'], 'default_reasoning_effort': 'medium',
         'input_modalities': ['text', 'image']}]


def fixture(tmp_path, monkeypatch):
    runtime, _ = updater_fixture(tmp_path, monkeypatch, 'cli.codex')
    reader = catalogs.NativeCliModelCatalogStore(tmp_path)
    reader.runtime = runtime
    monkeypatch.setattr(catalogs, 'probe_codex_models', lambda *args: deepcopy(ROWS))
    return runtime, reader


def test_refresh_pins_active_executable_and_status_never_probes(tmp_path, monkeypatch):
    runtime, reader = fixture(tmp_path, monkeypatch)
    active = deepcopy(runtime.record('cli.codex'))
    locked, called = [], []
    @contextmanager
    def lease(component):
        locked.append(component)
        try:
            yield
        finally:
            locked.pop()
    monkeypatch.setattr(runtime, 'lock', lease)
    def probe(executable, work):
        assert locked == ['cli.codex']
        assert executable == work / active['current']['directory'] / 'bin/codex'
        called.append(str(executable))
        return deepcopy(ROWS)
    monkeypatch.setattr(catalogs, 'probe_codex_models', probe)
    catalogs.refresh_cli_model_catalog(runtime, 'cli.codex')
    assert not locked and len(called) == 1
    expected = reader.snapshot()['codex_cli']
    assert expected['models'] == ROWS and expected['status'] == 'available'
    assert expected['cli_version'] == '1.2.3'
    assert 'not verified' in expected['detail']
    snapshot = reader.snapshot()
    assert set(snapshot) == {'codex_cli', 'grok_cli', 'claude_agent_sdk', 'antigravity_cli'}
    assert snapshot['codex_cli'] == expected and len(called) == 1
    assert runtime.record('cli.codex') == active
    catalogs.refresh_cli_model_catalog(runtime, 'cli.codex')
    assert len(called)==1, 'Fresh same-release metadata must not spawn Codex again at each startup'


@pytest.mark.parametrize('codex_state', ['absent', 'invalid', 'available'])
def test_missing_catalogs_are_explicit_without_probing_or_requiring_codex(tmp_path, monkeypatch, codex_state):
    runtime, reader = fixture(tmp_path, monkeypatch)
    if codex_state == 'available':
        catalogs.refresh_cli_model_catalog(runtime, 'cli.codex')
    original_record = runtime.record
    reads = []
    def record(component):
        reads.append(component)
        if component != 'cli.codex':
            return None
        if codex_state == 'absent':
            return None
        if codex_state == 'invalid':
            raise ValueError('invalid Codex record')
        return original_record(component)
    def forbidden(*args):
        raise AssertionError('status must not probe a provider')
    monkeypatch.setattr(runtime, 'record', record)
    monkeypatch.setattr(catalogs, 'probe_codex_models', forbidden)
    snapshot = reader.snapshot()
    assert reads == ['cli.codex', 'cli.grok', 'cli.antigravity']
    assert snapshot['codex_cli']['status'] == ('available' if codex_state == 'available' else 'unavailable')
    for transport, provider in (('grok_cli', 'Grok CLI'), ('claude_agent_sdk', 'Claude Agent SDK')):
        unsupported = snapshot[transport]
        assert unsupported['status'] == 'unavailable' and unsupported['models'] == []
        assert set(unsupported) == {'status', 'models', 'detail'}
        assert 'No saved model list' in unsupported['detail']
    assert 'Advanced' in snapshot['grok_cli']['detail']
    assert 'Advanced' in snapshot['claude_agent_sdk']['detail']


def test_failed_refresh_keeps_last_complete_catalog_across_releases(tmp_path, monkeypatch):
    runtime, reader = fixture(tmp_path, monkeypatch)
    catalogs.refresh_cli_model_catalog(runtime, 'cli.codex')
    before = reader.snapshot()['codex_cli']
    def fail(*args):
        raise RuntimeError('sensitive provider output must not be cached')
    monkeypatch.setattr(catalogs, 'probe_codex_models', fail)
    catalogs.refresh_cli_model_catalog(runtime, 'cli.codex', force=True)
    after = reader.snapshot()['codex_cli']
    assert after['status'] == 'stale' and after['models'] == before['models']
    assert after['checked_at_ns'] == before['checked_at_ns']
    path = runtime.directory('cli.codex') / 'model-catalog.json'
    assert 'sensitive' not in path.read_text()
    value = json.loads(path.read_text())
    value['identity']['artifact_sha256'] = 'f' * 64
    write_document(path, value)
    assert reader.snapshot()['codex_cli']['status'] == 'stale'
    catalogs.refresh_cli_model_catalog(runtime, 'cli.codex')
    assert reader.snapshot()['codex_cli']['models'] == before['models']
    assert 'list not refreshed' in reader.snapshot()['codex_cli']['detail']


@pytest.mark.parametrize('mutation', ['oversized', 'bad_row', 'changed_executable'])
def test_invalid_metadata_or_changed_executable_cannot_publish_available_catalog(tmp_path, monkeypatch, mutation):
    runtime, reader = fixture(tmp_path, monkeypatch)
    def probe(executable, work):
        if mutation == 'changed_executable':
            executable.write_bytes(executable.read_bytes() + b'changed')
        return [{**ROWS[0], 'model': 'x' * 600}] if mutation == 'bad_row' else deepcopy(ROWS)
    monkeypatch.setattr(catalogs, 'probe_codex_models', probe)
    catalogs.refresh_cli_model_catalog(runtime, 'cli.codex')
    if mutation == 'oversized':
        (runtime.directory('cli.codex') / 'model-catalog.json').write_bytes(b' ' * (catalogs.MAX_CATALOG_BYTES + 1))
    assert reader.snapshot()['codex_cli']['status'] == 'unavailable'
    assert reader.snapshot()['codex_cli']['models'] == []


def test_busy_refresh_and_other_cli_never_launch_or_change_runtime(tmp_path, monkeypatch):
    runtime, reader = fixture(tmp_path, monkeypatch)
    def forbidden(*args):
        raise AssertionError('must not probe')
    monkeypatch.setattr(catalogs, 'probe_codex_models', forbidden)
    catalogs.refresh_cli_model_catalog(runtime, 'cli.grok')
    def busy(*args):
        raise BlockingIOError('busy')
    monkeypatch.setattr(runtime, 'lock', busy)
    catalogs.refresh_cli_model_catalog(runtime, 'cli.codex')
    assert reader.snapshot()['codex_cli']['status'] == 'unavailable'


def test_normal_endpoint_status_exposes_choices_without_changing_saved_routes(tmp_path, monkeypatch):
    runtime, reader = fixture(tmp_path, monkeypatch)
    catalogs.refresh_cli_model_catalog(runtime, 'cli.codex')
    service = manager(tmp_path)
    before = service.harness_settings.snapshot(), service.store.snapshot()
    result = handle_endpoint_configuration(service, context(), {'action': 'endpoints.status'})
    assert result['cli_model_catalogs']['codex_cli']['models'] == ROWS
    assert 'No recommendation data from Codex.' in result['cli_model_catalogs']['codex_cli']['detail']
    assert result['cli_model_catalogs']['grok_cli']['status'] == 'unavailable'
    assert result['cli_model_catalogs']['claude_agent_sdk']['status'] == 'unavailable'
    assert (service.harness_settings.snapshot(), service.store.snapshot()) == before


def test_grok_catalog_is_release_bound_cached_and_does_not_change_routes(tmp_path, monkeypatch):
    runtime, _ = updater_fixture(tmp_path, monkeypatch, 'cli.grok')
    calls = []
    monkeypatch.setattr(catalogs, 'probe_grok_models', lambda *args: calls.append(args) or deepcopy(ROWS))
    before = deepcopy(runtime.record('cli.grok'))
    catalogs.refresh_cli_model_catalog(runtime, 'cli.grok')
    catalogs.refresh_cli_model_catalog(runtime, 'cli.grok')
    reader = catalogs.NativeCliModelCatalogStore(tmp_path)
    assert reader.snapshot()['grok_cli']['models'] == ROWS
    assert len(calls) == 1 and runtime.record('cli.grok') == before
    path = runtime.directory('cli.grok') / 'model-catalog.json'
    bad = json.loads(path.read_text()); bad['identity']['executable_sha256'] = '0' * 64
    write_document(path, bad)
    assert reader.snapshot()['grok_cli']['status'] == 'stale'


@pytest.mark.skipif(sys.platform != 'linux', reason='Linux SDK release locks')
def test_claude_catalog_uses_the_pinned_sdk_interpreter_and_cli(tmp_path, monkeypatch):
    from agent_rocko.claude_sdk_runtime import ClaudeSdkRuntimeStore
    from .test_claude_sdk_runtime import installed
    runtime = ClaudeSdkRuntimeStore(tmp_path)
    tree = runtime.directory() / ('release-' + 'a' * 32)
    entry = installed(tree, '0.2.173'); runtime.activate(entry)
    calls = []
    def probe(executable, work, python):
        calls.append((executable, python)); assert work == runtime.directory()
        assert (python, executable) == runtime.paths(entry)
        return deepcopy(ROWS)
    monkeypatch.setattr(catalogs, 'probe_claude_models', probe)
    catalogs.refresh_cli_model_catalog(runtime, 'cli.claude')
    snapshot = catalogs.NativeCliModelCatalogStore(tmp_path).snapshot()
    assert snapshot['claude_agent_sdk']['models'] == ROWS and len(calls) == 1
    assert snapshot['claude_agent_sdk']['cli_version'] == entry['cli_version']


@pytest.mark.parametrize('component', ['cli.codex', 'cli.claude'])
@pytest.mark.parametrize('failure', [False, True])
@pytest.mark.parametrize('manual', [False, True])
def test_sdk_update_refreshes_metadata_even_if_update_fails(tmp_path, monkeypatch, failure, manual, component):
    from agent_rocko import claude_sdk_upgrade_worker
    calls = []
    monkeypatch.setattr(worker, 'os', SimpleNamespace(name='posix', uname=lambda: SimpleNamespace(machine='x86_64')))
    monkeypatch.setattr(sys, 'argv', ['updater', '--state-root', str(tmp_path), '--component', component, *(['--refresh-catalog'] if manual else [])])
    def update(store):
        assert store.component == component
        if failure:
            raise ValueError('original update failure')
    monkeypatch.setattr(claude_sdk_upgrade_worker, 'update', update)
    monkeypatch.setattr(catalogs, 'refresh_cli_model_catalog', lambda store, component, *, force=False: calls.append((component, force)))
    if failure:
        with pytest.raises(ValueError, match='original update failure'):
            worker.main()
    else:
        worker.main()
    assert calls == [(component, manual)]


@pytest.mark.parametrize("response", [[], [{}], None])
def test_incomplete_update_keeps_previous_models_and_release(tmp_path, monkeypatch, response):
    runtime, reader = fixture(tmp_path, monkeypatch)
    catalogs.refresh_cli_model_catalog(runtime, "cli.codex")
    before = reader.snapshot()["codex_cli"]
    def incomplete(*args):
        if response is None:
            raise ValueError("catalog page missing")
        return response
    monkeypatch.setattr(catalogs, "probe_codex_models", incomplete)
    catalogs.refresh_cli_model_catalog(runtime, "cli.codex", force=True)
    after = reader.snapshot()["codex_cli"]
    assert after["models"] == before["models"] and after["status"] == "stale"


def test_codex_refresh_uses_signed_in_auth_home_and_falls_back(tmp_path, monkeypatch):
    runtime, reader = fixture(tmp_path, monkeypatch)
    fake_home = tmp_path / "worker-home"
    (fake_home / ".codex").mkdir(parents=True)
    monkeypatch.setattr(catalogs, "_signed_in_auth_home", lambda store, transport, preferred_role=None: fake_home if transport == "codex_cli" else None)

    seen = []
    astra_rows = [{
        "model": "gpt-6.3-astra",
        "display_name": "GPT-6.3-Astra",
        "reasoning_efforts": ["low", "medium", "high"],
        "default_reasoning_effort": "medium",
        "input_modalities": ["text", "image"],
    }]

    def probe(executable, work, *, auth_home=None):
        seen.append(auth_home)
        return deepcopy(astra_rows) if auth_home == fake_home else deepcopy(ROWS)

    monkeypatch.setattr(catalogs, "probe_codex_models", probe)
    catalogs.refresh_cli_model_catalog(runtime, "cli.codex", force=True)
    assert seen == [fake_home]
    assert [row["model"] for row in reader.snapshot()["codex_cli"]["models"]] == ["gpt-6.3-astra"]

    # If the signed-in probe fails, refresh falls back to unauthenticated discovery.
    seen.clear()

    def probe_fallback(executable, work, *, auth_home=None):
        seen.append(auth_home)
        if auth_home is not None:
            raise RuntimeError("transient auth probe error")
        return deepcopy(ROWS)

    monkeypatch.setattr(catalogs, "probe_codex_models", probe_fallback)
    catalogs.refresh_cli_model_catalog(runtime, "cli.codex", force=True)
    assert seen == [fake_home, None]
    assert [row["model"] for row in reader.snapshot()["codex_cli"]["models"]] == ["future-model"]


def test_signed_in_auth_home_prefers_store_state_root_for_codex_sdk(tmp_path):
    from agent_rocko.claude_sdk_runtime import CodexSdkRuntimeStore
    from agent_rocko.native_cli_auth import _portable_home

    store = CodexSdkRuntimeStore(tmp_path)
    worker_home = _portable_home(tmp_path, "worker")
    codex_dir = worker_home / ".codex"
    codex_dir.mkdir(parents=True)
    (codex_dir / "auth.json").write_text('{"tokens": {"access_token": "tok"}}', encoding="utf-8")
    assert catalogs._signed_in_auth_home(store, "codex_cli") == worker_home
