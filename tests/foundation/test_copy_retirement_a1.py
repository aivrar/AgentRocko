"""A1 (2026-11-16): AR clears the project copy of a conversation unused past the setting, by itself, without archiving
the conversation; what was not written back is kept first (a patch, and the files a patch can't carry beside it).
Real stores in temp folders: the fabric, its event store and leases, the experiment authority and its real release
table, project_patch, the cleanup review and remove. The workflow runtime and the resource broker's lease list are
the only stand-ins (each test says so), plus one bad write in the read-back test (it says so)."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
from types import SimpleNamespace as NS

import pytest

from agent_rocko import workspace_copy_retirement as retire
from agent_rocko import workspace_materialization
from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.harness_settings import STATUS_ENV, HarnessSettingsStore, defaults, normalize_settings, startup_environment
from agent_rocko.workspace_experiments import WorkspaceExperimentConflict
from agent_rocko.workspace_materialization import _cleanup_marker, _root, _token, materialize_checkpoint
from agent_rocko.workspace_session_bindings import own_projects, project_agents
from .test_conversation_branches import invoke, request, seed
from .test_workspace_session_release import _fork_fixture

DAY = retire.DAY_NS


@pytest.fixture(autouse=True)
def _plain_settings(monkeypatch):
    monkeypatch.delenv(retire.PROJECT_COPY_DAYS_ENV, raising=False)
    monkeypatch.delenv(STATUS_ENV, raising=False)


def _project(tmp_path):
    fabric, registry, context, payload = _fork_fixture(tmp_path)
    payload.update(can_create_children=True, max_descendant_depth=1)
    invoke(registry, context, payload)
    # The fixture's workflow runtime is never started (AR starts it before serving, cli.py), so it can't say what it
    # owns; this AR has none, the fabric's own default. The workflow rules have their own tests below.
    fabric.task_execution_authority = None
    rows = []
    emit = fabric._emit

    def record(**row):
        rows.append(row)
        return emit(**row)

    fabric._emit = record
    return fabric, registry, context, rows


def _later(days=8):
    return time.time_ns() + days * DAY


def _released(fabric, owner='branch'):
    connection = fabric.workspace_experiments._connect()
    try:
        row = connection.execute('SELECT release_json FROM workspace_session_releases WHERE capsule_id=?',
                                 (owner,)).fetchone()
        return None if row is None else json.loads(row['release_json'])
    finally:
        connection.close()


def _copy_folder(fabric, experiment_id='project-copy'):
    return _root(fabric.workspace_experiments) / _token(experiment_id)


def _copy_there(fabric, experiment_id='project-copy'):
    return _copy_folder(fabric, experiment_id).exists()


def _area(fabric, owner='branch', experiment_id='project-copy'):
    return retire.kept_area(fabric.workspace_experiments, experiment_id, owner)


def _status(fabric, capsule_id='branch'):
    return next(c.status for c in fabric.agent_graph.snapshot().capsules if c.capsule_id == capsule_id)


def _words(fabric, capsule_id='branch'):
    with pytest.raises(WorkspaceExperimentConflict) as said:
        fabric.capsule_workspace_root(capsule_id)
    return str(said.value)


def _save_days(tmp_path, days, revision=0):
    HarnessSettingsStore(tmp_path).save({**defaults(), 'project_copy_days': days}, expected_revision=revision,
                                        command_id=f'days-{days}', actor_id='user')


def _event_rows(rows, kind):
    return [row for row in rows if row['event_type'] == 'workspace.copy_retirement.' + kind]


def _no_paths(rows, tmp_path, *names):
    said = json.dumps([row['details'] for row in rows if row['event_type'].startswith('workspace.copy_retirement')],
                      default=str)
    for text in (str(tmp_path), '.patch', 'pyproject', *names):
        assert text not in said, (text, said)


def _workflows(fabric, monkeypatch, owned):
    """Stand-in: the workflow runtime; `owned` maps a workflow to (its state, its owner)."""
    runtime = NS(owned_workflows=lambda: (True, {wid: state for wid, (state, _) in owned.items()}),
                 controller=NS(_journal=lambda wid: NS(activity_identity=lambda: {
                     'owner_capsule_id': owned[wid][1], 'terminal_status': None})))
    monkeypatch.setattr(fabric, 'task_execution_authority', NS(runtime=runtime), raising=False)
    return runtime


def _second_project(fabric, registry, context):
    authority = fabric.workspace_experiments
    checkpoint = authority.capture_checkpoint(['pyproject.toml'], created_by='user')
    materialize_checkpoint(authority, checkpoint['snapshot_id'], experiment_id='project-copy-2', created_by='user')
    invoke(registry, context, request('fork_experiment', child='branch2', source_capsule_id='rocko',
                                      experiment_id='project-copy-2'))
    seed(fabric, [('chat.user.message', 'still working here')], key='newer', capsule_id='branch')  # branch2: oldest.
    return checkpoint


def test_an_unused_copy_with_no_changes_is_cleared_and_its_conversation_stays(tmp_path):
    fabric, _, _, rows = _project(tmp_path)
    before = _status(fabric)
    assert retire.retire_idle_copies(fabric)['in_use'] == 1 and _copy_there(fabric)  # Used just now.
    result = retire.retire_idle_copies(fabric, now_ns=_later())
    assert result['retired'] == 1 and result['freed_bytes'] > 0 and not _copy_there(fabric)
    record = _released(fabric)
    assert record['reason'] == retire.REASON and record['idle_days'] == 7 and record['patch_sha256'] is None
    assert record['nothing_beyond_checkpoint'] is True
    assert _status(fabric) == before != 'archived'  # Not archived: the conversation keeps its place.
    said = _words(fabric)
    assert 'cleared after 7 days without use' in said and 'nothing was lost' in said and 'start a new project' in said
    retired = _event_rows(rows, 'retired')
    assert len(retired) == 1 and retired[0]['details']['patch_kept'] is False
    assert retired[0]['details']['capsule_id'] == 'branch'
    _no_paths(rows, tmp_path)


def test_changes_not_written_back_are_kept_as_a_patch_where_job_patches_are_kept(tmp_path):
    fabric, _, _, rows = _project(tmp_path)
    root = fabric.capsule_workspace_root('branch')
    (root / 'pyproject.toml').write_bytes((root / 'pyproject.toml').read_bytes() + b'# edited in the copy\n')
    (root / 'notes.txt').write_text('a new file the person made\n', encoding='utf-8')
    assert retire.retire_idle_copies(fabric, now_ns=_later())['retired'] == 1
    kept = retire.kept_patch_path(fabric.workspace_experiments, 'project-copy', 'branch')
    assert kept.parent.parent.parent.name == 'cli-jobs' and (kept.parent / 'names.json').is_file()
    patch = kept.read_text(encoding='utf-8')
    assert '+# edited in the copy' in patch and '+a new file the person made' in patch
    assert _released(fabric)['patch_files'] == 2 and not _copy_there(fabric)
    said = _words(fabric)
    assert 'Kept: its changes as a patch' in said and retire.PATCH_NAME in said and 'git apply' in said
    assert 'nothing was lost' not in said and 'Not kept' not in said
    retired = _event_rows(rows, 'retired')[0]
    assert retired['details']['patch_kept'] is True and retired['details']['patch_files'] == 2
    _no_paths(rows, tmp_path, 'notes')


def test_a_patch_that_cannot_be_made_keeps_the_copy(tmp_path):
    fabric, _, _, rows = _project(tmp_path)
    root = fabric.capsule_workspace_root('branch')
    blocker = _copy_folder(fabric) / (workspace_materialization.PATCH_FILE + '.tmp')
    (root / 'notes.txt').write_text('changed\n', encoding='utf-8')
    blocker.mkdir()  # The patch maker can't write its file: a real failure.
    result = retire.retire_idle_copies(fabric, now_ns=_later())
    assert result['retired'] == 0 and result['kept'] == 1 and _copy_there(fabric) and _released(fabric) is None
    assert _event_rows(rows, 'kept')[-1]['details']['reason'] == 'patch_failed:IsADirectoryError'
    assert fabric.capsule_workspace_root('branch') == root  # Still the conversation's copy.


def test_q1_files_the_patch_cannot_carry_are_saved_beside_it_proved_and_then_the_copy_goes(tmp_path):
    fabric, _, _, rows = _project(tmp_path)
    root = fabric.capsule_workspace_root('branch')
    (root / 'art').mkdir()
    picture = b'\x00\xff\x00binary picture'
    (root / 'art' / 'picture.bin').write_bytes(picture)  # Binary: the patch leaves it out.
    (root / 'notes.txt').write_text('text the patch carries\n', encoding='utf-8')
    blocker = _area(fabric) / retire.FILES_NAME / 'art' / '.picture.bin.ar-saving'
    blocker.mkdir(parents=True)  # Saving the file fails: a real failure.
    result = retire.retire_idle_copies(fabric, now_ns=_later())
    assert result['retired'] == 0 and _copy_there(fabric) and _released(fabric) is None
    kept = _event_rows(rows, 'kept')
    assert len(kept) == 1 and kept[0]['details']['reason'] == 'files_not_saved:IsADirectoryError'
    blocker.rmdir()
    assert retire.retire_idle_copies(fabric, now_ns=_later())['retired'] == 1 and not _copy_there(fabric)
    saved = _area(fabric) / retire.FILES_NAME / 'art' / 'picture.bin'
    assert saved.read_bytes() == picture and (os.name == 'nt' or saved.stat().st_mode & 0o777 == 0o600)
    manifest = (_area(fabric) / retire.MANIFEST_NAME).read_bytes()
    assert json.loads(manifest)['files'] == [['art/picture.bin', len(picture), hashlib.sha256(picture).hexdigest()]]
    record = _released(fabric)
    assert record['files_saved'] == 1 and record['files_bytes'] == len(picture)
    assert record['files_sha256'] == hashlib.sha256(manifest).hexdigest() and 'picture' not in json.dumps(record)
    said = _words(fabric)
    assert '1 changed or new files the patch can\'t hold' in said and retire.FILES_NAME in said
    _no_paths(rows, tmp_path, 'picture', 'art/')


def test_fix1_the_words_say_what_was_not_kept_and_nothing_lost_only_when_nothing_was_there(tmp_path):
    fabric, _, _, rows = _project(tmp_path)
    root = fabric.capsule_workspace_root('branch')
    (root / 'node_modules' / 'left-pad').mkdir(parents=True)
    (root / 'node_modules' / 'left-pad' / 'index.js').write_text('module.exports = 1\n', encoding='utf-8')
    os.symlink('pyproject.toml', root / 'shortcut')
    assert retire.retire_idle_copies(fabric, now_ns=_later())['retired'] == 1
    record = _released(fabric)
    assert record['nothing_beyond_checkpoint'] is False and record['skipped_folders'] == 1 and record['links'] == 1
    said = _words(fabric)
    assert 'nothing was lost' not in said and 'Not kept:' in said
    assert '1 package or cache folders' in said and '1 links (shortcut)' in said
    _no_paths(rows, tmp_path, 'shortcut', 'left-pad')


def test_fix2_what_was_kept_is_read_back_before_the_release_and_before_every_remove(tmp_path, monkeypatch):
    fabric, _, _, rows = _project(tmp_path)
    root = fabric.capsule_workspace_root('branch')
    (root / 'notes.txt').write_text('a change to keep\n', encoding='utf-8')
    write = retire._write_new

    def bad_disk(target, chunks):  # Stand-in: a write that lands different from what was written.
        made = write(target, chunks)
        with open(target, 'ab') as stream:
            stream.write(b'!')
        return made

    monkeypatch.setattr(retire, '_write_new', bad_disk)
    assert retire.retire_idle_copies(fabric, now_ns=_later())['retired'] == 0
    assert _released(fabric) is None and _copy_there(fabric)
    assert _event_rows(rows, 'kept')[-1]['details']['reason'] == 'kept_patch_differs'
    monkeypatch.setattr(retire, '_write_new', write)
    record = retire.retire_copy(fabric, 'project-copy', days=7, now_ns=_later())  # Released; stopped before remove.
    kept = retire.kept_patch_path(fabric.workspace_experiments, 'project-copy', 'branch')
    good = kept.read_bytes()
    kept.write_bytes(good + b'changed afterwards\n')
    assert retire.retire_idle_copies(fabric)['failed'] == 1 and _copy_there(fabric)  # Not removed.
    assert _event_rows(rows, 'not_removed')[-1]['details']['reason'] == 'kept_patch_differs'
    kept.unlink()
    assert retire.retire_idle_copies(fabric)['failed'] == 1 and _copy_there(fabric)
    kept.write_bytes(good)
    assert retire.retire_idle_copies(fabric)['finished'] == 1 and not _copy_there(fabric)
    assert record['patch_sha256'] == hashlib.sha256(good).hexdigest()


def test_fix3_a_workflow_started_during_a_long_pass_holds_its_copy(tmp_path, monkeypatch):
    fabric, registry, context, _ = _project(tmp_path)
    _second_project(fabric, registry, context)
    owned = {}
    _workflows(fabric, monkeypatch, owned)
    waited = []

    def wait():  # Between copies: a workflow of the newer project starts while the pass works on the older one.
        waited.append(1)
        if len(waited) == 2:
            owned['wf-new'] = ('working', 'branch')

    result = retire.retire_idle_copies(fabric, now_ns=_later(), wait=wait)
    assert result['retired'] == 1 and result['kept_reasons'] == {'workflow_open': 1}
    assert not _copy_there(fabric, 'project-copy-2') and _copy_there(fabric) and _released(fabric) is None


def test_fix4_a_cleared_project_stays_listed_and_is_marked_so_no_new_task_goes_to_it(tmp_path):
    fabric, _, _, _ = _project(tmp_path)
    connection = fabric.workspace_experiments._connect()
    try:
        principal = connection.execute('SELECT created_by FROM workspace_session_bindings WHERE capsule_id=?',
                                       ('branch',)).fetchone()['created_by']
    finally:
        connection.close()
    listed = own_projects(fabric, principal_id=principal)
    assert 'copy_cleared' not in listed['projects'][0] and 'copy_cleared' not in listed['use']
    assert 'copy_cleared' not in project_agents(fabric, 'project-copy', principal_id=principal)
    assert retire.retire_idle_copies(fabric, now_ns=_later())['retired'] == 1
    listed = own_projects(fabric, principal_id=principal)
    assert [row['experiment_id'] for row in listed['projects']] == ['project-copy']  # Still listed by name.
    assert listed['projects'][0]['copy_cleared'] == {'after_days': 7} and 'starts a new project' in listed['use']
    team = project_agents(fabric, 'project-copy', principal_id=principal)
    assert team['copy_cleared'] == {'after_days': 7} and 'starts a new project from the same folder' in team['use']


def test_a_running_tree_one_holding_a_lease_or_with_an_open_workflow_is_never_cleared(tmp_path, monkeypatch):
    fabric, _, _, _ = _project(tmp_path)
    later = _later()
    fabric.create_capsule(capsule_id='child', parent_capsule_id='branch', capsule_kind='worker', origin='delegated',
                          name='Child', objective='Work in the copy', isolation_level='logical', project_ids=[],
                          capability_ids=['history.read'], can_create_children=False, max_descendant_depth=0,
                          command_id='child-create')
    with fabric.event_store.acquire_execution_lease(session_stream_id(fabric._capsule_session('child'))):
        assert retire.retire_idle_copies(fabric, now_ns=later)['kept'] == 1  # A chat turn of the child runs.
    assert _released(fabric) is None and _copy_there(fabric)
    original = fabric.resource_broker.active_leases  # Stand-in: the broker's lease list.
    lease = NS(receipt=NS(request=NS(owner_instance_id='child')))
    monkeypatch.setattr(fabric.resource_broker, 'active_leases', lambda: (lease,))
    assert retire.retire_idle_copies(fabric, now_ns=later)['kept'] == 1 and _released(fabric) is None
    monkeypatch.setattr(fabric.resource_broker, 'active_leases', original)
    owned = {'wf-1': ('working', 'branch')}  # Stand-in: the workflow runtime, one workflow of the tree waiting.
    runtime = _workflows(fabric, monkeypatch, owned)
    assert retire.retire_idle_copies(fabric, now_ns=later)['kept'] == 1 and _released(fabric) is None
    runtime.owned_workflows = lambda: (False, {})  # The runtime can't say: nothing is cleared.
    assert retire.retire_idle_copies(fabric, now_ns=later)['retired'] == 0 and _released(fabric) is None
    runtime.owned_workflows = lambda: (True, {})
    assert retire.retire_idle_copies(fabric, now_ns=later)['retired'] == 1 and _released(fabric)['conversation_count'] == 2


def test_the_newest_message_anywhere_in_the_tree_is_its_last_use(tmp_path):
    fabric, _, _, _ = _project(tmp_path)
    from agent_rocko.workspace_session_release import _descendants
    tree = _descendants(fabric, 'branch')
    created = max(max(c.created_at_ns, c.updated_at_ns) for c in tree)
    assert retire.last_use_ns(fabric, tree) >= created
    seed(fabric, [('chat.user.message', 'one more question')], key='later', capsule_id='branch')
    said = fabric.event_store.read_stream_events_by_type(session_stream_id(fabric._capsule_session('branch')),
                                                         'chat.user.message', limit=1, newest=True)[-1]
    assert retire.last_use_ns(fabric, _descendants(fabric, 'branch')) == said.occurred_at_ns > created
    assert retire.idle_ns(1) >= 24 * 3600 * 10**9  # Never sooner than a chat approval can wait.


def test_the_setting_days_with_0_never_and_old_settings_unchanged(tmp_path):
    fabric, _, _, _ = _project(tmp_path)
    _save_days(tmp_path, 0)
    assert retire.retire_idle_copies(fabric, now_ns=_later(400))['retired'] == 0 and _copy_there(fabric)
    _save_days(tmp_path, 30, revision=1)
    assert retire.retire_idle_copies(fabric, now_ns=_later())['in_use'] == 1
    assert retire.retire_idle_copies(fabric, now_ns=_later(31))['retired'] == 1
    assert normalize_settings({**defaults(), 'project_copy_days': 0})['project_copy_days'] == 0
    for bad in (-1, 366, '7', True):
        with pytest.raises(ValueError):
            normalize_settings({**defaults(), 'project_copy_days': bad})
    exported = startup_environment({'revision': 1, 'sha256': 'x',
                                    'settings': normalize_settings({**defaults(), 'project_copy_days': 3})}, {})
    assert exported[retire.PROJECT_COPY_DAYS_ENV] == '3'
    assert retire.PROJECT_COPY_DAYS_ENV not in startup_environment(
        {'revision': 1, 'sha256': 'x', 'settings': defaults()}, {})


def test_at_the_limit_the_oldest_unused_copy_is_cleared_and_the_creation_goes_on(tmp_path, monkeypatch):
    fabric, registry, context, rows = _project(tmp_path)
    authority = fabric.workspace_experiments
    checkpoint = _second_project(fabric, registry, context)
    monkeypatch.setattr(workspace_materialization, 'MAX_EXPERIMENTS', 2)
    with pytest.raises(WorkspaceExperimentConflict, match='limit reached'):
        materialize_checkpoint(authority, checkpoint['snapshot_id'], experiment_id='third', created_by='user')
    later = _later()
    authority.make_room = lambda cancel_check=None: retire.make_room(fabric, cancel_check=cancel_check, now_ns=later)
    made = materialize_checkpoint(authority, checkpoint['snapshot_id'], experiment_id='third', created_by='user')
    assert made['experiment_id'] == 'third'
    assert not _copy_there(fabric, 'project-copy-2') and _copy_there(fabric, 'project-copy')  # Only the oldest.
    assert _released(fabric, 'branch2')['reason'] == retire.REASON and _released(fabric) is None
    _no_paths(rows, tmp_path)


def test_a_remove_cut_short_is_finished_by_the_next_pass(tmp_path):
    fabric, _, _, _ = _project(tmp_path)
    record = retire.retire_copy(fabric, 'project-copy', days=7, now_ns=_later())
    assert record['reason'] == retire.REASON and _copy_there(fabric)  # Released; AR stopped before the remove.
    result = retire.retire_idle_copies(fabric)
    assert result['finished'] == 1 and not _copy_there(fabric)


def test_fix5_a_remove_cut_after_its_folder_went_is_finished_even_with_the_setting_at_0(tmp_path):
    fabric, _, _, _ = _project(tmp_path)
    retire.retire_copy(fabric, 'project-copy', days=7, now_ns=_later())
    target = _copy_folder(fabric)
    marker = _cleanup_marker(target)
    for child in target.iterdir():  # The remove's own steps (remove_experiment), cut just before the marker goes.
        if child.name != 'receipt.json':
            shutil.rmtree(child) if child.is_dir() else child.unlink()
    (target / 'receipt.json').rename(marker)
    target.rmdir()
    with pytest.raises(WorkspaceExperimentConflict, match='removal is pending'):
        workspace_materialization.read_experiment(fabric.workspace_experiments, 'project-copy')
    _save_days(tmp_path, 0)  # 0 stops new clearing only.
    result = retire.retire_idle_copies(fabric)
    assert result['finished'] == 1 and not os.path.lexists(marker) and not _copy_there(fabric)


def test_fix7_a_stop_ends_the_pass_at_a_safe_point_and_the_next_pass_finishes_the_remove(tmp_path, monkeypatch):
    fabric, _, _, rows = _project(tmp_path)
    monkeypatch.setattr(retire, 'idle_ns', lambda days: 0)  # Stand-in: the copy counts as unused, so the pass waits.
    working = threading.Event()
    working.set()
    fabric._work_running = working.is_set  # Other work runs: the pass waits.
    participant = retire.start_copy_retirement(fabric)
    assert participant.participant_id == 'project-copy-retirement' and callable(fabric.workspace_experiments.make_room)
    stopped = []
    stopper = threading.Thread(target=lambda: stopped.append(participant.stop()), daemon=True)
    stopper.start()
    stopper.join(10)
    working.clear()  # Lets a broken stop end, so the test fails rather than hangs.
    assert stopped == [{'project_copy_retirement_stopped': True}] and not participant._thread.is_alive()
    assert _released(fabric) is None and _copy_there(fabric) and not _event_rows(rows, 'pass_failed')
    # A stop right after the release row: the copy stays released with its folder; the next pass removes it.
    with pytest.raises(retire.WorkspaceExperimentCancellationError):
        retire.retire_idle_copies(fabric, now_ns=_later(), cancel_check=lambda: _released(fabric) is not None)
    assert _released(fabric) is not None and _copy_there(fabric)
    assert retire.retire_idle_copies(fabric)['finished'] == 1 and not _copy_there(fabric)


def test_start_runs_one_pass_in_the_background(tmp_path):
    fabric, _, _, rows = _project(tmp_path)
    participant = retire.start_copy_retirement(fabric)
    deadline = time.monotonic() + 30
    while not _event_rows(rows, 'pass'):
        assert time.monotonic() < deadline, rows
        time.sleep(0.05)
    assert participant.stop() == {'project_copy_retirement_stopped': True}
    assert _copy_there(fabric)  # Used just now: kept.
