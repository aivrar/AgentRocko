import pytest

from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_backend_tools import MediatedBackendToolCatalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry, tool_discovery_version_for_binding
from agent_rocko.model_provider import ModelRoute
from agent_rocko.task_execution_authorization import _context_text
from .test_mediated_backend_tools import _binding


@pytest.mark.parametrize('provider,endpoint', [
    ('xai.grok-cli','https://x.ai/cli'), ('openai.codex-cli','https://openai.com/cli'),
    ('hosted-fixture','https://api.example.test/v1')])
def test_research_guidance_matches_role_visibility_across_connections(provider, endpoint):
    policy = default_harness_routing_policy()
    route = ModelRoute(provider, endpoint, 'test-model', 'remote_allowed')
    registry = default_mediated_tool_registry(backend_tool_catalog=MediatedBackendToolCatalog(
        (_binding('web','search'), _binding('web','read_page'))), discovery_version=
        tool_discovery_version_for_binding(policy.bind('chat',route,core_system_prompt='Role test.')))
    def tools(phase):
        return {row['tool_id'] for row in registry.manifest(policy.bind(phase,route,core_system_prompt='Role test.'))['tools']}
    assert not {'web.search','web.read_page'} & tools('chat')
    assert {'web.search','web.read_page'} <= tools('operation.public-research.worker')
    guidance = _context_text(32,52,public_research=True)
    assert 'primary chat does not expose' in guidance
    assert 'delegate public reads to operation.public-research.worker' in guidance
    assert 'Verify its workload preview' in guidance
    assert 'primary chat does not expose' not in _context_text(32,51,public_research=True)
    assert 'Public research is explicitly allowed' not in _context_text(32,52,public_research=False)
