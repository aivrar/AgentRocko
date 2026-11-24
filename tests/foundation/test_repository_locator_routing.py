"""The locator specialty reuses the existing read catalog and fixed authority."""
from agent_rocko.harness_routing import default_harness_routing_policy
from .test_staged_self_build import scenario


def test_locator_uses_only_the_existing_repository_read_tools(tmp_path):
    env = scenario(tmp_path)
    policy = default_harness_routing_policy()
    capsule = env.fabric._retained_capsule('candidate-author')
    manifests = []
    for phase in ('operation.repository-tool.worker', 'operation.repository-locate.worker'):
        binding = policy.bind(phase, env.author.route, core_system_prompt='Fixture')
        _, manifest = env.fabric._recursive_tool_manifest(capsule, binding)
        manifests.append(manifest['tools'])
        assert all(not row['approval_required'] for row in manifest['tools'])
    assert manifests[0] == manifests[1]
    assert 'repository.search' in {row['tool_id'] for row in manifests[1]}
    assert not env.author.requests and not env.validator.requests and not env.reviewer.requests
    selected = policy.phase_map['operation.repository-locate.worker']
    baseline = policy.phase_map['operation.repository-tool.worker']
    assert selected.role_id == baseline.role_id
    assert set(selected.skill_ids) - set(baseline.skill_ids) == {'repository.locate'}
    assert 'repository.locate' not in policy.phase_map['chat'].skill_ids
    assert 'at most two related terms' in policy.skill_map['repository.locate'].instructions
    assert 'not proof the feature is absent' in policy.skill_map['repository.locate'].instructions
