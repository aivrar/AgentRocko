"""Published weighted-music requests run through the real binding, without models."""
import hashlib
from copy import deepcopy

import pytest

from agent_rocko.api_contracts import load_api_examples
from agent_rocko.task_execution_authorization import _context_text, _POLICY_VERSION
from .test_omni_ace_ranked import system
from .test_omni_application_services import _context
from .test_task_execution_authorization import task as task_fixture, grant

task = task_fixture


def example(id):
    return deepcopy(next(x['payload'] for x in load_api_examples()['examples'] if x['id'] == id))


@pytest.mark.parametrize('version,expected', [(1, 'a4b3cd81ce5682e6dc6982e1b94b75bf44135e9c275d2efddb0fe21d3fad3053'), (2, '048c3ab23817bbda8fa23ee9b7d84f63e4ba25d51ae16138778e61f11350514a'), (3, 'efe3870f0562b33472ebecda83e53bf12f1a3d879c43b570f87a31bf6d411dee'), (4, '647caa0f452bd804188318293f784dfb9f69ed865aa68b72e7591f1547477785'), (5, '9c7871182ce6b672de2ebeecd5835cb3df11506a20b62023af00a5ce20ab83af'), (6, 'dfd0dafa4adca64038ed660717476817dbef37ae5018c13a45a818e52dc9e06d'), (7, 'cb60c73d8a3265e9aa0fce7e3f2d3062f418a0d98f69d9e9855adae05d99e81c'), (8, '9f545b8889ffe05d2080047b7c85e933ebcfd724c0d2c4f686d8cc2167eda042'), (9, 'c4a024746df6a0120d11bca608e2c961865057a3281d7be0b975bd137f95a230'), (10, '3cfc4918d28c9e7a2153f8571d81ba122397ccb4eaa322e2e2a2a08bc0f6b5bf')])
def test_old_execution_recipes_remain_byte_identical(version, expected):
    assert hashlib.sha256(_context_text(32, version).encode()).hexdigest() == expected


def test_new_grants_keep_weighted_guidance_after_reload_and_exact_retry(task):
    scenario, runtime, authority = task
    receipt = grant(task)
    capsule = scenario.fabric._chat_capsule('rocko')
    assert authority._records(capsule, 'requirements-user')[0].payload['policy_version'] == _POLICY_VERSION
    assert grant(task) == receipt
    from agent_rocko.task_execution_authorization import TaskExecutionAuthorization
    text = TaskExecutionAuthorization(runtime).context_suffix(capsule, 'requirements-user')
    # Source189: a new grant carries the pointer; the weighted recipes are in the guide read.
    from agent_rocko.task_execution_authorization import creative_recipe_guide
    guide = creative_recipe_guide()
    assert '{"action":"guide","guide_id":"creative-recipes"}' in text
    assert 'Procedural music:' in guide and 'omni-ace-step-generate' in guide
    assert 'vme-music-video-review-workflow' in guide


def test_published_ace_sequence_saves_exact_result_and_never_regenerates(tmp_path):
    registry, manager, _ = system(tmp_path)
    schema = registry.invoke('omni.generate', _context(), example('omni-ace-step-schema'))
    assert schema.ok, schema.error_message
    for id in ('omni-ace-step-dry-run', 'omni-ace-step-generate'):
        payload = example(id)
        payload['worker_id'] = manager.ace_id
        result = registry.invoke('omni.generate', _context(), payload)
        assert result.ok, result.error_message
        if id.endswith('dry-run'):
            assert result.result['worker_loaded'] and not result.result['executes_generation']
            assert manager.invoke_count == 0
        else:
            saved = result.result
            assert saved['artifacts'] and manager.invoke_count == 1
            assert registry.invoke('omni.generate', _context(), payload).result == saved
    observed = registry.invoke('omni.generate', _context(), example('omni-generation-operation'))
    assert observed.ok and tuple(observed.result['artifact_ids']) == tuple(a['artifact_id'] for a in saved['artifacts'])
    assert manager.invoke_count == 1
    denied = registry.invoke('omni.generate', _context('another-owner'), example('omni-generation-operation'))
    assert not denied.ok and manager.invoke_count == 1
