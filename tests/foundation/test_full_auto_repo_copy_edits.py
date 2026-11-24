"""Source219: the "editing your repo copies" level under UNLOCK, across workflow creation and each real write and test."""
import pytest

from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.harness_settings import normalize_settings, defaults
from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.task_execution_authorization import _context_text
from .test_task_workspace_authorization import CONTENT, PROMPT, USER, run, setup_task
from .test_task_execution_authorization import task, grant  # noqa: F401
from .test_orchestration_workflow import _payload
from .test_orchestration_workflow_runtime import _clear

AT = 'agent_rocko.task_execution_authorization.FULL_AUTO_SWITCHES_AT_START'
ALL = frozenset({'folder_access', 'research', 'runtime_stops', 'workspace_edits', 'write_back', 'never_asks'})


def full_auto_workflow(env, monkeypatch, at_grant, at_run, *, revoke=False, scopes=('pyproject.toml',)):
    """A Full auto message on the copy's owner, with no workspace grant; then its two-stage workflow."""
    monkeypatch.setattr(AT, frozenset(at_grant))
    env.fabric.task_execution_authority.grant(USER, capsule_id='owner', request_id='auto', prompt=PROMPT,
                                              options={'mode': 'full_auto', 'max_effects': 8})
    if revoke:
        env.fabric.task_execution_authority.revoke(USER, capsule_id='owner', request_id='auto')
    event = env.fabric.event_store.append_command(command_id='auto-input', command={},
        stream_id=session_stream_id(env.owner.session), stream_kind='session', session=env.owner.session,
        operation_id=None, correlation_id='auto', events=(HarnessEventSpec('chat.user.message', {'content': PROMPT}),))[-1]
    origin = dict(kind='user_message', stream_id=event.stream_id, event_id=event.event_id,
                  event_hash=event.event_hash, capsule_id='owner')
    monkeypatch.setattr(AT, frozenset(at_run))
    workloads = [dict(workload_id='edit', capsule_id='worker', role='worker', routing_phase='operation.workspace-edit.worker',
                      prompt=PROMPT, depends_on=[], max_output_tokens=2048),
                 dict(workload_id='review', capsule_id='reviewer', role='reviewer',
                      routing_phase='operation.repository-tool.reviewer', prompt=PROMPT, depends_on=['edit'],
                      max_output_tokens=2048)]
    return env.controller.create(workflow_id='workspace-task', owner_capsule_id='owner', workloads=workloads,
        policy={'max_workers': 1, 'max_repair_rounds': 0,
                **({} if scopes is None else {'file_scopes': {'edit': list(scopes)}})},
        command_id='create-workflow', _continuation={'origin': origin})


@pytest.mark.parametrize('switches', [{'workspace_edits'}, ALL])
def test_with_the_level_on_workers_edit_and_test_the_repo_copy_without_a_workspace_grant(tmp_path, monkeypatch, switches):
    env = setup_task(tmp_path, monkeypatch, granted=False)
    source = (env.fabric.source_root / 'pyproject.toml').read_bytes()
    full_auto_workflow(env, monkeypatch, switches, switches)
    result = run(env)
    assert result['status'] == 'accepted', result
    assert (env.root / 'pyproject.toml').read_text() == CONTENT  # The copy changed,
    assert (env.fabric.source_root / 'pyproject.toml').read_bytes() == source  # the source didn't.
    assert len(env.native.calls) == 1
    reserved = [row for row in env.fabric.task_execution_authority._records(env.owner, 'auto')[1:]]
    assert sorted(row.payload['project_effect']['effect'] for row in reserved) == ['run', 'write']  # Shared cap.
    _clear(env.broker)


@pytest.mark.parametrize('at_grant,at_run', [(set(), set()),  # The default asks: no workflow.
    (set(), {'workspace_edits'}),  # Turned on after this message: its grant never recorded it.
    ({'workspace_edits'}, set()),  # Turned off and restarted: the stop is back.
    ({'write_back', 'folder_access'}, {'write_back', 'folder_access'})])  # Another level doesn't open it.
def test_without_the_level_the_copy_still_needs_its_workspace_grant(tmp_path, monkeypatch, at_grant, at_run):
    env = setup_task(tmp_path, monkeypatch, granted=False)
    original = (env.root / 'pyproject.toml').read_bytes()
    with pytest.raises(ValueError, match='no active workspace permission'):
        full_auto_workflow(env, monkeypatch, at_grant, at_run)
    assert (env.root / 'pyproject.toml').read_bytes() == original
    assert not env.worker.requests and not env.native.calls
    _clear(env.broker)


def test_the_worker_hears_its_permission_is_open(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch, granted=False)
    full_auto_workflow(env, monkeypatch, {'workspace_edits'}, {'workspace_edits'})
    assert run(env)['status'] == 'accepted'
    document = _payload(env.worker.requests[0])
    assert document['workspace_task']['open'] is True  # Its lists are narrowed to its file scope for display.
    _clear(env.broker)


def test_a_revoked_message_opens_nothing(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch, granted=False)
    with pytest.raises((ValueError, MediatedToolPermissionDenied)):
        full_auto_workflow(env, monkeypatch, {'workspace_edits'}, {'workspace_edits'}, revoke=True)
    assert not env.worker.requests
    _clear(env.broker)


def test_without_file_scopes_the_level_asks_for_them_not_for_a_grant(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch, granted=False)
    with pytest.raises(ValueError) as refused:
        full_auto_workflow(env, monkeypatch, {'workspace_edits'}, {'workspace_edits'}, scopes=None)
    assert '<each file it edits>' in str(refused.value) and 'tests only' not in str(refused.value)
    _clear(env.broker)


@pytest.mark.parametrize('recorded,accepted', [((), False), (('workspace_edits',), True)])
def test_a_repo_copy_reservation_is_valid_only_under_a_grant_with_the_level(task, monkeypatch, recorded, accepted):
    scenario, _, authority = task
    monkeypatch.setattr(AT, frozenset(recorded))
    grant(task)
    capsule = scenario.fabric._chat_capsule('rocko')
    reservation = {'invocation_sha256': 'a' * 64, 'project_effect': {'experiment_id': 'copy', 'effect': 'write'}}
    correlation = authority._correlation('rocko', 'requirements-user')
    scenario.fabric.event_store.append_command(command_id=correlation + '/forged', command=reservation,
        stream_id=session_stream_id(capsule.session), stream_kind='session', session=capsule.session,
        operation_id=None, correlation_id=correlation, events=(HarnessEventSpec('task.execution.effect_reserved', reservation),))
    if accepted:
        assert len(authority._records(capsule, 'requirements-user')) == 2
    else:
        with pytest.raises(MediatedToolPermissionDenied, match='reservation is malformed'):
            authority._records(capsule, 'requirements-user')


def test_the_level_is_a_saved_choice_and_named_in_the_context():
    saved = normalize_settings({**defaults(), 'full_auto_skip_stops': ['workspace_edits']})
    assert saved['full_auto_skip_stops'] == ['workspace_edits']
    text = _context_text(32, 77, switches={'workspace_edits'})
    assert 'workspace copy of the person' in text and 'unlocked' not in text
    assert 'repository copies' in _context_text(32, 77, switches=ALL)
    assert len(_context_text(128, 77, public_research=True, switches=ALL)) <= 13_000


def test_an_open_permission_with_empty_lists_keeps_the_edit_and_test_tools():
    from agent_rocko.workspace_task_tools import WORKSPACE_EFFECT_TOOLS, excluded_workspace_task_tools
    options = {'experiment_id': 'repo-copy-1', 'editable_paths': [], 'commands': [], 'max_writes': 4, 'max_runs': 2}
    kept = WORKSPACE_EFFECT_TOOLS - {'application.workspaces.delete_file'}
    assert not kept & excluded_workspace_task_tools({'options': options, 'open': True}, discovery_version=71)
    with pytest.raises(ValueError):  # Without open, empty lists are still refused.
        excluded_workspace_task_tools({'options': options}, discovery_version=71)
    spent = excluded_workspace_task_tools({'options': {**options, 'max_writes': 0, 'max_runs': 0}, 'open': True},
                                          discovery_version=71)
    assert kept <= spent  # Open lifts the lists, never the limits.
