"""parity-1: what the person can do on a page, a model (Rocko or a sub-orchestrator) can ask for, behind approval."""
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError, build_application_service_registry,
)
from agent_rocko.mediated_application_services import (
    APPLICATION_UPDATE_STATUS_TOOL_ID, PARITY_DISCOVERY, application_service_tool_catalog,
)
from agent_rocko.mediated_tool_contracts import MediatedToolApprovalRequired, MediatedToolExecutionError
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.orchestrator_fabric import capsule_has_capability, uses_every_capability
from .test_mediated_application_services import _specialist_service
from .test_mediated_tool_execution import _executor
from .test_orchestrator_fabric import _fabric
from .test_orchestrator_tool_preflight import approval, environment


def _model(principal='capsule/rocko', scopes=('orchestrators:manage', 'orchestrators:read'), **extra):
    """A model's call as the mediated tool projection makes it (the executor approved it before the handler)."""
    return ApplicationServiceContext('model-call', ApplicationPrincipal.internal(principal, scopes),
                                     operation_id='op-1', mediated_workload_id='w-1', mediated_lease_id='l-1',
                                     mediated_fencing_token=1, **{'mediated_tool_call': True, **extra})


# Part 1: the tool set by kind.

def _capsule(fabric, capsule_id, kind, capabilities, *, parent='rocko', depth=0):
    fabric.create_capsule(capsule_id=capsule_id, parent_capsule_id=parent, capsule_kind=kind, origin='delegated',
                          name=capsule_id, objective='Help.', isolation_level='logical', project_ids=(),
                          capability_ids=capabilities, can_create_children=depth > 0, max_descendant_depth=depth,
                          command_id=f'create-{capsule_id}')
    return fabric._retained_capsule(capsule_id)


def _tool_ids(fabric, capsule):
    catalog = fabric._chat_application_catalog(capsule, discovery_version=PARITY_DISCOVERY)
    if not catalog.entries():
        return set()  # No capability at all: an empty registry (it cannot even be sealed).
    registry = MediatedToolRegistry()
    catalog.register_into(registry)
    registry.seal()
    return set(registry._entries)


def test_sub_orchestrator_with_no_list_has_rockos_tools_a_narrowed_one_keeps_its_list_a_worker_is_unchanged(tmp_path):
    fabric = _fabric(tmp_path)
    fabric.reconcile_capabilities(build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric)), refresh_source=False)
    rocko = fabric._chat_capsule('rocko')
    wide = _capsule(fabric, 'wide', 'sub_orchestrator', ())
    narrow = _capsule(fabric, 'narrow', 'sub_orchestrator', ('orchestrators.read',))
    worker = _capsule(fabric, 'plain-worker', 'worker', ())
    every = _tool_ids(fabric, rocko)
    assert 'application.orchestrators.manage' in every
    assert _tool_ids(fabric, wide) == every  # Never narrowed: Rocko's tools, nothing saved was rewritten.
    assert fabric._chat_capsule('wide').capability_ids == ()
    # Narrowed to orchestrators.read: its read tools (the route list is one of them), nothing else of Rocko's.
    assert _tool_ids(fabric, narrow) == {tool for tool in every if tool.startswith('application.orchestrators.read')
                                         } | {'application.models.available_routes'}
    assert _tool_ids(fabric, worker) == set()  # A worker keeps exactly its own (empty) list.
    assert uses_every_capability(fabric, wide) and not uses_every_capability(fabric, narrow)
    assert not uses_every_capability(fabric, worker)
    assert capsule_has_capability(fabric, wide, 'orchestrators.manage')
    assert not capsule_has_capability(fabric, narrow, 'orchestrators.manage')
    # The service's own authority follows the same rule: the wide one may manage, the narrowed one may not.
    fabric.require_orchestrator_management_authority(principal_id='capsule/wide', action='capabilities', payload={})
    with pytest.raises(Exception, match='lacks orchestrators.manage'):
        fabric.require_orchestrator_management_authority(principal_id='capsule/narrow', action='capabilities',
                                                         payload={})
    # Wide sub-orchestrators (capability_ids == ()) also pass recursive coordination checks
    # and receive coordination tools in _recursive_tool_registry.
    wide_coord = _capsule(fabric, 'wide-coord', 'sub_orchestrator', (), depth=1)
    fabric._validate_recursive_coordination_capsule(wide_coord)
    wide_registry = fabric._recursive_tool_registry(wide_coord, recursive_coordination=True, discovery_version=80)
    assert 'application.orchestrators.create_workflow' in wide_registry._entries
    narrow_coord = _capsule(fabric, 'narrow-coord', 'sub_orchestrator', ('orchestrators.read',), depth=1)
    with pytest.raises(PermissionError, match='orchestrators.manage'):
        fabric._validate_recursive_coordination_capsule(narrow_coord)


def _services_fabric(tmp_path):
    fabric = _fabric(tmp_path)
    fabric.reconcile_capabilities(build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric)), refresh_source=False)
    return fabric


def test_an_empty_child_of_a_narrowed_parent_gets_nothing(tmp_path):
    # Review 1, finding 1: a narrowed parent cannot hand out everything through an empty child.
    fabric = _services_fabric(tmp_path)
    _capsule(fabric, 'lead', 'sub_orchestrator', ('orchestrators.manage',), depth=1)
    child = _capsule(fabric, 'empty-child', 'sub_orchestrator', (), parent='lead')
    assert not uses_every_capability(fabric, child)
    assert _tool_ids(fabric, child) == set()  # What an empty list meant before parity-1: nothing.
    with pytest.raises(PermissionError, match='orchestrators.manage'):
        fabric._validate_recursive_coordination_capsule(child)


def test_an_empty_grandchild_of_a_wide_sub_orchestrator_is_wide(tmp_path):
    fabric = _services_fabric(tmp_path)
    _capsule(fabric, 'wide-lead', 'sub_orchestrator', (), depth=1)
    grandchild = _capsule(fabric, 'wide-grandchild', 'sub_orchestrator', (), parent='wide-lead')
    assert uses_every_capability(fabric, grandchild)
    assert _tool_ids(fabric, grandchild) == _tool_ids(fabric, fabric._chat_capsule('rocko'))


def _graph(*rows):
    capsules = [SimpleNamespace(capsule_id=c, capsule_kind=k, capability_ids=caps, parent_capsule_id=p)
                for c, k, caps, p in rows]
    return SimpleNamespace(agent_graph=SimpleNamespace(snapshot=lambda: SimpleNamespace(capsules=capsules))), {
        row.capsule_id: row for row in capsules}


def test_wide_ancestry_is_checked_up_to_the_master_and_a_broken_one_is_not_wide():
    sub = 'sub_orchestrator'
    # wide -> narrowed -> empty: not wide (the guard keeps a list inside its parent's, so this is built directly).
    fabric, rows = _graph(('rocko', 'master_orchestrator', (), None), ('wide', sub, (), 'rocko'),
                          ('narrowed', sub, ('history.read',), 'wide'), ('empty', sub, (), 'narrowed'),
                          ('deep', sub, (), 'wide'), ('lost', sub, (), 'missing'),
                          ('loop-a', sub, (), 'loop-b'), ('loop-b', sub, (), 'loop-a'),
                          ('under-worker', sub, (), 'w'), ('w', 'worker', (), 'rocko'))
    assert uses_every_capability(fabric, rows['wide']) and uses_every_capability(fabric, rows['deep'])
    assert not uses_every_capability(fabric, rows['empty'])
    assert capsule_has_capability(fabric, rows['narrowed'], 'history.read')
    assert not capsule_has_capability(fabric, rows['empty'], 'history.read')
    for name in ('lost', 'loop-a', 'under-worker'):  # Missing parent, a cycle, a worker above: not wide.
        assert not uses_every_capability(fabric, rows[name])
    chain = [('rocko', 'master_orchestrator', (), None)] + [
        (f'c{i}', sub, (), 'rocko' if i == 0 else f'c{i - 1}') for i in range(80)]
    fabric, rows = _graph(*chain)
    assert uses_every_capability(fabric, rows['c10']) and not uses_every_capability(fabric, rows['c79'])  # Bound.
    broken = SimpleNamespace(agent_graph=SimpleNamespace(snapshot=lambda: (_ for _ in ()).throw(OSError('locked'))))
    assert not uses_every_capability(broken, rows['c1'])  # Unreadable graph: not wide.


# Part 2: each opened action. The model can ask for it (its card, then the service); Read only refuses it before any
# card, because each goes through an effect tool (the executor's level check reads only the tool's effect).

ORCHESTRATOR = ('orchestrators.manage', 'application.orchestrators.manage')
PROFILES = [{'profile_id': 'kept', 'description': '', 'template': {
    'name': 'Kept', 'objective': 'Help.', 'capsule_kind': 'worker', 'project_ids': [], 'capability_ids': [],
    'can_create_children': False, 'max_descendant_depth': 0, 'model_route_ref': None}}]
OPENED = {
    'archive_skill_candidate': (*ORCHESTRATOR, {'action': 'archive_skill_candidate', 'capsule_id': 'rocko',
                                                'package_id': 'p-1', 'expected_package_sha256': '0' * 64}),
    'delete_skill_candidate': (*ORCHESTRATOR, {'action': 'delete_skill_candidate', 'capsule_id': 'rocko',
                                               'package_id': 'p-1', 'expected_package_sha256': '0' * 64}),
    'remove_agent_profiles': (*ORCHESTRATOR, {'action': 'profiles_save', 'profiles': PROFILES,
                                              'default_profile_id': None, 'expected_revision': 3,
                                              'command_id': 'remove-two', 'preserve_existing': False}),
    'user_appearance': ('settings.manage', 'application.settings.manage', {
        'action': 'apply', 'scope': {'kind': 'user', 'scope_id': 'user'}, 'expected_revision': 0,
        'idempotency_key': 'theme-1', 'dry_run': False,
        'changes': [{'operation': 'set', 'key': 'appearance.theme', 'value': 'mono'}]}),
    'authorize_workflow_builds': (*ORCHESTRATOR, {'action': 'authorize_workflow_builds', 'workflow_id': 'flow-1',
                                                  'isolated_builds': {'max_candidates': 1}}),
    'lmstudio.release_interrupted': ('models.fleet', 'application.models.fleet.effects', {
        'action': 'lmstudio.release_interrupted', 'instance_id': 'owned', 'expected_command_key': 'load-1',
        'confirmed_remote_stop': True, 'reason': 'The person restarted LM Studio'}),
    'network.configure': ('server.manage', 'application.server.manage', {
        'action': 'network.configure', 'config': {'port': 8765}, 'confirmed': True}),
    'windows.addresses': ('server.manage', 'application.server.manage', {'action': 'windows.addresses',
                                                                         'confirmed': True}),
    'windows.remove': ('server.manage', 'application.server.manage', {'action': 'windows.remove',
                                                                      'confirmed': True}),
}


def _registry(capability, calls, discovery=PARITY_DISCOVERY):
    catalog = application_service_tool_catalog(_specialist_service(capability, calls), principal_id='capsule/rocko',
                                               discovery_version=discovery)
    registry = MediatedToolRegistry()
    catalog.register_into(registry)
    registry.seal()
    return registry


@pytest.mark.parametrize('name', sorted(OPENED))
@pytest.mark.parametrize('level', ['ask', 'read_only'])
def test_each_opened_action_asks_its_card_and_read_only_refuses_it(tmp_path, name, level):
    capability, tool_id, payload = OPENED[name]
    calls = []
    registry = _registry(capability, calls)
    definition = registry._entries[tool_id].definition
    assert definition.effect != 'read_only' and definition.approval_required
    env = environment(tmp_path)
    executor = _executor(env, registry)
    if level == 'read_only':  # As TaskApprovalRouter.level_refusal answers for an orchestrator on Read only.
        executor.task_approval_authority = SimpleNamespace(level_refusal=lambda invocation: 'Rocko is on Read only.')
    call = env.invocation(f'opened-{level}', tool_id=tool_id, tool_version=definition.version,
                          arguments={'payload': payload})
    if level == 'read_only':
        with pytest.raises(MediatedToolExecutionError) as refused:
            executor.execute(call, env.binding)
        assert 'Read only' in refused.value.failure_detail and refused.value.receipt.approval_id is None
        assert calls == []
        assert [event.event_type for event in executor.events_for_invocation(call.invocation_id)] == [
            'mediated_tool.failed']
        return
    with pytest.raises(MediatedToolApprovalRequired):  # The same card the tool's other effects show.
        executor.execute(call, env.binding)
    assert calls == []
    executor.approve(call, env.binding, approval(env, call))
    result = executor.execute(call, env.binding)
    assert result.receipt.approval_id is not None and calls[-1]['payload'] == payload
    assert calls[-1]['principal_id'] == 'capsule/rocko'
    assert 'mediated_tool.succeeded' in [event.event_type for event in executor.events_for_invocation(
        call.invocation_id)]


@pytest.mark.parametrize('name', ['archive_skill_candidate', 'remove_agent_profiles', 'lmstudio.release_interrupted'])
def test_older_catalogs_still_refuse_what_they_never_offered(name):
    capability, tool_id, payload = OPENED[name]
    entry = _registry(capability, [], discovery=PARITY_DISCOVERY - 1)._entries[tool_id]
    with pytest.raises(ValueError):
        entry.validate_arguments({'payload': payload})


def test_application_update_status_is_a_read_that_needs_no_card(tmp_path):
    calls = []
    registry = _registry('self_build.application_update', calls)
    definition = registry._entries[APPLICATION_UPDATE_STATUS_TOOL_ID].definition
    assert definition.effect == 'read_only' and not definition.approval_required
    assert APPLICATION_UPDATE_STATUS_TOOL_ID in registry._entries['application.self_build.application_update'] \
        .definition.description
    env = environment(tmp_path)
    executor = _executor(env, registry)
    call = env.invocation('status', tool_id=APPLICATION_UPDATE_STATUS_TOOL_ID, tool_version=definition.version,
                          arguments={})
    executor.execute(call, env.binding)
    assert calls == [{'principal_id': 'capsule/rocko', 'payload': {'action': 'status'}}]
    assert APPLICATION_UPDATE_STATUS_TOOL_ID not in _registry('self_build.application_update', [],
                                                              discovery=PARITY_DISCOVERY - 1)._entries


# The services: an approved model call is accepted; anything else stays the person's, as before.

def test_server_takes_the_three_network_actions_from_an_approved_model_call_only():
    from agent_rocko.server_application_services import build_server_application_bindings
    done = []
    manager = SimpleNamespace(configure=lambda config: done.append(('configure', config)) or {},
                              windows_addresses=lambda: done.append(('addresses',)) or {},
                              apply_windows_forwarding=lambda remove: done.append(('forward', remove)) or {})
    manage = {b.capability_id: b for b in build_server_application_bindings(
        manager, None, None, scope_provider=lambda: ())}['server.manage'].handler
    model = _model(scopes=('server:manage',))
    for name in ('network.configure', 'windows.addresses', 'windows.remove'):
        manage(model, OPENED[name][2])
    assert done == [('configure', {'port': 8765}), ('addresses',), ('forward', True)]
    unapproved = ApplicationServiceContext('x', ApplicationPrincipal.internal('capsule/rocko', ()))
    for context, payload in ((model, {'action': 'windows.apply', 'confirmed': True}),  # Stays on the page.
                             (unapproved, OPENED['windows.remove'][2])):
        with pytest.raises(ApplicationServiceError) as refused:
            manage(context, payload)
        assert refused.value.status == 403
    assert len(done) == 3


def test_lm_studio_release_takes_an_approved_model_call():
    from agent_rocko.lm_studio_application_service import handle_lm_studio
    calls = []
    manager = SimpleNamespace(release_interrupted=lambda instance, **fields: calls.append((instance, fields)) or {})
    handle_lm_studio(manager, _model(scopes=('models:manage',)), OPENED['lmstudio.release_interrupted'][2])
    assert calls[0][0] == 'owned' and calls[0][1]['operator_id'] == 'capsule/rocko'
    unapproved = ApplicationServiceContext('x', ApplicationPrincipal.internal('capsule/rocko', ()))
    with pytest.raises(ApplicationServiceError):
        handle_lm_studio(manager, unapproved, OPENED['lmstudio.release_interrupted'][2])
    assert len(calls) == 1


def test_the_persons_own_appearance_is_writable_by_an_approved_model_call(tmp_path):
    from agent_rocko.settings_application_services import (
        build_settings_application_service_bindings, first_party_scope_authorizer)
    from agent_rocko.settings_authority import SettingsAuthority
    from agent_rocko.settings_contracts import SettingScope
    manage = {b.capability_id: b for b in build_settings_application_service_bindings(
        SettingsAuthority(tmp_path), scope_authorizer=first_party_scope_authorizer)}['settings.manage'].handler
    model = _model(scopes=('settings:manage', 'settings:read'))
    result = manage(model, OPENED['user_appearance'][2])
    assert result['current_revision'] == 1
    user, other = SettingScope('user', 'user'), SettingScope('user', 'alice')
    unapproved = ApplicationServiceContext('x', ApplicationPrincipal.internal('capsule/rocko', ()))
    page = ApplicationServiceContext('x', ApplicationPrincipal('first-party-ui:one', 'http', (), True, False))
    assert first_party_scope_authorizer(model, user, True) and not first_party_scope_authorizer(model, other, True)
    assert first_party_scope_authorizer(page, user, True)  # The page, as before.
    assert not first_party_scope_authorizer(unapproved, user, True)  # Not an approved model call: its own scope only.
    assert first_party_scope_authorizer(model, SettingScope('app', 'agent-rocko'), False)


def test_profile_removal_and_workflow_builds_take_an_approved_model_call(tmp_path):
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    from .test_manual_workflow_builds import create_manual, grant_payload
    from .test_orchestration_workflow import _Scenario
    from .test_orchestration_workflow_runtime import _clear
    from .test_orchestration_workflow_services import _context, _invoke, MANAGE, READ
    scenario = _Scenario(tmp_path / 'flow', mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry, _ = create_manual(scenario, runtime)
    two = PROFILES + [{**PROFILES[0], 'profile_id': 'removed'}]
    saved = _invoke(registry, MANAGE, {'action': 'profiles_save', 'profiles': two, 'default_profile_id': None,
                                       'expected_revision': 0, 'command_id': 'both'})  # The person.
    assert saved.ok, saved.error_message
    removal = {'action': 'profiles_save', 'profiles': PROFILES, 'default_profile_id': None,
               'expected_revision': saved.result['revision'], 'command_id': 'remove', 'preserve_existing': False}
    # Review 3: a model execution the executor did not approve keeps every profile.
    unapproved_model = _model(mediated_tool_call=False)
    refused = _invoke(registry, MANAGE, removal, unapproved_model)
    assert not refused.ok and "Removing agent profiles is the person's action" in refused.error_message
    removed = _invoke(registry, MANAGE, removal, _model())
    assert removed.ok, removed.error_message
    profiles = _invoke(registry, READ, {'action': 'profiles'}, _context()).result['profiles']
    assert [row['profile_id'] for row in profiles] == ['kept']
    unapproved = ApplicationServiceContext('x', ApplicationPrincipal.internal(
        'capsule/rocko', ('orchestrators:manage', 'orchestrators:read')))
    assert _invoke(registry, MANAGE, grant_payload(scenario.workflow_id), unapproved).status == 403
    # Review 4: approved by a host rule (a task grant), not the person's own card: refused, nothing granted.
    automatic = _model(task_grant={'stream_id': 'grants', 'event_id': 'grant-1', 'event_hash': '0' * 64})
    refused = _invoke(registry, MANAGE, grant_payload(scenario.workflow_id), automatic)
    assert refused.status == 403 and 'needs your own approval' in refused.error_message
    assert scenario.fabric.task_build_authority.workflow_status(scenario.workflow_id)['state'] == 'available'
    granted = _invoke(registry, MANAGE, grant_payload(scenario.workflow_id), _model())
    assert granted.status == 200, granted.error_message
    assert scenario.fabric.task_build_authority.workflow_status(scenario.workflow_id)['state'] == 'granted'
    _clear(scenario.broker)
