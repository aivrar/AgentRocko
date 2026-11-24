"""Reasoning-aware budget help preserves old schemas and grants no authority."""
import hashlib
import json

import pytest

from agent_rocko.mediated_application_services import _typed_request


# 11-18 tfix1: pin refreshed after an older ungated edit of the shared workflow-tool texts (auditor decision).
LEGACY_HASHES = [(1, 'create_operation', 'c874739a80dd2df4a0373cb7f5d7846c5c574c95f6f4c81bc7b42b092e7c3564'), (1, 'create_workflow', '8c17e9678a284ae3bbb41155dd06ea7d179ae25e349ff4448a85abaf4aa4160b'), (40, 'create_operation', '4fb556dbddf3359091c48c6099e9de921d7019f2b45951db6f07d0ce21b1fc33'), (40, 'create_workflow', 'fcbb4c587e9221c333a48297a92f558337e62a9fc9732f678ad4fc106b9175a6'), (47, 'create_operation', '4fb556dbddf3359091c48c6099e9de921d7019f2b45951db6f07d0ce21b1fc33'), (47, 'create_workflow', 'fcbb4c587e9221c333a48297a92f558337e62a9fc9732f678ad4fc106b9175a6')]


def budget_field(request):
    return request['schema']['properties']['workloads']['items']['properties']['max_output_tokens']


@pytest.mark.parametrize('version,tool,expected', LEGACY_HASHES)
def test_historical_saved_requests_remain_exact(version, tool, expected):
    request = _typed_request('application.orchestrators.' + tool, 'capsule/rocko', discovery_version=version)
    raw = json.dumps(request, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()
    assert hashlib.sha256(raw).hexdigest() == expected
    assert 'typically 800' in budget_field(request)['description']


@pytest.mark.parametrize('tool', ['create_operation', 'create_workflow'])
@pytest.mark.parametrize('principal', [None, 'user', 'capsule/rocko'])
def test_latest_workload_help_changes_only_budget_explanation(tool, principal):
    old = _typed_request('application.orchestrators.' + tool, principal, discovery_version=47)
    new = _typed_request('application.orchestrators.' + tool, principal, discovery_version=48)
    field = budget_field(new)
    assert '800' not in field['description']
    assert 'reasoning and the final answer' in field['description']
    assert 'actual loaded context' in field['description']
    assert 'output_budget_exhausted' in field['description']
    assert 'identical retry adds no capacity' in field['description']
    assert 'default' not in field  # No hidden numeric choice or automatic increase.
    field['description'] = budget_field(old)['description']
    # Includes validation bounds, required fields, permission/effect and defaults.
    assert new == old
