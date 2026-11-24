"""The model bridge preserves both existing authorities, hashes and approval."""
import hashlib
import time

import pytest

from agent_rocko.application_services import ApplicationServiceError, build_application_service_registry
from agent_rocko.canvas_application_services import build_canvas_application_service_bindings
from agent_rocko.canvas_authority import CanvasAuthority
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from agent_rocko.model_provider import ModelRoute
from agent_rocko.workspace_experiment_application_services import build_workspace_experiment_application_service_bindings
from .test_workspace_file_edits import fixture
from .test_workspace_session_release import archive, release


INSPECT = 'application.canvases.inspect_workspace_file'
ATTACH = 'application.canvases.attach_workspace_file'


def setup(tmp_path, *, version=81, allowed=None, owner='branch'):
    fabric, workspace = fixture(tmp_path)
    root = fabric.capsule_workspace_root('branch')
    body = b'print("exact owned result")\n'
    (root / 'finished.py').write_bytes(body)
    canvas = CanvasAuthority(tmp_path / 'canvas.sqlite3', artifact_store=workspace.artifact_store)
    created = canvas.create(owner_capsule_id=owner, session_id='session', name='Result',
        command_id='create-canvas', principal_id='capsule/' + owner, canvas_id='result')
    services = build_application_service_registry((
        *build_canvas_application_service_bindings(canvas, workspace=workspace, fabric=fabric),
        *build_workspace_experiment_application_service_bindings(workspace, fabric=fabric),
    ))
    tools = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id='capsule/' + owner, allowed_capability_ids=allowed,
        recursive_coordination=True, discovery_version=version), discovery_version=version)
    context = MediatedToolContext(workspace_root=root, operation_id='publish-operation',
        workload_id='deliver', invocation_id='deliver-file', lease_id='lease',
        fencing_token=1, started_at_ns=time.time_ns())
    args = {'canvas_id': 'result', 'experiment_id': 'project-copy',
        'workspace_path': 'finished.py', 'expected_sha256': hashlib.sha256(body).hexdigest(),
        'expected_revision': created.revision, 'expected_change_token': created.change_token,
        'command_id': 'publish-exact-file', 'node_id': 'finished'}
    return fabric, workspace, root, canvas, tools, context, args, body


def test_typed_bridge_publishes_exact_copy_and_retains_normal_approval(tmp_path):
    fabric, workspace, root, canvas, tools, context, args, body = setup(tmp_path)
    inspect = tools.resolve(INSPECT, '1.0.0')
    attach = tools.resolve(ATTACH, '1.0.0')
    assert not inspect.definition.approval_required
    assert attach.definition.approval_required and attach.definition.effect == 'external_effect'
    reviewed = inspect.handler(context, inspect.validate_arguments({
        'canvas_id': 'result', 'experiment_id': 'project-copy', 'path': 'finished.py'}))['result']
    assert reviewed['sha256'] == args['expected_sha256']
    assert workspace.artifact_store.get(reviewed['artifact_id']) is None
    # Invoke the approved handler boundary directly; this unit does not assert
    # that an unapproved model invocation could execute the effect.
    result = attach.handler(context, attach.validate_arguments(args))['result']
    saved = workspace.artifact_store.verify(result['artifact_id'])
    assert b''.join(workspace.artifact_store.iter_verified_range(saved)) == body
    assert (root / 'finished.py').read_bytes() == body
    assert canvas.read('result', principal_id='capsule/branch').revision == 2
    assert result['content_exposed_as_path'] is False
    archive(fabric, 'branch')
    proof = release(fabric)
    release(fabric, review_sha256=proof['review_sha256'])
    (root / 'finished.py').unlink()
    assert attach.handler(context, args)['result']['replayed'] is True


def test_generic_canvas_tools_do_not_gain_secondary_workspace_scopes(tmp_path):
    _, _, _, _, tools, context, args, _ = setup(tmp_path)
    for key, payload in (
        ('application.canvases.manage', {**args, 'action': 'attach'}),
        ('application.canvases.read', {'action': 'inspect_workspace_file', 'canvas_id': 'result',
            'experiment_id': 'project-copy', 'path': 'finished.py'}),
    ):
        with pytest.raises(ApplicationServiceError) as error:
            tools.resolve(key, tools._entries[key].definition.version).handler(context, {'payload': payload})
        assert error.value.status == 403
        assert ('application.canvases.attach_workspace_file' if key.endswith('manage')
                else INSPECT) in str(error.value)
        assert "updating another session's instructions does not fix" in str(error.value)


@pytest.mark.parametrize('version,allowed', [(80, None), (81, ('canvases.read',))])
def test_missing_projection_never_suggests_an_unavailable_tool(tmp_path, version, allowed):
    _, _, _, _, tools, context, _, _ = setup(tmp_path, version=version, allowed=allowed)
    generic = tools._entries['application.canvases.read']
    with pytest.raises(ApplicationServiceError) as error:
        generic.handler(context, {'payload': {'action': 'inspect_workspace_file', 'canvas_id': 'result',
            'experiment_id': 'project-copy', 'path': 'finished.py'}})
    assert error.value.status == 403
    assert str(error.value) == 'Workspace read scope is required'


def test_create_current_derives_the_real_conversation_and_session(tmp_path):
    fabric, _, _, canvas, tools, context, _, _ = setup(tmp_path)
    entry = tools.resolve('application.canvases.create_current', '1.0.0')
    assert entry.definition.approval_required
    arguments = {'name': 'My app', 'command_id': 'exact-conversation-canvas'}
    result = entry.handler(context, entry.validate_arguments(arguments))['result']
    saved = canvas.read(result['canvas_id'], principal_id='capsule/branch')
    assert saved.owner_capsule_id == 'branch'
    assert saved.session_id == fabric._chat_capsule('branch').session.session_id
    assert entry.handler(context, arguments)['result']['replayed']
    with pytest.raises(ValueError, match='unexpected fields'):
        entry.validate_arguments({**arguments, 'owner_capsule_id': 'someone-else'})


@pytest.mark.parametrize('allowed,missing', [
    (('canvases.read',), INSPECT),
    (('canvases.manage',), ATTACH),
    (('workspaces.read', 'workspaces.manage'), ATTACH),
])
def test_bridge_is_absent_without_both_capabilities(tmp_path, allowed, missing):
    *_, tools, _context, _args, _body = setup(tmp_path, allowed=allowed)
    assert missing not in tools._entries


def test_old_discovery_has_no_bridge_and_recursive_manifest_has_no_new_effect(tmp_path):
    *_, old, _context, _args, _body = setup(tmp_path / 'old', version=80)
    assert INSPECT not in old._entries and ATTACH not in old._entries
    *_, tools, _context, _args, _body = setup(tmp_path / 'current')
    policy = default_harness_routing_policy()
    route = ModelRoute('fixture', 'https://example.test/v1', 'model', 'remote_allowed')
    recursive = policy.bind('operation.orchestration.worker', route, core_system_prompt='core')
    primary = policy.bind('chat', route, core_system_prompt='core')
    assert ATTACH not in {tool['tool_id'] for tool in tools.manifest(recursive)['tools']}
    assert ATTACH in {tool['tool_id'] for tool in tools.manifest(primary)['tools']}


@pytest.mark.parametrize('owner,change,status', [
    ('intruder', {}, 409),
    ('branch', {'expected_sha256': '0' * 64}, 409),
    ('branch', {'expected_revision': 2}, 409),
    ('branch', {'workspace_path': '../finished.py'}, 400),
])
def test_bridge_refuses_foreign_stale_or_escape_before_publication(tmp_path, owner, change, status):
    _, workspace, _, canvas, tools, context, args, _ = setup(tmp_path, owner=owner)
    with pytest.raises(ApplicationServiceError) as error:
        tools.resolve(ATTACH, '1.0.0').handler(context, {**args, **change})
    assert error.value.status == status
    assert canvas.read('result', principal_id='capsule/' + owner).revision == 1
    assert workspace.artifact_store.get('sha256:' + args['expected_sha256']) is None
