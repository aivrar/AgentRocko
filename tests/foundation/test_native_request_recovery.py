"""Exact native group evidence, wire compatibility and interrupted cleanup writes."""
from dataclasses import replace
import json
from pathlib import Path

from jsonschema import Draft202012Validator, ValidationError
import pytest

from agent_rocko.global_resource_broker import GlobalResourceBrokerConflict, GlobalResourceLeaseRejected
from agent_rocko.global_resource_contracts import GlobalResourceProcessBinding
from agent_rocko.process_identity import ProcessIdentityObservation
from .test_global_resource_broker import _broker, _request


@pytest.fixture
def native(tmp_path, monkeypatch):
    broker = _broker(tmp_path)
    receipt = broker.admit(_request('native'), now_ns=100).receipt
    monkeypatch.setattr('agent_rocko.global_resource_broker.os.getpgid', lambda pid: pid)
    monkeypatch.setattr('agent_rocko.global_resource_broker.os.getsid', lambda pid: pid)
    monkeypatch.setattr('agent_rocko.global_resource_broker.observe_process_identity',
        lambda pid, observed_at_ns: ProcessIdentityObservation(pid=pid, state='running',
            process_start_token='child-one', observed_at_ns=observed_at_ns, method='fixture'))
    binding = broker.bind_process(receipt, pid=123456, process_start_token='child-one',
                                  process_group_id=123456, now_ns=101)
    monkeypatch.setattr('agent_rocko.global_resource_broker.observe_process_identity',
        lambda pid, observed_at_ns: ProcessIdentityObservation(pid=pid, state='absent',
            observed_at_ns=observed_at_ns, method='fixture'))
    monkeypatch.setattr('agent_rocko.global_resource_broker._process_group_absent', lambda group: True)
    return broker, receipt, binding


@pytest.mark.parametrize('stage', ['process_ack', 'release'])
def test_native_cleanup_retries_without_losing_group_evidence(native, monkeypatch, stage):
    broker, receipt, binding = native
    original = broker.confirm_process_stopped
    with monkeypatch.context() as patch:
        if stage == 'process_ack':
            def fail(**kwargs):
                original(**kwargs)
                raise OSError('lost acknowledgement')
            patch.setattr(broker, 'confirm_process_stopped', fail)
        else:
            patch.setattr(broker, 'release', lambda **kwargs: (_ for _ in ()).throw(OSError('release unavailable')))
        with pytest.raises(OSError):
            broker.recover_stopped_local_requests(receipt, now_ns=110)
    assert broker.process_bindings()[0].process_group_id == binding.process_group_id
    assert broker.recover_stopped_local_requests(receipt, now_ns=111)
    assert broker.snapshot()['active_count'] == broker.snapshot()['active_process_count'] == 0
    events = broker.events()
    assert not broker.recover_stopped_local_requests(broker.lease_view(receipt.lease_id).receipt, now_ns=112)
    assert broker.events() == events


def test_native_group_remains_a_fence_even_after_stopped_ack(native, monkeypatch):
    broker, receipt, binding = native
    broker.confirm_process_stopped(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
        owner_instance_id=receipt.request.owner_instance_id, operation_id=receipt.request.operation_id,
        pid=binding.pid, process_start_token=binding.process_start_token, now_ns=102, reason='recorded')
    monkeypatch.setattr('agent_rocko.global_resource_broker._process_group_absent', lambda group: False)
    assert not broker.recover_stopped_local_requests(receipt, now_ns=110)
    assert broker.lease_view(receipt.lease_id).status == 'active'


@pytest.mark.parametrize('with_activity', [False, True])
def test_missing_native_group_evidence_is_never_inferred(native, monkeypatch, with_activity):
    broker, receipt, binding = native
    if with_activity:
        from .test_local_request_recovery import _observe
        _observe(monkeypatch, None, 'running', 'owner-one')
        broker.bind_activity(receipt, activity_kind='provider_request', activity_id='mediated',
                             now_ns=102, local_owner=True)
        _observe(monkeypatch, None, 'absent')
    legacy = replace(binding, process_group_id=None)
    connection = broker._connect()
    try:
        connection.execute('UPDATE global_resource_processes SET binding_json=?', (legacy.to_json(),))
        connection.commit()
    finally:
        connection.close()
    assert not broker.recover_stopped_local_requests(receipt, now_ns=110)
    empty = broker.admit(_request('unbound'), now_ns=111).receipt
    assert not broker.recover_stopped_local_requests(empty, now_ns=112)
    with pytest.raises(GlobalResourceLeaseRejected):
        broker.recover_stopped_local_requests(replace(receipt, fencing_token=999), now_ns=113)


def test_native_group_cannot_be_added_to_an_existing_process_identity(native, monkeypatch):
    broker, receipt, binding = native
    monkeypatch.setattr('agent_rocko.global_resource_broker.observe_process_identity',
        lambda pid, observed_at_ns: ProcessIdentityObservation(pid=pid, state='running',
            process_start_token='child-one', observed_at_ns=observed_at_ns, method='fixture'))
    with pytest.raises(GlobalResourceBrokerConflict, match='group evidence'):
        broker.bind_process(receipt, pid=binding.pid, process_start_token=binding.process_start_token, now_ns=110)
    monkeypatch.setattr('agent_rocko.global_resource_broker.os.getpgid', lambda pid: pid + 1)
    with pytest.raises(GlobalResourceLeaseRejected, match='session/group'):
        broker.bind_process(receipt, pid=binding.pid, process_start_token=binding.process_start_token,
                            process_group_id=binding.pid, now_ns=110)


def test_native_group_wire_preserves_legacy_and_rejects_invalid_values(native):
    _, _, binding = native
    schema = json.loads((Path(__file__).resolve().parents[2] /
                         'contracts/product/global-resource-broker.schema.json').read_text())
    validator = Draft202012Validator(schema)
    for row in (binding.as_dict(), replace(binding, process_group_id=None).as_dict()):
        validator.validate(row)
        assert GlobalResourceProcessBinding.from_dict(row).as_dict() == row
    for invalid in (None, True, 0, -1, '123456', 4294967296):
        row = {**binding.as_dict(), 'process_group_id': invalid}
        with pytest.raises((TypeError, ValueError)):
            GlobalResourceProcessBinding.from_dict(row)
        with pytest.raises(ValidationError):
            validator.validate(row)
    with pytest.raises(ValueError, match='leader'):
        replace(binding, process_group_id=binding.pid + 1)


@pytest.mark.parametrize('error,absent', [(None, False), (ProcessLookupError(), True),
                                        (PermissionError(), False), (OSError(), False)])
def test_group_probe_only_observes_and_refuses_unknown(monkeypatch, error, absent):
    from agent_rocko.global_resource_broker import _process_group_absent
    calls = []
    def probe(group, signal):
        calls.append((group, signal))
        if error is not None:
            raise error
    monkeypatch.setattr('agent_rocko.global_resource_broker.os.killpg', probe)
    # On Linux the session decides, so a group the signal can see isn't yet proof.
    monkeypatch.setattr('agent_rocko.process_identity._linux_session_absent', lambda group: absent)
    assert _process_group_absent(123456) is absent
    assert calls == [(123456, 0)]


def test_windows_interop_cannot_claim_linux_group_recovery():
    from agent_rocko.native_cli_provider import NativeCliModelAdapter
    adapter = object.__new__(NativeCliModelAdapter)
    adapter.executable = '/mnt/c/cli/Codex.EXE'
    assert adapter.process_group_recovery_supported is False
