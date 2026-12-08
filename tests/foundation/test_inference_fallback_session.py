"""A broker-only fallback cannot acknowledge a surviving/unknown launch session."""
from types import SimpleNamespace

import pytest

from agent_rocko import inference_model_fleet as fleet


@pytest.mark.parametrize('group', [None, 9999])
def test_fallback_binding_requires_launch_session_proof(monkeypatch, group):
    effects = []
    receipt = SimpleNamespace(lease_id='lease', fencing_token=1,
        request=SimpleNamespace(operation_id='operation', owner_instance_id='owner'))
    binding = SimpleNamespace(lease_id='lease', pid=9999, process_start_token='linux-proc-startticks-1',
                              process_group_id=group)
    broker = SimpleNamespace(active_leases=lambda: [SimpleNamespace(receipt=receipt)],
        process_bindings=lambda **kwargs: [binding],
        confirm_process_stopped=lambda **kwargs: effects.append('confirmed'),
        lease_view=lambda *args: SimpleNamespace(status='active'),
        model_load_phase=lambda receipt: None,  # No cold-load phase is recorded for this lease.
        release=lambda **kwargs: effects.append('released'))
    manager = SimpleNamespace(worker_lifecycle=SimpleNamespace(get=lambda *args: None),
        containment=SimpleNamespace(active=lambda **kwargs: []), resource_broker=broker,
        resource_owner_instance_id='owner', require_linux=True)
    config = SimpleNamespace(component_id='inference.fixture', operation_id='operation')
    monkeypatch.setattr(fleet, 'observe_process_identity', lambda *args, **kwargs:
                        SimpleNamespace(state='absent', exact_identity=None))
    absent = False
    monkeypatch.setattr(fleet, 'process_group_execution_absent', lambda pid: absent, raising=False)
    with pytest.raises(fleet.InferenceModelFleetError, match='session'):
        fleet.InferenceModelFleetManager._fallback_stop_owned(manager, config)
    assert effects == []
    if group is not None:
        absent = True
        fleet.InferenceModelFleetManager._fallback_stop_owned(manager, config)
        assert effects == ['confirmed', 'released']
