"""Service workers can use disclosed workspace reads without extra authority."""
from dataclasses import replace
import json
import re

import pytest

from agent_rocko.application_services import ApplicationServiceError, build_application_service_registry
from agent_rocko.api_contracts import build_api_contract_application_service_binding
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry, tool_discovery_version_for_binding
from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.workspace_experiment_application_services import build_workspace_experiment_application_service_bindings
from .test_mediated_application_services import _chat_binding, _specialist_service
from .test_mediated_discovery_versions import _context
from .test_workspace_commands import fixture, run


@pytest.mark.parametrize('version,expected', [
    (1, 'a49a589e177890b76c58a2a2d90ab6179c81874edf706d7b021b01857bd90705'),
    (32, '46aba8e4acede32b21fdccae3a74bc0c64ff7f08f0f96434aa77a51da50ffea0'),
    (33, '270793889a0f1cf2338852758791ba1d6ca37d2b9d4271890dc490ce4516939d'),
    (34, '3b975613a4f3248ab6fbf517412ce566e1e3a5914cd5788c34944879db3d6448'),
])
def test_preexisting_workspace_catalogs_remain_exact(version, expected):
    # Captured before C142, including discovery34 used by the actual saved run.
    catalog = application_service_tool_catalog(_specialist_service('workspaces.read', []),
        principal_id='capsule/reviewer', discovery_version=version)
    assert default_mediated_tool_registry(application_tool_catalog=catalog,
        discovery_version=version).catalog_sha256 == expected


@pytest.mark.parametrize('contracts_visible', [False, True])
def test_disclosed_examples_cross_real_read_service_without_extra_tools(tmp_path, monkeypatch, contracts_visible):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    # Seed one saved result with the existing fixture runner, then only read it.
    saved = run(services, context).result
    services = build_application_service_registry((build_api_contract_application_service_binding(),
        *build_workspace_experiment_application_service_bindings(
            fabric.workspace_experiments, fabric=fabric, native_runner=native)))
    allowed = ('contracts.read', 'workspaces.read') if contracts_visible else ('workspaces.read',)
    catalog = application_service_tool_catalog(services, principal_id='user',
        allowed_capability_ids=allowed, discovery_version=35)
    registry = default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=35)
    binding = default_harness_routing_policy().bind('operation.application-service.worker',
        _chat_binding().route, core_system_prompt='Read the existing evidence only.')
    binding = replace(binding, policy_version='2.47.0')
    old_binding = replace(binding, policy_version='2.46.0')
    assert tool_discovery_version_for_binding(binding) == 35
    assert tool_discovery_version_for_binding(old_binding) == 34
    # This role cannot use typed repository tools, and no capability was added.
    for hidden in ('application.workspaces.file', 'application.workspaces.write_file'):
        with pytest.raises(MediatedToolPermissionDenied):
            registry.schema(hidden, binding)
    if not contracts_visible:
        with pytest.raises(MediatedToolPermissionDenied):
            registry.schema('application.contracts.read', binding)
    description = registry.schema('application.workspaces.read', binding)['description']
    assert ('application.contracts.read' in description) is contracts_visible
    examples = re.findall(r'`(\{"action"[^`]+\})`', description)
    assert len(examples) == 4
    entry = registry.resolve('application.workspaces.read', '1.0.0')
    replies = []
    for example in examples:
        text = example.replace('<copy_id>', 'project-copy').replace('<path>', 'pyproject.toml').replace('<run_id>', 'run')
        arguments = entry.definition.validate_arguments({'payload_json': text})
        reply = entry.handler(_context(tmp_path, binding), arguments)
        assert reply['ok'], reply
        replies.append(reply['result'])
    assert replies[0]['content'] == replies[1]['content']
    assert not replies[2]['changes']
    assert replies[3]['record_sha256'] == saved['record_sha256']
    assert replies[3]['command']['runtime'] == 'python'
    with pytest.raises(ApplicationServiceError, match='unsupported'):
        entry.handler(_context(tmp_path, binding), {'payload_json': json.dumps({
            'action': 'experiment_file_write', 'experiment_id': 'project-copy',
            'path': 'pyproject.toml', 'content': 'unauthorized'})})
    assert len(native.calls) == 1
