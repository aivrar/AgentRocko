import json
from pathlib import Path

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from agent_rocko.hugging_face_access import (
    HuggingFaceAccess,
    hugging_face_headers,
    require_local_ui,
)
from agent_rocko.provider_credentials import (
    ProviderCredentialAuthority,
    ProviderCredentialIntegrityError,
)

TOKEN = 'hf_OnlySyntheticTestMaterial123'


def test_saved_token_survives_new_authority_and_never_enters_metadata(tmp_path: Path):
    vault = ProviderCredentialAuthority(tmp_path / 'credentials')
    vault.save('openrouter', 'unrelated', 'other-test-secret', base_url='https://openrouter.ai')
    access = HuggingFaceAccess(vault)
    assert access.status() == {'schema_version': 1, 'configured': False}
    assert access.token() is None
    assert access.save(TOKEN) == {'schema_version': 1, 'configured': True}
    restarted = HuggingFaceAccess(ProviderCredentialAuthority(tmp_path / 'credentials'))
    assert restarted.token() == TOKEN
    assert TOKEN not in json.dumps(restarted.status())
    assert TOKEN not in vault.vault_path.read_text(encoding='utf-8')
    assert restarted.clear() == {'schema_version': 1, 'configured': False}
    assert access.token() is None
    assert vault.get('openrouter:unrelated') == 'other-test-secret'


@pytest.mark.parametrize('value', ['', 'plain', 'hf_', 'hf_x\n', 'hf_x y', 'hf_é', 'hf_' + 'x' * 510, 42, None])
def test_invalid_tokens_preserve_previous_saved_value(tmp_path: Path, value):
    access = HuggingFaceAccess(ProviderCredentialAuthority(tmp_path))
    access.save(TOKEN)
    with pytest.raises((ValueError, TypeError)) as error:
        access.save(value)
    assert access.token() == TOKEN
    assert TOKEN not in str(error.value)


def test_corrupt_vault_and_invalid_stored_token_fail_closed(tmp_path: Path):
    vault = ProviderCredentialAuthority(tmp_path)
    vault.save('huggingface', 'models', 'not-an-hf-token', base_url='https://huggingface.co')
    access = HuggingFaceAccess(vault)
    with pytest.raises((ValueError, TypeError)):
        access.token()
    vault.vault_path.write_text('{bad-vault', encoding='utf-8')
    with pytest.raises(ProviderCredentialIntegrityError):
        access.token()
    with pytest.raises(ProviderCredentialIntegrityError):
        access.status()


@pytest.mark.parametrize('url', [
    'https://huggingface.co/org/model/resolve/main/file',
    'https://huggingface.co:443/api/models/org/model',
])
def test_header_only_for_exact_hugging_face_origin(url):
    assert hugging_face_headers(url, TOKEN) == {'Authorization': f'Bearer {TOKEN}'}
    assert hugging_face_headers(url, None) == {}


@pytest.mark.parametrize('url', [
    'https://cdn-lfs.huggingface.co/file',
    'https://cas-bridge.xethub.hf.co/file',
    'https://huggingface.co.evil.example/file',
    'https://other.example/?next=huggingface.co',
    'http://huggingface.co/file',
    'https://huggingface.co:444/file',
    'https://user@huggingface.co/file',
    'https://huggingface.co@other.example/file',
])
def test_token_is_not_forwarded_to_cdn_or_other_origins(url):
    assert hugging_face_headers(url, TOKEN) == {}


@pytest.mark.parametrize('principal', [
    ApplicationPrincipal.internal('first-party-ui:pretend', ('models:manage',)),
    ApplicationPrincipal('external', 'http', ('models:manage',), True, False),
    ApplicationPrincipal('first-party-ui:pretend', 'http', ('models:manage',), True, True),
    ApplicationPrincipal('first-party-ui:pretend', 'http', ('models:manage',), False, False),
])
def test_only_authenticated_local_ui_can_manage_token(principal):
    with pytest.raises(ApplicationServiceError) as error:
        require_local_ui(ApplicationServiceContext('test-hf-access', principal))
    assert error.value.status == 403


def test_local_ui_management_allowed():
    principal = ApplicationPrincipal('first-party-ui:owner-' + 'a' * 32, 'http', ('models:manage',), True, False)
    require_local_ui(ApplicationServiceContext('test-hf-access', principal))


def test_hub_actions_save_clear_and_status_never_return_secret(tmp_path: Path):
    from agent_rocko.model_hub import ModelHubDownloadManager
    from agent_rocko.model_hub_application_services import build_model_hub_application_service_bindings

    access = HuggingFaceAccess(ProviderCredentialAuthority(tmp_path / 'credentials'))
    manager = ModelHubDownloadManager(tmp_path / 'hub', hugging_face_access=access)
    bindings = {item.capability_id: item.handler for item in build_model_hub_application_service_bindings(manager)}
    ui = ApplicationServiceContext('hf-ui-save', ApplicationPrincipal('first-party-ui:owner-' + 'b' * 32, 'http', ('models:manage',), True, False))
    internal = ApplicationServiceContext('hf-orchestrator', ApplicationPrincipal.internal('rocko', ('models:manage',)))
    try:
        result = bindings['models.hub.manage'](ui, {'action': 'credential_save', 'token': TOKEN})
        assert result == {'schema_version': 1, 'configured': True}
        assert access.token() == TOKEN
        assert bindings['models.hub.read'](internal, {'action': 'credential_status'}) == result
        with pytest.raises(ApplicationServiceError) as denied:
            bindings['models.hub.manage'](internal, {'action': 'credential_clear'})
        assert denied.value.status == 403
        assert access.token() == TOKEN
        with pytest.raises(ApplicationServiceError):
            bindings['models.hub.manage'](ui, {'action': 'credential_save', 'token': TOKEN, 'credential_ref': 'openrouter:other'})
        cleared = bindings['models.hub.manage'](ui, {'action': 'credential_clear'})
        assert cleared == {'schema_version': 1, 'configured': False}
        assert TOKEN not in json.dumps([result, cleared])
    finally:
        manager.shutdown()


def test_cancelled_hub_request_does_not_save_token(tmp_path: Path):
    import threading
    from agent_rocko.model_hub import ModelHubDownloadManager
    from agent_rocko.model_hub_application_services import build_model_hub_application_service_bindings

    access = HuggingFaceAccess(ProviderCredentialAuthority(tmp_path / 'credentials'))
    manager = ModelHubDownloadManager(tmp_path / 'hub', hugging_face_access=access)
    manage = next(item.handler for item in build_model_hub_application_service_bindings(manager) if item.capability_id == 'models.hub.manage')
    event = threading.Event()
    event.set()
    ui = ApplicationServiceContext('hf-cancelled', ApplicationPrincipal('first-party-ui:test', 'http', ('models:manage',), True, False), cancel_event=event)
    try:
        with pytest.raises(ApplicationServiceError):
            manage(ui, {'action': 'credential_save', 'token': TOKEN})
        assert access.token() is None
    finally:
        manager.shutdown()


def test_metadata_redirect_rebuilds_header_for_each_origin():
    from urllib.request import Request
    from agent_rocko.hugging_face_access import HuggingFaceRedirectHandler

    handler = HuggingFaceRedirectHandler(TOKEN)
    first = Request('https://huggingface.co/api/models/Test/Model', headers={'Authorization': f'Bearer {TOKEN}'})
    cdn = handler.redirect_request(first, None, 302, 'Found', {}, 'https://cdn.example/file')
    assert cdn is not None
    assert 'authorization' not in {name.lower() for name, _value in cdn.header_items()}
    assert TOKEN not in str(cdn.header_items())
    back = handler.redirect_request(cdn, None, 302, 'Found', {}, 'https://huggingface.co/api/models/Test/Model')
    assert dict(back.header_items())['Authorization'] == f'Bearer {TOKEN}'
    with pytest.raises(ValueError):
        handler.redirect_request(first, None, 302, 'Found', {}, 'http://huggingface.co/file')


def test_metadata_auth_errors_are_actionable_and_redacted(monkeypatch):
    import urllib.error
    from agent_rocko import model_hub

    captured = []
    class Opener:
        def open(self, request, timeout):
            captured.append(request)
            raise urllib.error.HTTPError(request.full_url, 403, TOKEN, {}, None)
    monkeypatch.setattr(model_hub.urllib.request, 'build_opener', lambda *args: Opener())
    with pytest.raises(model_hub.ModelHubUnavailable) as failure:
        model_hub._read_json('https://huggingface.co/api/models/Test/Gated', token=TOKEN)
    assert captured[0].get_header('Authorization') == f'Bearer {TOKEN}'
    assert TOKEN not in str(failure.value)
    assert 'token' in str(failure.value) and 'model access' in str(failure.value)


def test_worker_reads_secret_only_from_bounded_stdin(monkeypatch, tmp_path, capsys):
    import io
    from types import SimpleNamespace
    from agent_rocko import model_hub_download_worker as worker

    calls = []
    monkeypatch.setattr(worker, 'download', lambda *args, **kwargs: calls.append((args, kwargs)))
    monkeypatch.setattr(worker.sys, 'stdin', SimpleNamespace(buffer=io.BytesIO(json.dumps({'token': TOKEN}).encode())))
    args = ['worker', 'file', 'https://huggingface.co/Test/Model/resolve/' + 'a' * 40 + '/file', str(tmp_path / 'file'), '128', '12', '-', '--credential-stdin']
    assert worker.main(args) == 0
    assert calls[0][1]['token'] == TOKEN
    assert TOKEN not in capsys.readouterr().out
    for invalid in [b'x' * 1025, b'{}', b'{"token":42}', json.dumps({'token': TOKEN, 'extra': True}).encode()]:
        monkeypatch.setattr(worker.sys, 'stdin', SimpleNamespace(buffer=io.BytesIO(invalid)))
        assert worker.main(args) == 1
        assert len(calls) == 1
        assert TOKEN not in capsys.readouterr().out


def test_worker_redirect_never_forwards_secret_to_cdn(monkeypatch):
    import urllib.error
    from agent_rocko import model_hub_download_worker as worker

    captured = []
    class Response:
        status = 200
        def getcode(self):
            return self.status
    class Opener:
        def open(self, request, timeout):
            captured.append(request)
            if len(captured) == 1:
                raise urllib.error.HTTPError(request.full_url, 302, 'Found', {'Location': 'https://cdn.example/file'}, None)
            return Response()
    monkeypatch.setattr(worker.urllib.request, 'build_opener', lambda *args: Opener())
    monkeypatch.setattr(worker, '_public_https_url', lambda url: None)
    _, final = worker._open('https://huggingface.co/Test/Model/resolve/main/file', offset=5, token=TOKEN)
    assert final == 'https://cdn.example/file'
    assert captured[0].get_header('Authorization') == f'Bearer {TOKEN}'
    assert captured[1].get_header('Authorization') is None
    assert captured[1].get_header('Range') == 'bytes=5-'


@pytest.mark.parametrize('pipe_failure', [False, True])
def test_manager_private_pipe_redaction_and_cleanup(monkeypatch, tmp_path, pipe_failure):
    import io
    import time
    from agent_rocko import model_hub

    access = HuggingFaceAccess(ProviderCredentialAuthority(tmp_path / 'vault'))
    access.save(TOKEN)
    monkeypatch.setattr(model_hub, 'model_info', lambda repo, **kwargs: {
        'repository_id': repo, 'revision': '1' * 40,
        'files': [{'filename': 'config.json', 'size_bytes': 12, 'sha256': None, 'kind': 'metadata'}],
    })
    captured = {}
    class Input(io.StringIO):
        def write(self, text):
            captured['input'] = text
            if pipe_failure:
                raise OSError('pipe failed')
            return super().write(text)
    class Process:
        def __init__(self, command, **kwargs):
            captured['command'] = command
            captured['kwargs'] = kwargs
            self.stdin = Input()
            self.stdout = io.StringIO(json.dumps({'event': 'error', 'message': TOKEN}) + '\n')
            self.reaped = False
            self.killed = False
            captured['process'] = self
        def poll(self):
            return None if not self.reaped else 1
        def kill(self):
            self.killed = True
        def wait(self, **kwargs):
            self.reaped = True
            return 1
    monkeypatch.setattr(model_hub.subprocess, 'Popen', Process)
    manager = model_hub.ModelHubDownloadManager(tmp_path / 'hub', worker_count=1, hugging_face_access=access)
    try:
        plan = manager.review('Test/Model', ['config.json'])
        manager.start(plan['plan_sha256'], confirmed=True)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            entries = manager.downloads()['downloads']
            if entries and entries[0]['status'] == 'error':
                break
            time.sleep(0.01)
        assert entries[0]['status'] == 'error'
        assert TOKEN not in json.dumps(manager.downloads())
        assert TOKEN not in str(captured['command'])
        assert TOKEN not in str(captured['kwargs'])
        assert json.loads(captured['input']) == {'token': TOKEN}
        assert captured['process'].reaped
        assert captured['process'].stdin.closed
        assert not manager._processes
        assert captured['process'].killed is pipe_failure
    finally:
        manager.shutdown()
