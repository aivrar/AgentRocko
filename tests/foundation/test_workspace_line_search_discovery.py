"""Limited readers can find real source lines using only their disclosed tool."""
import hashlib
import json
import re
from dataclasses import replace

import pytest

from agent_rocko.application_services import build_application_service_registry
from agent_rocko.api_contracts import build_api_contract_application_service_binding
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.workspace_experiment_application_services import build_workspace_experiment_application_service_bindings
from .test_mediated_application_services import _chat_binding, _specialist_service
from .test_mediated_discovery_versions import _context
from .test_workspace_commands import fixture


def test_saved_workspace_catalogs_keep_exact_definitions():
    values = []
    for principal in ('user', 'capsule/reviewer'):
        for version in range(1, 69):
            catalog = application_service_tool_catalog(_specialist_service('workspaces.read', []),
                principal_id=principal, discovery_version=version)
            registry = MediatedToolRegistry()
            catalog.register_into(registry)
            registry.seal()
            count = catalog.summary()['tool_count']
            assert count >= 1
            values.append(dict(principal=principal, discovery=version,
                catalog_sha256=registry.catalog_sha256, tool_count=count))
    raw = json.dumps(values, sort_keys=True, separators=(',', ':')).encode()
    assert hashlib.sha256(raw).hexdigest() == '996e0d6582c8d39392e8c0cd9899ef4fb4599db29ccff2c9946c87d62f36177e'


@pytest.mark.parametrize('contracts_visible', [False, True])
def test_disclosed_line_search_crosses_real_service_without_extra_authority(tmp_path, monkeypatch, contracts_visible):
    fabric, native, _, _ = fixture(tmp_path, monkeypatch)
    source = fabric.capsule_workspace_root('branch') / 'lines.txt'
    content = 'header\r\nneedle = 1\n\fcontent\rneedle = 2\ntail\n'
    source.write_bytes(content.encode())
    services = build_application_service_registry((build_api_contract_application_service_binding(),
        *build_workspace_experiment_application_service_bindings(
            fabric.workspace_experiments, fabric=fabric, native_runner=native)))
    allowed = ('contracts.read', 'workspaces.read') if contracts_visible else ('workspaces.read',)

    def registry(version):
        catalog = application_service_tool_catalog(services, principal_id='user',
            allowed_capability_ids=allowed, discovery_version=version)
        return default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=version)

    current, old = registry(69), registry(68)
    entry = current.resolve('application.workspaces.read', '1.1.0')
    before = old.resolve('application.workspaces.read', '1.0.0').definition.as_dict()
    after = entry.definition.as_dict()
    after['description'], after['version'] = before['description'], before['version']
    assert after == before
    binding = default_harness_routing_policy().bind('operation.application-service.worker',
        _chat_binding().route, core_system_prompt='Read authorized evidence only.')
    for tool in ('application.workspaces.file', 'application.workspaces.write_file'):
        with pytest.raises(MediatedToolPermissionDenied):
            current.schema(tool, binding)
    if not contracts_visible:
        with pytest.raises(MediatedToolPermissionDenied):
            current.schema('application.contracts.read', binding)
    description = current.schema('application.workspaces.read', binding)['description']
    example = next(json.loads(s) for s in re.findall(r'`(\{"action"[^`]+\})`', description)
                   if 'find_text' in s)
    example.update(experiment_id='project-copy', path='lines.txt', find_text='needle', line_count=1)

    def read(**changes):
        args = entry.definition.validate_arguments({'payload_json': json.dumps({**example, **changes})})
        reply = entry.handler(_context(tmp_path, binding), args)
        assert reply['ok'], reply
        return reply['result']

    first = read()
    assert first['search']['matched_line'] == 2 and first['content'] == 'needle = 1\n'
    assert first['search']['found'] and not first['full_content']
    second = read(start_line=first['search']['next_start_line'])
    assert second['search']['matched_line'] == 4 and second['content'] == 'needle = 2\n'
    assert first['sha256'] == second['sha256'] == hashlib.sha256(content.encode()).hexdigest()
    missing = read(find_text='NEEDLE')
    assert missing['search']['found'] is False and missing['search']['matched_line'] is None
    assert missing['content'] == '' and not missing['full_content']
    assert source.read_bytes() == content.encode() and native.calls == []
    assert 'find_text' not in old.schema('application.workspaces.read',
        replace(binding, policy_version='2.92.0'))['description']
