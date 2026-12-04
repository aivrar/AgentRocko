"""FS4: the native installer worker keeps the payload home settings, and only those three AR_* keys are added."""
from types import SimpleNamespace

import pytest

import agent_rocko.host_resource_pressure as host_resource_pressure
import agent_rocko.native_runtime_update as native_runtime_update
from agent_rocko.native_runtime_update import NativeRuntimeUpdate

PAYLOAD_KEYS = ('AR_PAYLOAD_FOLDER', 'AR_PAYLOAD_ADDRESS', 'AR_PAYLOAD_HOME')
OWN_KEYS = {'AR_STATE_ROOT', 'AR_LOG_ROOT', 'AR_ENABLE_GLOBAL_RESOURCE_BROKER', 'AR_GLOBAL_RESOURCE_DATABASE'}


class Cancellation:
    def is_set(self):
        return False

    def wait(self, seconds):
        return False


class StopAfterCapture(Exception):
    pass


def _worker_environment(tmp_path, monkeypatch, environ):
    """Run the installer dispatch up to the process runner and return the environment it was handed."""
    captured = {}

    class Runner:
        def __init__(self, *args, **kwargs):
            pass

        def run_admitted(self, receipt, arguments, **kwargs):
            captured.update(kwargs['environment_overrides'])
            raise StopAfterCapture

    monkeypatch.setattr(native_runtime_update, 'ResourceGovernedNativeProcessRunner', Runner)
    monkeypatch.setattr(host_resource_pressure, 'windows_host_observer_environment', lambda: {})
    for key in list(native_runtime_update.os.environ):
        if key.startswith('AR_') or key == 'AGENT_ROCKO_SOURCE_UPDATE_ROOT':
            monkeypatch.delenv(key)
    for key, value in environ.items():
        monkeypatch.setenv(key, value)
    receipt = SimpleNamespace(as_dict=lambda: {}, lease_id='lease', fencing_token=1,
                              request=SimpleNamespace(owner_instance_id='owner', operation_id='job'))
    broker = SimpleNamespace(
        budget=SimpleNamespace(total=SimpleNamespace(cpu_millicores=4000)),
        admit=lambda lease, **kwargs: SimpleNamespace(admitted=True, receipt=receipt, reason=None),
        database_path=tmp_path / 'broker.db')
    composition = SimpleNamespace(resource_configuration=SimpleNamespace(owner_instance_id='owner'),
                                  resource_broker=broker, log_root=tmp_path / 'logs', state_root=tmp_path / 'state',
                                  containment=None)
    request = {'component_id': 'example', 'reviewed_bundle': {'schema_version': 1}, 'timeout_seconds': 30}
    with pytest.raises(StopAfterCapture):
        NativeRuntimeUpdate(composition)('job', request, Cancellation(), tmp_path)
    return captured


@pytest.mark.parametrize('folder', [r"e:\Helper's Payload\files", '/srv/ar payload/files'])
def test_payload_settings_reach_the_worker_verbatim_and_other_ar_keys_stay_stripped(tmp_path, monkeypatch, folder):
    payload = dict(zip(PAYLOAD_KEYS, (folder, 'https://payload.example.test/ar/files', '1')))
    captured = _worker_environment(tmp_path, monkeypatch, {
        **payload, 'AR_PROVIDER_API_KEY': 'secret', 'AR_ACCOUNT_SETTINGS': 'private'})
    assert {key: captured[key] for key in PAYLOAD_KEYS} == payload
    assert {key for key in captured if key.startswith('AR_')} == set(PAYLOAD_KEYS) | OWN_KEYS


def test_blank_payload_settings_reach_the_worker_verbatim(tmp_path, monkeypatch):
    payload = dict(zip(PAYLOAD_KEYS, ('', '   ', '')))
    captured = _worker_environment(tmp_path, monkeypatch, payload)
    assert {key: captured[key] for key in PAYLOAD_KEYS} == payload


def test_absent_payload_settings_are_not_invented(tmp_path, monkeypatch):
    captured = _worker_environment(tmp_path, monkeypatch, {'AR_PROVIDER_API_KEY': 'secret'})
    assert {key for key in captured if key.startswith('AR_')} == OWN_KEYS
