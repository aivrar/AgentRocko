"""Real graph/copy/grant authorities; no model, shell, account or source edits."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.conversation_branches import create_conversation
from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.mediated_tool_contracts import MediatedToolInvalidArguments, MediatedToolPermissionDenied
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.task_new_projects import assignment, authorize
from agent_rocko.workspace_experiments import WorkspaceExperimentAuthority
from .test_conversation_branches import setup, request, seed


TASK = {'editable_paths': ['index.html', 'test_game.py'], 'commands': [
    {'runtime': 'python', 'arguments': ['test_game.py'], 'timeout_seconds': 10}],
    'max_writes': 2, 'max_runs': 1}


def project_fixture(tmp_path, monkeypatch, *, automatic=False, old=False):
    fabric, executor, registry, local = setup(tmp_path)
    fabric.workspace_experiments = WorkspaceExperimentAuthority(tmp_path/'copies.sqlite3',
        workspace_root=fabric.source_root, artifact_store=ProductArtifactStore(tmp_path/'project-files'))
    user = ApplicationPrincipal.internal('user', ('orchestrators:chat',))
    origin = None
    context = local
    if automatic:
        execution = fabric.task_execution_authority
        if old:
            monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', 42)
        execution.grant(user, capsule_id='rocko', request_id='new-project-task', prompt='Make a game',
            options={'mode': 'full_auto', 'max_effects': 3})
        event = seed(fabric, [('chat.user.message', 'Make a game')], key='new-project-task')[-1]
        origin = dict(kind='user_message', stream_id=event.stream_id, event_id=event.event_id,
            event_hash=event.event_hash, capsule_id='rocko')
        monkeypatch.setattr('agent_rocko.workflow_delivery_origin.resolve_workflow_continuation',
            lambda *_a, **_k: {'origin': origin})
        context = ApplicationServiceContext('create-project', ApplicationPrincipal.internal(
            'capsule/rocko', ('orchestrators:manage',)), coordination_action='create',
            operation_id='project-creation', mediated_workload_id='lead',
            mediated_lease_id='project-lease', mediated_fencing_token=1)
    payload = request('new_project', project_task=TASK)
    payload.update(capability_ids=['workspaces.read', 'workspaces.manage'],
        can_create_children=True, max_descendant_depth=1)
    creation = {k:v for k,v in payload.items() if k not in {'action','conversation','share_with_creator'}}
    creation['_initial_grantees'] = (('user', 'user'), ('capsule', 'rocko'))
    return fabric, context, creation, payload['conversation'], origin


def create(fixture):
    fabric, context, creation, config, origin = fixture
    return create_conversation(fabric, creation=creation, conversation=config,
        principal_id=context.principal.principal_id, _task_context=context)


def _followup_origin(fixture, *, grant=True, capsule_id='rocko'):
    fabric=fixture[0]
    prompt='Finish only this existing managed project.'
    if grant:
        fabric.task_execution_authority.grant(ApplicationPrincipal.internal('user',('orchestrators:chat',)),
            capsule_id=capsule_id,request_id='project-followup',prompt=prompt,
            options={'mode':'full_auto','max_effects':2})
    event=seed(fabric,[('chat.user.message',prompt)],key='project-followup',capsule_id=capsule_id)[-1]
    return dict(kind='user_message',stream_id=event.stream_id,event_id=event.event_id,
        event_hash=event.event_hash,capsule_id=capsule_id)


@pytest.mark.parametrize('boundary',['no_full_auto','old_policy','manual_project','other_conversation'])
def test_fresh_followup_does_not_claim_other_project_authority(tmp_path,monkeypatch,boundary):
    fixture=project_fixture(tmp_path,monkeypatch,automatic=boundary!='manual_project')
    create(fixture)
    if boundary=='old_policy':
        monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION',46)
    origin=_followup_origin(fixture,grant=boundary!='no_full_auto')
    if boundary=='other_conversation':
        origin={**origin,'capsule_id':'unrelated-conversation'}
    assert assignment(fixture[0],'branch',origin) is None


def test_fresh_followup_retains_paths_commands_and_obeys_its_own_revocation(tmp_path,monkeypatch):
    fixture=project_fixture(tmp_path,monkeypatch,automatic=True)
    create(fixture)
    origin=_followup_origin(fixture)
    fabric=fixture[0]
    selected=assignment(fabric,'branch',origin)
    assert {k:v for k,v in selected['options'].items() if k!='experiment_id'}==TASK
    old=fabric.task_execution_authority._records(fabric._chat_capsule('rocko'),'new-project-task')
    assert len(old)==1
    fabric.task_execution_authority.revoke(ApplicationPrincipal.internal('user',('orchestrators:chat',)),
        capsule_id='rocko',request_id='project-followup')
    with pytest.raises(MediatedToolPermissionDenied,match='revoked'):
        assignment(fabric,'branch',origin)
    assert fabric.task_execution_authority._records(fabric._chat_capsule('rocko'),'new-project-task')==old


def test_selected_project_followup_cannot_claim_a_sibling_project(tmp_path,monkeypatch):
    fixture=project_fixture(tmp_path,monkeypatch,automatic=True)
    created=create(fixture)
    fabric,context,creation,config,original=fixture
    other_creation={**creation,'capsule_id':'other-project','command_id':'create-other-project'}
    other=create_conversation(fabric,creation=other_creation,conversation=config,
        principal_id=context.principal.principal_id,_task_context=context)
    with pytest.raises(PermissionError,match='publish_content'):
        _followup_origin(fixture,capsule_id='branch')
    fabric.grant_visibility(grant_id='local-project-editor',subject_capsule_id='branch',
        grantee_kind='user',grantee_id='user',scope_kind='capsule',scope_id='branch',
        permissions=('publish_content',),expires_at_ns=None,command_id='local-project-editor')
    origin=_followup_origin(fixture,capsule_id='branch')
    selected=assignment(fabric,'branch',origin)
    assert selected['options']['experiment_id']==created['conversation']['workspace']['experiment_id']
    assert assignment(fabric,'other-project',origin) is None
    assert other['conversation']['workspace']['experiment_id']!=selected['options']['experiment_id']


def test_project_team_guidance_is_new_only_and_grants_no_new_authority():
    from agent_rocko.task_execution_authorization import _context_text, _POLICY_VERSION
    assert _POLICY_VERSION >= 46
    current = _context_text(32, 46)
    assert 'can_create_children=true' in current
    assert 'as children' in current
    assert 'already bound copy' in current
    assert 'orchestrator-new-coding-project' not in _context_text(32, 45)


def test_deeply_frozen_mediated_project_arguments_are_normalized_before_identity(tmp_path, monkeypatch):
    from agent_rocko.mediated_tool_contracts import _freeze_json
    fixture = project_fixture(tmp_path, monkeypatch, automatic=True)
    fabric, context, creation, config, origin = fixture
    created = create_conversation(fabric, creation=creation, conversation=_freeze_json(config),
        principal_id=context.principal.principal_id, _task_context=context)
    root = fabric.capsule_workspace_root('branch')
    assert list(root.iterdir()) == []
    assert created['conversation']['project_task']['editable_paths'] == TASK['editable_paths']
    assert create(fixture)['replayed']


def test_manual_blank_project_copies_nothing_and_replays_without_erasing_work(tmp_path, monkeypatch):
    fixture = project_fixture(tmp_path, monkeypatch)
    fabric = fixture[0]
    source = (fabric.source_root/'pyproject.toml').read_bytes()
    result = create(fixture)
    assert result['conversation']['mode'] == 'new_project'
    assert result['conversation']['source'] is None
    root = fabric.capsule_workspace_root('branch')
    assert root != fabric.source_root and list(root.iterdir()) == []
    (root/'index.html').write_text('<p>Retain completed work</p>')
    assert create(fixture)['replayed']
    assert (root/'index.html').read_text() == '<p>Retain completed work</p>'
    assert (fabric.source_root/'pyproject.toml').read_bytes() == source
    assert result['conversation']['project_origin'] is None


def test_a_full_auto_project_starts_from_the_agents_own_capture(tmp_path, monkeypatch):
    # Source178 (P175L): workers can be placed only under a new_project; now one can start with the agent's files.
    fixture = project_fixture(tmp_path, monkeypatch, automatic=True)
    fabric, context, creation, config, origin = fixture
    source = fabric.source_root / 'pyproject.toml'
    before = source.read_bytes()
    checkpoint = fabric.workspace_experiments.capture_checkpoint(['pyproject.toml'], created_by='capsule/rocko')
    config['seed_checkpoint_id'] = checkpoint['snapshot_id']
    created = create(fixture)
    assert created['conversation']['seed_checkpoint_id'] == checkpoint['snapshot_id']
    root = fabric.capsule_workspace_root('branch')
    assert root != fabric.source_root and (root / 'pyproject.toml').read_bytes() == before
    selected = assignment(fabric, 'branch', origin)
    assert selected['open'] is True  # The same allowance as any project it made.
    (root / 'pyproject.toml').write_text('edited in the copy')
    assert source.read_bytes() == before  # No link back to the source.
    assert create(fixture)['replayed']


def test_a_full_auto_project_starts_from_a_capture_of_a_listed_folder(tmp_path, monkeypatch):
    # Source180 (P179L): a capture from a folder other than AR's tree carries that folder's identity.
    fixture = project_fixture(tmp_path, monkeypatch, automatic=True)
    fabric, context, creation, config, origin = fixture
    authority = fabric.workspace_experiments
    folder = (tmp_path / 'user-folder').resolve()
    (folder / 'src').mkdir(parents=True)
    (folder / 'src' / 'listtools.py').write_text('def last_n(items, n): return items[-n - 1:]')
    source = WorkspaceExperimentAuthority(authority.database_path, workspace_root=folder,
        artifact_store=authority.artifact_store, operation_log=authority.operation_log, clock_ns=authority.clock_ns)
    checkpoint = source.capture_checkpoint(['src/listtools.py'], created_by='capsule/rocko')
    config['seed_checkpoint_id'] = checkpoint['snapshot_id']
    created = create(fixture)
    assert created['conversation']['seed_checkpoint_id'] == checkpoint['snapshot_id']
    root = fabric.capsule_workspace_root('branch')
    assert root != folder and (root / 'src' / 'listtools.py').read_text().endswith('items[-n - 1:]')
    assert assignment(fabric, 'branch', origin)['open'] is True
    (root / 'src' / 'listtools.py').write_text('def last_n(items, n): return items[-n:]')
    assert (folder / 'src' / 'listtools.py').read_text().endswith('items[-n - 1:]')  # The folder is not changed.
    assert create(fixture)['replayed']


@pytest.mark.parametrize('seed_by,kind,error', [
    ('first-party-ui:owner', 'checkpoint', 'captured itself'),
    ('capsule/other', 'checkpoint', 'captured itself'),
    ('capsule/rocko', 'promotion_candidate', 'captured itself'),
    (None, None, 'not found'),
])
def test_a_project_never_starts_from_someone_elses_capture(tmp_path, monkeypatch, seed_by, kind, error):
    fixture = project_fixture(tmp_path, monkeypatch, automatic=True)
    fabric, context, creation, config, origin = fixture
    if seed_by is None:
        seed = 'workspace-checkpoint:' + '0' * 64
    else:
        checkpoint = fabric.workspace_experiments.capture_checkpoint(['pyproject.toml'], created_by=seed_by)
        seed = checkpoint['snapshot_id'] if kind == 'checkpoint' else fabric.workspace_experiments.prepare_promotion(
            checkpoint['snapshot_id'], created_by=seed_by)['candidate']['snapshot_id']
    config['seed_checkpoint_id'] = seed
    with pytest.raises((ValueError, MediatedToolPermissionDenied), match=error):
        create(fixture)
    assert not any(c.capsule_id == 'branch' for c in fabric.agent_graph.snapshot().capsules)


def test_a_manual_project_cannot_start_from_a_capture(tmp_path, monkeypatch):
    fixture = project_fixture(tmp_path, monkeypatch)
    fabric, context, creation, config, origin = fixture
    config['seed_checkpoint_id'] = fabric.workspace_experiments.capture_checkpoint(
        ['pyproject.toml'], created_by='capsule/rocko')['snapshot_id']
    with pytest.raises(MediatedToolPermissionDenied, match="Only an agent"):
        create(fixture)


def test_only_a_new_catalog_offers_a_seeded_project():
    from agent_rocko.conversation_branches import CONVERSATION_CREATE_SCHEMA, CONVERSATION_CREATE_SCHEMA_V98
    assert 'seed_checkpoint_id' in CONVERSATION_CREATE_SCHEMA['properties']
    assert 'seed_checkpoint_id' not in CONVERSATION_CREATE_SCHEMA_V98['properties']


@pytest.mark.parametrize('extra', [{'experiment_id':'other'}, {'source_capsule_id':'rocko'},
    {'project_task':{**TASK, 'editable_paths':['../outside']}}])
def test_bad_project_options_create_no_capsule_or_copy(tmp_path, monkeypatch, extra):
    fixture = project_fixture(tmp_path, monkeypatch)
    fixture[3].update(extra)
    with pytest.raises((ValueError, MediatedToolPermissionDenied)):
        create(fixture)
    assert not any(c.capsule_id == 'branch' for c in fixture[0].agent_graph.snapshot().capsules)
    assert not list((tmp_path/'experiments').glob('**/files'))


def test_old_full_auto_cannot_gain_new_project_authority(tmp_path, monkeypatch):
    fixture = project_fixture(tmp_path, monkeypatch, automatic=True, old=True)
    with pytest.raises(MediatedToolPermissionDenied, match='fresh Full auto'):
        create(fixture)
    assert not any(c.capsule_id == 'branch' for c in fixture[0].agent_graph.snapshot().capsules)


def test_new_project_authority_is_exact_revocable_and_shares_original_action_cap(tmp_path, monkeypatch):
    fixture = project_fixture(tmp_path, monkeypatch, automatic=True)
    fabric, context, creation, config, origin = fixture
    created = create(fixture)
    experiment = created['conversation']['workspace']['experiment_id']
    assert assignment(fabric, 'branch', origin)['options']['editable_paths'] == TASK['editable_paths']
    assert assignment(fabric, 'rocko', origin) is None
    with pytest.raises(MediatedToolPermissionDenied,match='origin changed'):
        assignment(fabric, 'branch', {**origin, 'event_hash':'0'*64})
    assert len(fabric.task_execution_authority._records(fabric._chat_capsule('rocko'),'new-project-task'))==1
    workload = SimpleNamespace(workload_id='edit', owner_capsule_id='branch', attempt=1)
    monkeypatch.setattr(fabric, '_operation_authority', lambda _: SimpleNamespace(
        snapshot=lambda: SimpleNamespace(workloads=[workload])))
    monkeypatch.setattr('agent_rocko.workflow_workspace_scopes.operation_scope', lambda *_: None)
    workspace = fabric.task_workspace_authority
    def invocation(number, path='index.html', tool='create_file', **more):
        return SimpleNamespace(operation_id='test', workload_id='edit', workload_attempt=1,
            invocation_sha256=str(number)*64, tool_id='application.workspaces.'+tool,
            arguments={'experiment_id':experiment, 'path':path, 'content':'hello', **more})
    call = invocation(1)
    approval = authorize(workspace, call, origin=origin, root=None, previous=None, reserve_run=False)
    assert authorize(workspace, call, origin=origin, root=None, previous=approval, reserve_run=False) == approval
    with pytest.raises(MediatedToolInvalidArguments, match='outside'):
        authorize(workspace, invocation(2, '../unlisted.txt'), origin=origin, root=None, previous=None, reserve_run=False)
    authorize(workspace, invocation(2), origin=origin, root=None, previous=None, reserve_run=False)
    with pytest.raises(MediatedToolPermissionDenied, match='attempt limit'):
        authorize(workspace, invocation(3), origin=origin, root=None, previous=None, reserve_run=False)
    owner = fabric._chat_capsule('rocko')
    rows = fabric.task_execution_authority._records(owner, 'new-project-task')
    assert len(rows) == 3 and all(r.payload['project_effect']['experiment_id'] == experiment for r in rows[1:])
    fabric.task_execution_authority.revoke(ApplicationPrincipal.internal('user', ('orchestrators:chat',)),
        capsule_id='rocko', request_id='new-project-task')
    with pytest.raises(MediatedToolPermissionDenied, match='revoked'):
        authorize(workspace, call, origin=origin, root=None, previous=approval, reserve_run=False)


@pytest.mark.parametrize('use_followup', [False, True])
def test_project_worker_edits_tests_and_independent_reviewer_reads_real_copy(tmp_path, monkeypatch, use_followup):
    from agent_rocko.application_services import build_application_service_registry
    from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
    from agent_rocko.workspace_experiment_application_services import build_workspace_experiment_application_service_bindings
    from .test_orchestrator_fabric import _ModelRouteResolver, _route_execution_fabric
    from .test_task_workspace_authorization import Adapter, COMMAND, CONTENT, PROMPT
    from .test_workspace_commands import NativeFixture
    from .test_orchestration_workflow_runtime import _clear

    class ProjectAdapter(Adapter):
        experiment = None
        def execute(self, *args, **kwargs):
            if not self.requests:
                request = args[0]
                guidance = any('File-writing reply budget:' in m.content for m in request.messages)
                assert guidance == (self.role == 'worker')
            result = super().execute(*args, **kwargs)
            return replace(result, tool_calls=tuple(replace(call, arguments={
                **call.arguments, 'experiment_id':self.experiment}) for call in result.tool_calls))
    worker, reviewer = ProjectAdapter('worker'), ProjectAdapter('reviewer')
    budget = ResourceBudget(ResourceVector(6000, 4*1024**3, 32, 128*1024**2, 128*1024**2, {}),
        ResourceVector(500, 500_000_000, 4, 0, 0, {}), ResourceVector(0, 0, 0, 0, 0, {}))
    fabric, broker, _, _ = _route_execution_fabric(tmp_path,
        _ModelRouteResolver({'model-route:worker':worker, 'model-route:reviewer':reviewer}), budget=budget)
    controller = OrchestrationWorkflowController(fabric)
    runtime = BoundedWorkflowRuntime(controller)
    fabric.workspace_experiments = WorkspaceExperimentAuthority(tmp_path/'copies.sqlite3',
        workspace_root=fabric.source_root, artifact_store=ProductArtifactStore(tmp_path/'project-files'))
    native = NativeFixture(tmp_path)
    monkeypatch.setattr('agent_rocko.workspace_commands.sandbox_available', lambda _: True)
    services = build_application_service_registry((*build_orchestrator_application_service_bindings(fabric, workflow_runtime=runtime),
        *build_workspace_experiment_application_service_bindings(fabric.workspace_experiments, fabric=fabric, native_runner=native)))
    fabric.reconcile_capabilities(services, refresh_source=False)
    fabric.task_execution_authority.grant(ApplicationPrincipal.internal('user', ('orchestrators:chat',)),
        capsule_id='rocko', request_id='project-task', prompt=PROMPT, options={'mode':'full_auto','max_effects':8})
    event = seed(fabric, [('chat.user.message', PROMPT)], key='project-task')[-1]
    origin = dict(kind='user_message', stream_id=event.stream_id, event_id=event.event_id,
        event_hash=event.event_hash, capsule_id='rocko')
    with monkeypatch.context() as creation_lineage:
        creation_lineage.setattr('agent_rocko.workflow_delivery_origin.resolve_workflow_continuation',
            lambda *_a, **_k: {'origin':origin})
        context = ApplicationServiceContext('create-project', ApplicationPrincipal.internal('capsule/rocko', ('orchestrators:manage',)),
            operation_id='project-creation', mediated_workload_id='lead', mediated_lease_id='lease',
            mediated_fencing_token=1, coordination_action='create')
        from agent_rocko.api_contracts import load_api_examples
        from agent_rocko.task_workspace_authorization import validate_workspace_task
        published = next(e['payload'] for e in load_api_examples()['examples']
                         if e['id'] == 'orchestrator-new-coding-project')
        assert published['can_create_children'] and published['max_descendant_depth'] == 1
        assert {'orchestrators.read','orchestrators.manage','workspaces.read','workspaces.manage'} <= set(published['capability_ids'])
        validate_workspace_task({'experiment_id':'example-copy', **published['conversation']['project_task']})
        creation = {k:v for k,v in published.items() if k not in {'action','conversation','share_with_creator'}}
        creation.update(capsule_id='project-owner', name='Project', objective=PROMPT,
            command_id='create-project-owner', _initial_grantees=(('user','user'),('capsule','rocko')))
        created = create_conversation(fabric, creation=creation, conversation={'mode':'new_project','project_task':{
            'editable_paths':['pyproject.toml'], 'commands':[COMMAND], 'max_writes':2, 'max_runs':1}},
            principal_id='capsule/rocko', _task_context=context)
    if use_followup:
        fabric.task_execution_authority.grant(ApplicationPrincipal.internal('user', ('orchestrators:chat',)),
            capsule_id='rocko',request_id='fresh-project-followup',prompt=PROMPT,
            options={'mode':'full_auto','max_effects':3})
        event=seed(fabric,[('chat.user.message',PROMPT)],key='fresh-project-followup')[-1]
        origin=dict(kind='user_message',stream_id=event.stream_id,event_id=event.event_id,
            event_hash=event.event_hash,capsule_id='rocko')
    worker.experiment = reviewer.experiment = created['conversation']['workspace']['experiment_id']
    workloads=[]
    for role, phase, deps in [('worker','operation.workspace-edit.worker',[]),
                              ('reviewer','operation.repository-tool.reviewer',['edit'])]:
        fabric.create_capsule(capsule_id='project-'+role, parent_capsule_id='project-owner', capsule_kind=role,
            origin='delegated', name=role, objective=PROMPT, isolation_level='logical', project_ids=[],
            capability_ids=['workspaces.read','workspaces.manage'] if role=='worker' else ['workspaces.read'],
            can_create_children=False, max_descendant_depth=0, command_id='create-project-'+role,
            model_route_ref='model-route:'+role)
        workloads.append(dict(workload_id='edit' if role=='worker' else 'review', capsule_id='project-'+role,
            role=role, routing_phase=phase, prompt=PROMPT, depends_on=deps, max_output_tokens=2048))
    before = (fabric.source_root/'pyproject.toml').read_bytes()
    controller.create(workflow_id='new-project-work', owner_capsule_id='rocko', workloads=workloads,
        policy={'max_workers':1,'max_repair_rounds':0,'file_scopes':{'edit':['pyproject.toml']}},
        command_id='create-project-work', _continuation={'origin':origin})
    result = controller.run(workflow_id='new-project-work',run_id='run')
    assert result['status']=='accepted', result
    assert (fabric.capsule_workspace_root('project-owner')/'pyproject.toml').read_text()==CONTENT
    assert (fabric.source_root/'pyproject.toml').read_bytes()==before
    assert len(native.calls)==1 and len(worker.requests)==len(reviewer.requests)==4
    owner=fabric._chat_capsule('rocko')
    assert len(fabric.task_execution_authority._records(owner,'project-task'))==(1 if use_followup else 3)
    if use_followup:
        assert len(fabric.task_execution_authority._records(owner,'fresh-project-followup'))==3
    _clear(broker)
