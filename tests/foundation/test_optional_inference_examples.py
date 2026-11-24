"""New runtime recipes remain discoverable and match the real load contract."""
import pytest

from agent_rocko.api_contracts import load_api_examples
from agent_rocko.inference_model_contracts import InferenceModelLaunchConfiguration


@pytest.mark.parametrize('name', ['exllamav3','ninfer','hyperqwen','compressed-fork','stock-speculation','expert-cache'])
def test_optional_load_examples_use_typed_review_only_requests(name):
    row=next(x for x in load_api_examples()['examples'] if x['id']=='inference-'+name+'-load-plan')
    assert row['payload']['action']=='load_plan'
    configuration=InferenceModelLaunchConfiguration.from_dict(row['payload']['configuration'])
    assert configuration.required_component_id.startswith('inference.')
    assert configuration.resource_request.vram_bytes_by_device
    assert 'starts nothing' in row['notes']
