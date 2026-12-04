"""Cold _stages(): stages of one operation read their shared operation stream once per call, not once per stage."""
from collections import Counter

import pytest

from agent_rocko.harness_event_store import HarnessEventStoreIntegrityError
from agent_rocko.recorded_model_identity import recorded_output_model_identity
from .test_orchestration_workflow import _Scenario


def _accepted(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    # Each capsule's session has its own operation stream: stages share a stream when they share a capsule.
    for spec in scenario.workloads:
        spec['capsule_id'] = {'wb': 'workflow-wa', 'rb': 'workflow-ra'}.get(spec['workload_id'], spec['capsule_id'])
    scenario.create(max_workers=1)  # One capsule runs one stage at a time.
    result = scenario.run()
    assert result['status'] == 'accepted', result['reason']
    outputs = scenario.fabric.operation(result['current_operation_id'])['outputs']
    model_stages = {key: value for key, value in outputs.items() if 'model_result_sha256' in value}
    assert sorted(model_stages) == ['ra', 'rb', 'wa', 'wb']
    assert len({value['operation_id'] for value in model_stages.values()}) == 1
    return scenario, outputs, model_stages


def _counting(scenario, monkeypatch, fail_first=False):
    store = scenario.fabric.event_store
    read, counts = store.read_stream, Counter()

    def counted(stream_id, **kwargs):
        counts[stream_id] += 1
        if fail_first and counts[stream_id] == 1:
            raise HarnessEventStoreIntegrityError('one bad read')
        return read(stream_id, **kwargs)

    monkeypatch.setattr(store, 'read_stream', counted)
    return counts


def test_one_stream_read_per_stages_call_with_identical_identities(tmp_path, monkeypatch):
    scenario, outputs, model_stages = _accepted(tmp_path)
    plain = {key: recorded_output_model_identity(scenario.fabric, receipt, observed_outputs=outputs)
             for key, receipt in model_stages.items()}
    assert all(value['status'] == 'recorded' for value in plain.values())
    counts = _counting(scenario, monkeypatch)
    cache = {}
    cached = {key: recorded_output_model_identity(scenario.fabric, receipt, observed_outputs=outputs,
                                                  stream_cache=cache)
              for key, receipt in model_stages.items()}
    assert cached == plain
    assert all(isinstance(events, tuple) for events in cache.values())
    assert len(counts) == 2 and set(counts.values()) == {1}  # One verified read per stream for its two stages.

    # Through the workflow's own status projection: a fresh cache per call, never kept between calls.
    controller = scenario.controller
    counts.clear()
    controller._stage_memo.clear()
    first = controller._stages(outputs)
    assert sum('provider_id' in row for row in first) == len(model_stages)
    assert len(counts) == 2 and set(counts.values()) == {1}
    controller._stage_memo.clear()
    assert controller._stages(outputs) == first and set(counts.values()) == {2}  # Read again on the next call.


def test_a_failed_read_is_not_kept_and_is_read_again(tmp_path, monkeypatch):
    scenario, outputs, model_stages = _accepted(tmp_path)
    counts = _counting(scenario, monkeypatch, fail_first=True)
    cache = {}
    first_key = 'wa'
    rest = ['wb']  # The same capsule, so the same operation stream.
    with pytest.raises(HarnessEventStoreIntegrityError):
        recorded_output_model_identity(scenario.fabric, model_stages[first_key], observed_outputs=outputs,
                                       stream_cache=cache)
    assert cache == {}  # A failed read is not kept.
    after = [recorded_output_model_identity(scenario.fabric, model_stages[key], observed_outputs=outputs,
                                            stream_cache=cache) for key in (first_key, *rest)]
    assert all(value['status'] == 'recorded' for value in after)
    assert list(counts.values()) == [2]  # The failed read, then one good read shared by wa and wb.
