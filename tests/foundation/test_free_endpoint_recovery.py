"""Terminal account/model refusals must permit an authorized, independent standby."""
import json

import pytest

from agent_rocko.model_provider import ModelProviderError
from .test_workflow_failure_recovery import _scenario, _policy


@pytest.mark.parametrize('status', [400, 402, 410, 413])
def test_terminal_provider_refusal_falls_back_without_same_route_retry(tmp_path, status):
    scenario = _scenario(tmp_path, backup=True)

    def reply(document):
        if document['assignment']['workload_id'] == 'wa':
            raise ModelProviderError('upstream_status', 'Terminal provider refusal', status_code=status)
        return json.dumps({'worker': 'wb', 'ok': True})

    scenario.worker.reply = reply
    scenario.backup.context_tokens = 16384
    scenario.create(max_repair_rounds=2, failure_recovery=_policy(
        retry_once=True, fallback_capsules={'wa': ['backup']}))
    result = scenario.run()
    assert result['status'] == 'accepted', result['reason']
    assert scenario.counts()['wa'] == scenario.counts()['wb'] == scenario.counts()['rb'] == 1
    assert len(scenario.backup.payloads) == 1
    decision = result['rounds'][1]['recovery']['decisions'][0]
    assert decision['action'] == 'fallback' and decision['to_capsule_id'] == 'backup'
    assert result['resource_status'] == 'clear'
