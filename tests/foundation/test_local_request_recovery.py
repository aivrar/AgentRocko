"""Interrupted local requests release capacity only with exact stop evidence."""
from dataclasses import replace
import json
from pathlib import Path

from jsonschema import Draft202012Validator, ValidationError
import pytest

from agent_rocko.global_resource_broker import GlobalResourceBrokerConflict, GlobalResourceLeaseRejected
from agent_rocko.global_resource_contracts import GlobalResourceActivityBinding
from agent_rocko.process_identity import ProcessIdentityObservation
from .test_global_resource_broker import _broker, _request


@pytest.fixture
def request_owner(tmp_path):
    broker = _broker(tmp_path)
    receipt = broker.admit(_request('local'), now_ns=100).receipt
    binding = broker.bind_activity(receipt, activity_kind='provider_request',
        activity_id='local-request', now_ns=101, local_owner=True)
    return broker, receipt, binding


def _observe(monkeypatch, binding, state, token=None):
    monkeypatch.setattr('agent_rocko.global_resource_broker.os.getpgid', lambda pid: pid)
    monkeypatch.setattr('agent_rocko.global_resource_broker.os.getsid', lambda pid: pid)
    monkeypatch.setattr('agent_rocko.global_resource_broker._process_group_absent', lambda group: True)
    monkeypatch.setattr('agent_rocko.global_resource_broker.observe_process_identity',
        lambda pid, observed_at_ns: ProcessIdentityObservation(
            pid=pid, state=state, observed_at_ns=observed_at_ns, method='test',
            process_start_token=token if state == 'running' else None))


@pytest.mark.parametrize('state,changed,expected', [
    ('running', False, False), ('running', True, True), ('absent', False, True),
    ('inaccessible', False, False), ('unsupported', False, False),
])
def test_recovery_requires_exact_owner_exit(request_owner, monkeypatch, state, changed, expected):
    broker, receipt, binding = request_owner
    _observe(monkeypatch, binding, state, 'different-incarnation' if changed else binding.local_owner_start_token)
    assert broker.recover_stopped_local_requests(receipt, now_ns=110) is expected
    snapshot = broker.snapshot()
    assert snapshot['active_count'] == snapshot['active_activity_count'] == (0 if expected else 1)
    saved, = broker.activity_bindings()
    assert saved.local_owner_pid == binding.local_owner_pid
    assert saved.local_owner_start_token == binding.local_owner_start_token
    assert GlobalResourceActivityBinding.from_json(saved.to_json()) == saved
    if expected:
        current = broker.lease_view(receipt.lease_id).receipt
        assert not broker.recover_stopped_local_requests(current, now_ns=111)


@pytest.mark.parametrize('kind', ['provider_request', 'remote_job'])
def test_legacy_or_remote_activity_is_never_inferred_stopped(tmp_path, monkeypatch, kind):
    broker = _broker(tmp_path)
    receipt = broker.admit(_request('legacy'), now_ns=100).receipt
    binding = broker.bind_activity(receipt, activity_kind=kind, activity_id='legacy', now_ns=101)
    original = binding.to_json()
    _observe(monkeypatch, binding, 'absent')
    assert not broker.recover_stopped_local_requests(receipt, now_ns=110)
    assert broker.activity_bindings()[0].to_json() == original
    assert 'local_owner_pid' not in json.loads(original)
    assert broker.snapshot()['active_count'] == 1


def test_recovery_continues_if_process_died_between_stop_receipt_and_release(request_owner, monkeypatch):
    broker, receipt, binding = request_owner
    _observe(monkeypatch, binding, 'absent')
    original = broker.release
    with monkeypatch.context() as patch:
        patch.setattr(broker, 'release', lambda **kwargs: (_ for _ in ()).throw(OSError('interrupt')))
        with pytest.raises(OSError, match='interrupt'):
            broker.recover_stopped_local_requests(receipt, now_ns=110)
    assert broker.activity_bindings()[0].status == 'stopped'
    assert broker.lease_view(receipt.lease_id).status == 'active'
    assert broker.release == original
    assert broker.recover_stopped_local_requests(receipt, now_ns=111)
    assert broker.snapshot()['active_count'] == 0


def test_active_remote_sibling_prevents_any_recovery(request_owner, monkeypatch):
    broker, receipt, binding = request_owner
    broker.bind_activity(receipt, activity_kind='remote_job', activity_id='remote', now_ns=102)
    _observe(monkeypatch, binding, 'absent')
    assert not broker.recover_stopped_local_requests(receipt, now_ns=110)
    assert broker.snapshot()['active_activity_count'] == 2


def test_existing_activity_cannot_be_adopted_by_new_process(request_owner, monkeypatch):
    broker, receipt, binding = request_owner
    _observe(monkeypatch, binding, 'running', 'another-owner')
    with pytest.raises(GlobalResourceBrokerConflict, match='different local owner'):
        broker.bind_activity(receipt, activity_kind='provider_request',
            activity_id=binding.activity_id, now_ns=110, local_owner=True)
    assert broker.activity_bindings()[0] == binding


def test_recovery_rejects_forged_receipt(request_owner):
    broker, receipt, _ = request_owner
    with pytest.raises(GlobalResourceLeaseRejected, match='exact receipt'):
        broker.recover_stopped_local_requests(replace(receipt, fencing_token=receipt.fencing_token + 1), now_ns=110)


@pytest.mark.parametrize('state,changed,expected', [
    ('running', False, False), ('running', True, True), ('absent', False, True),
    ('inaccessible', False, False), ('unsupported', False, False),
])
def test_crashed_owner_and_child_require_independent_exit_proof(request_owner, monkeypatch, state, changed, expected):
    broker, receipt, owner = request_owner
    child_pid = owner.local_owner_pid + 100
    _observe(monkeypatch, owner, 'running', 'child-incarnation')
    child = broker.bind_process(receipt, pid=child_pid, process_start_token='child-incarnation',
                                process_group_id=child_pid, now_ns=102)
    def observe(pid, observed_at_ns):
        observed_state = 'absent' if pid == owner.local_owner_pid else state
        token = 'replacement-child' if changed else child.process_start_token
        return ProcessIdentityObservation(pid=pid, state=observed_state, observed_at_ns=observed_at_ns,
            method='test', process_start_token=token if observed_state == 'running' else None)
    monkeypatch.setattr('agent_rocko.global_resource_broker.observe_process_identity', observe)
    assert broker.recover_stopped_local_requests(receipt, now_ns=110) is expected
    snapshot = broker.snapshot()
    assert snapshot['active_count'] == snapshot['active_activity_count'] == snapshot['active_process_count'] == (0 if expected else 1)
    if not expected:
        assert broker.process_bindings()[0] == child
        assert broker.activity_bindings()[0] == owner


def test_live_request_owner_prevents_stale_child_cleanup(request_owner, monkeypatch):
    broker, receipt, owner = request_owner
    child_pid = owner.local_owner_pid + 100
    _observe(monkeypatch, owner, 'running', 'child-incarnation')
    child = broker.bind_process(receipt, pid=child_pid, process_start_token='child-incarnation',
                                process_group_id=child_pid, now_ns=102)
    calls = []
    def observe(pid, observed_at_ns):
        calls.append(pid)
        return ProcessIdentityObservation(pid=pid, state='running', observed_at_ns=observed_at_ns,
            method='test', process_start_token=owner.local_owner_start_token)
    monkeypatch.setattr('agent_rocko.global_resource_broker.observe_process_identity', observe)
    assert not broker.recover_stopped_local_requests(receipt, now_ns=110)
    assert calls == [owner.local_owner_pid]
    assert broker.process_bindings()[0] == child


def test_recovery_resumes_after_child_stop_before_activity_stop(request_owner, monkeypatch):
    broker, receipt, owner = request_owner
    _observe(monkeypatch, owner, 'running', 'child-incarnation')
    broker.bind_process(receipt, pid=owner.local_owner_pid+100, process_start_token='child-incarnation',
                        process_group_id=owner.local_owner_pid+100, now_ns=102)
    _observe(monkeypatch, owner, 'absent')
    with monkeypatch.context() as patch:
        patch.setattr(broker, 'confirm_activity_stopped', lambda **kwargs: (_ for _ in ()).throw(OSError('interrupt')))
        with pytest.raises(OSError, match='interrupt'):
            broker.recover_stopped_local_requests(receipt, now_ns=110)
    assert broker.snapshot()['active_process_count'] == 0
    assert broker.snapshot()['active_activity_count'] == 1
    assert broker.recover_stopped_local_requests(receipt, now_ns=111)
    assert broker.snapshot()['active_count'] == broker.snapshot()['active_activity_count'] == 0


def test_recovery_retains_uncertain_provider_charge(tmp_path, monkeypatch):
    from .test_global_provider_quota import _broker as quota_broker, _request as quota_request
    broker = quota_broker(tmp_path)
    receipt = broker.admit(quota_request('uncertain', tokens=80, cost=500), now_ns=100).receipt
    binding = broker.bind_activity(receipt, activity_kind='provider_request',
        activity_id='charged-local-request', now_ns=101, local_owner=True)
    before = broker.provider_quota_usage(now_ns=102)
    _observe(monkeypatch, binding, 'absent')
    assert broker.recover_stopped_local_requests(receipt, now_ns=110)
    assert broker.snapshot()['active_count'] == 0
    assert broker.provider_quota_usage(now_ns=111) == before
    assert not broker.admit(quota_request('too-much', tokens=30, cost=100), now_ns=112).admitted


def test_local_owner_wire_contract_preserves_legacy_and_rejects_incomplete_identity(request_owner):
    _, _, binding = request_owner
    schema = json.loads((Path(__file__).resolve().parents[2] /
                         'contracts/product/global-resource-broker.schema.json').read_text())
    validator = Draft202012Validator(schema)
    row = binding.as_dict()
    validator.validate(row)
    validator.validate({k:v for k,v in row.items() if not k.startswith('local_owner_')})
    for updates in ({'local_owner_pid':None}, {'local_owner_start_token':None},
                    {'local_owner_pid':True}, {'local_owner_pid':0}, {'activity_kind':'remote_job'}):
        invalid = {**row, **updates}
        with pytest.raises((TypeError, ValueError)):
            GlobalResourceActivityBinding.from_dict(invalid)
        with pytest.raises(ValidationError):
            validator.validate(invalid)
    for field in ('local_owner_pid', 'local_owner_start_token'):
        incomplete = {k:v for k,v in row.items() if k != field}
        with pytest.raises(ValueError):
            GlobalResourceActivityBinding.from_dict(incomplete)
        with pytest.raises(ValidationError):
            validator.validate(incomplete)
