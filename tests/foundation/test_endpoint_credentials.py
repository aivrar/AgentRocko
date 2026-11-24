"""Local key editing uses encrypted storage, exact versions and metadata only."""
import json

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError
from agent_rocko.endpoint_configuration_service import handle_endpoint_configuration
from agent_rocko.provider_credentials import ProviderCredentialAuthority, ProviderCredentialConflict
from .test_endpoint_configuration_service import manager, context


SECRET = 'synthetic-key-for-offline-test'


def ui():
    return ApplicationServiceContext('key-test', ApplicationPrincipal(
        'first-party-ui:owner-' + 'a' * 32, 'http', ('models:manage',), True, False))


def save_payload(**updates):
    return {'action':'endpoints.credential_save', 'provider':'example', 'nickname':'personal',
            'base_url':'https://example.test/v1', 'secret':SECRET, 'expected_version':None, **updates}


def test_save_reopen_rotate_delete_never_return_secret_or_start_inference(tmp_path):
    m = manager(tmp_path)
    m.load_pool()
    result = handle_endpoint_configuration(m, ui(), save_payload())
    assert SECRET not in json.dumps(result)
    metadata = result['credential']
    assert isinstance(metadata['version'], str) and len(metadata['version']) == 32
    assert m.status()['restart_required']
    assert SECRET.encode() not in m.credentials.vault_path.read_bytes()
    reopened = ProviderCredentialAuthority(m.credentials.root)
    assert reopened.get_for_endpoint('example:personal', provider='example', base_url='https://example.test/v1') == SECRET
    replacement = handle_endpoint_configuration(m, ui(), save_payload(
        secret=SECRET+'-replacement', expected_version=metadata['version']))
    assert replacement['credential']['version'] != metadata['version']
    with pytest.raises(ApplicationServiceError) as stale:
        handle_endpoint_configuration(m, ui(), save_payload(expected_version=metadata['version']))
    assert stale.value.status == 409
    assert reopened.get('example:personal') == SECRET+'-replacement'
    removed = handle_endpoint_configuration(m, ui(), {'action':'endpoints.credential_remove',
        'credential_ref':'example:personal', 'expected_version':replacement['credential']['version']})
    assert removed['removed'] and not removed['secret_included']
    assert reopened.list() == ()


@pytest.mark.parametrize('principal', [
    ApplicationPrincipal.internal('capsule/worker', ('models:manage',)),
    ApplicationPrincipal('external', 'http', ('models:manage',), True, False),
    ApplicationPrincipal('first-party-ui:remote', 'http', ('models:manage',), True, True),
])
def test_only_local_authenticated_ui_can_write_keys(tmp_path, principal):
    m = manager(tmp_path)
    with pytest.raises(ApplicationServiceError) as rejected:
        handle_endpoint_configuration(m, ApplicationServiceContext('denied', principal), save_payload())
    assert rejected.value.status == 403
    assert 'local Connections' in str(rejected.value)
    assert m.credentials.list() == ()


def test_cancelled_save_or_storage_failure_does_not_leak_secret(tmp_path, monkeypatch):
    m = manager(tmp_path)
    ctx = context()
    ctx.principal = ui().principal
    reads = []
    def cancelled():
        reads.append(True)
        return len(reads) > 1
    ctx.cancelled = cancelled
    with pytest.raises(ApplicationServiceError) as cancelled_error:
        handle_endpoint_configuration(m, ctx, save_payload())
    assert cancelled_error.value.status == 409
    assert not m.credentials.list()
    def failure(*args, **kwargs):
        raise RuntimeError(SECRET)
    monkeypatch.setattr(m.credentials, 'save', failure)
    with pytest.raises(ApplicationServiceError) as storage_error:
        handle_endpoint_configuration(m, ui(), save_payload())
    assert storage_error.value.status == 503 and SECRET not in str(storage_error.value)


def test_legacy_timestamp_versions_are_text_and_recreation_cannot_reuse_version(tmp_path, monkeypatch):
    vault = ProviderCredentialAuthority(tmp_path)
    monkeypatch.setattr('agent_rocko.provider_credentials.time.time_ns', lambda: 1788950000000000123)
    first = vault.save('example', 'legacy', SECRET, base_url='https://example.test/v1')
    with vault._locked():
        state = vault._load()
        state['entries']['example:legacy'].pop('version')
        vault._save(state)
    legacy, = vault.list()
    assert legacy['version'] == '1788950000000000123'
    rotated = vault.save('example', 'legacy', SECRET, base_url='https://example.test/v1', expected_version=legacy['version'])
    vault.delete('example:legacy', expected_version=rotated['version'])
    recreated = vault.save('example', 'legacy', SECRET, base_url='https://example.test/v1', expected_version=None)
    assert recreated['version'] not in {first['version'], rotated['version'], legacy['version']}
    with pytest.raises(ProviderCredentialConflict):
        vault.delete('example:legacy', expected_version=rotated['version'])
