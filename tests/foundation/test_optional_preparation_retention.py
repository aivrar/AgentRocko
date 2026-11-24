from agent_rocko.native_component_usage import claim_native_runtime_use,release_native_runtime_use
from agent_rocko.optional_preparation_retention import collect_uninstalled
from .test_optional_native_releases import service
from .test_optional_release_scopes import install_scope


def prepare(tmp_path):
    releases,_,values=service(tmp_path)
    reviewed=releases.review(owner_id='user',operation_id='cache-review',component_id=values[0]['component_id'])
    scope=releases.scopes.prepare(values[0],values[1])
    archive=tmp_path/'original.tar.gz';archive.write_bytes(values[2])
    releases.scopes.retain_native_artifact(scope,archive)
    releases.retain_prepared(reviewed['review_reference'],scope,owner_id='user')
    return releases,scope,reviewed,values


def test_referenced_preparation_retained_then_uninstalled_orphan_removed(tmp_path):
    releases,scope,reviewed,_=prepare(tmp_path)
    assert collect_uninstalled(releases)==[]
    path=releases.scopes.read(scope)[1]
    releases.remove_review(reviewed['review_reference'],owner_id='user')
    assert collect_uninstalled(releases)==[scope]
    assert not path.exists()


def test_installed_unselected_runtime_is_preserved_when_review_removed(tmp_path):
    releases,scope,reviewed,values=prepare(tmp_path)
    assert install_scope(tmp_path/'installation',releases.scopes,*values)==scope
    releases.remove_review(reviewed['review_reference'],owner_id='user')
    assert collect_uninstalled(releases)==[]
    assert releases.scopes.read(scope)[1].exists()


def test_uncertain_runtime_claim_preserves_orphan_until_exact_cleanup(tmp_path):
    releases,scope,reviewed,values=prepare(tmp_path)
    directory=releases.scopes.read(scope)[1]
    claim=dict(claim_id='use-'+'a'*32,component_id=values[0]['component_id'],install_root=str(directory/'runtime'),
        configuration_sha256='b'*64,runtime_identity_sha256='c'*64)
    claim_native_runtime_use(claim,lambda:claim['runtime_identity_sha256'])
    releases.remove_review(reviewed['review_reference'],owner_id='user')
    assert collect_uninstalled(releases)==[]
    release_native_runtime_use(claim)
    assert collect_uninstalled(releases)==[scope]


def test_references_beyond_the_first_store_page_still_protect_a_scope(tmp_path):
    from agent_rocko.job_document_store import MAX_JOB_DOCUMENT_ENUMERATION_PAGE
    releases,scope,reviewed,_=prepare(tmp_path)
    releases.remove_review(reviewed['review_reference'],owner_id='user')
    for index in range(MAX_JOB_DOCUMENT_ENUMERATION_PAGE):
        releases.store.create(f'cache-ref-{index:04}',{'scope_id':'d'*64},
            document_schema='components.prepared-optional-release',document_schema_version=1,command_id=f'cache-{index}')
    releases.store.create('z-final-reference',{'scope_id':scope},document_schema='components.prepared-optional-release',
        document_schema_version=1,command_id='retain-final')
    assert collect_uninstalled(releases)==[]
    assert releases.scopes.read(scope)[1].exists()


# --- Source350 (baby step 8): releases an engine's selection has moved past ------------------------------------------
# Every release here is a real stand-in release folder under the test's own tmp state root, installed by the ordinary
# installer; nothing reads or writes the live releases root.

import threading
from types import SimpleNamespace

import pytest

from agent_rocko.component_transaction import component_execution_lock
from agent_rocko.job_document_store import JobDocumentConflict
from agent_rocko.optional_preparation_retention import collect_superseded
from agent_rocko.runtime_update_jobs import RuntimeUpdateJobs
from .test_optional_release_scopes import release_fixture
from .test_runtime_update_controls import finish


def two_releases(tmp_path):
    """The engine selected `old`, then moved to `new`: revision 2, `old` installed and superseded."""
    releases, _, values = service(tmp_path)
    scopes, engine = releases.scopes, values[0]['component_id']
    old = install_scope(tmp_path / 'install-old', scopes, *values)
    scopes.activate(old, expected_revision=0)
    new = install_scope(tmp_path / 'install-new', scopes, *release_fixture(revision='c' * 40))
    scopes.activate(new, expected_revision=1)
    two_releases.values = values
    return releases, engine, old, new


class Log:
    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)


def no_path(row):
    return not any(isinstance(value, str) and ('/' in value or '\\' in value) for value in row.values())


def test_a_release_the_selection_moved_past_is_removed_and_the_selected_one_stays(tmp_path):
    releases, engine, old, new = two_releases(tmp_path)
    logged = []
    rows = collect_superseded(releases, log=logged.append)
    assert [(row['engine'], row['release'], row['outcome']) for row in rows] == [(engine, old[:8], 'removed')]
    assert rows[0]['bytes'] > 0 and set(rows[0]) == {'engine', 'release', 'outcome', 'bytes'} and logged == rows
    assert no_path(rows[0])
    assert not (releases.scopes.root / old).exists()
    assert releases.scopes.selected(engine)['scope_id'] == new
    assert releases.scopes.authority(new).observe()['components'][engine]['status'] == 'installed'
    assert not any(path.name.startswith('.superseded-removing-') for path in releases.scopes.root.iterdir())
    assert collect_superseded(releases) == [], 'nothing left to remove'


def test_the_newest_superseded_copies_are_kept_as_the_setting_says(tmp_path):
    releases, engine, old, middle = two_releases(tmp_path)
    newest = install_scope(tmp_path / 'install-newest', releases.scopes, *release_fixture(revision='d' * 40))
    releases.scopes.activate(newest, expected_revision=2)
    rows = collect_superseded(releases, keep=1)
    assert [(row['release'], row['outcome']) for row in rows] == [(old[:8], 'removed')]
    assert (releases.scopes.root / middle).exists() and not (releases.scopes.root / old).exists()
    for wrong in (-1, 17, True, '1'):
        with pytest.raises(ValueError):
            collect_superseded(releases, keep=wrong)


def test_no_selection_or_a_cleared_selection_removes_nothing(tmp_path):
    releases, _, values = service(tmp_path)
    scopes, engine = releases.scopes, values[0]['component_id']
    scope = install_scope(tmp_path / 'install', scopes, *values)
    assert collect_superseded(releases) == [] and scopes.read(scope)[1].exists()  # Never selected.
    scopes.activate(scope, expected_revision=0)
    other = install_scope(tmp_path / 'install-other', scopes, *release_fixture(revision='c' * 40))
    row = scopes.store.load('selected-' + engine)
    scopes.store.save('selected-' + engine, {'scope_id': None, 'component_id': engine, 'selected_at_ns': 2**62},
                      expected_revision=row.revision, command_id='clear-for-test')  # As release_native leaves it.
    assert collect_superseded(releases) == []
    assert scopes.read(scope)[1].exists() and scopes.read(other)[1].exists()


def test_a_release_a_current_review_can_still_switch_on_stays_until_that_review_goes(tmp_path):
    releases, engine, old, new = two_releases(tmp_path)
    waiting = install_scope(tmp_path / 'install-waiting', releases.scopes, *release_fixture(revision='e' * 40))
    review = releases.review(owner_id='user', operation_id='switch-back', component_id=engine)
    assert review['selected_revision'] == 2
    archive = tmp_path / 'again.tar.gz'
    archive.write_bytes(two_releases.values[2])
    releases.scopes.retain_native_artifact(old, archive)
    releases.retain_prepared(review['review_reference'], old, owner_id='user')
    rows = collect_superseded(releases)
    assert [row['release'] for row in rows] == [waiting[:8]], 'no review can switch the unreviewed one on'
    assert releases.scopes.read(old)[1].exists(), 'a review at the current revision can still switch it on'
    releases.remove_review(review['review_reference'], owner_id='user')
    assert [row['release'] for row in collect_superseded(releases)] == [old[:8]]


@pytest.mark.parametrize('fence', ['in_use', 'busy', 'maintenance'])
def test_each_fence_keeps_the_release_with_its_reason_and_the_next_sweep_removes_it(tmp_path, fence):
    releases, engine, old, new = two_releases(tmp_path)
    runtime = releases.scopes.read(old)[1] / 'runtime'
    if fence == 'in_use':
        claim = dict(claim_id='use-' + 'a' * 32, component_id=engine, install_root=str(runtime),
                     configuration_sha256='b' * 64, runtime_identity_sha256='c' * 64)
        claim_native_runtime_use(claim, lambda: claim['runtime_identity_sha256'])
        rows = collect_superseded(releases)
        release_native_runtime_use(claim)
    elif fence == 'busy':
        with component_execution_lock(runtime / '.component-runtime-use' / engine, blocking=False):
            rows = collect_superseded(releases)
    else:
        pending = runtime / '.component-transactions/unfinished/components' / engine
        pending.mkdir(parents=True)
        rows = collect_superseded(releases)
    assert rows == [{'engine': engine, 'release': old[:8], 'outcome': 'kept', 'reason': fence}]
    assert releases.scopes.read(old)[1].exists()
    if fence == 'maintenance':
        pending.rmdir()
    assert [row['outcome'] for row in collect_superseded(releases)] == ['removed']


def test_a_removal_a_stop_cut_short_is_finished_by_the_next_sweep(tmp_path):
    releases, engine, old, new = two_releases(tmp_path)
    leftover = releases.scopes.root / ('.superseded-removing-' + old)
    releases.scopes.read(old)[1].rename(leftover)
    rows = collect_superseded(releases)
    assert [(row['release'], row['outcome'], row['finishing']) for row in rows] == [(old[:8], 'removed', True)]
    assert not leftover.exists() and releases.scopes.selected(engine)['scope_id'] == new


def test_old_records_of_a_removed_release_read_cleanly_and_an_old_review_cannot_bring_it_back(tmp_path):
    releases, _, values = service(tmp_path)
    scopes, engine = releases.scopes, values[0]['component_id']
    review = releases.review(owner_id='user', operation_id='first', component_id=engine)
    reference = review['review_reference']
    old = scopes.prepare(values[0], values[1])
    archive = tmp_path / 'original.tar.gz'
    archive.write_bytes(values[2])
    scopes.retain_native_artifact(old, archive)
    releases.retain_prepared(reference, old, owner_id='user')
    assert install_scope(tmp_path / 'install-old', scopes, *values) == old
    scopes.activate(old, expected_revision=0)
    jobs = RuntimeUpdateJobs(tmp_path / 'runtime-jobs', inventory=None, cli_updates=None,
        native_manager=SimpleNamespace(install_root=tmp_path / 'base'),
        native_runner=lambda *args: {'components': [{'component_id': engine, 'update_phase': 'failed'}]},
        latest_releases=releases)
    try:
        job = jobs.submit('native_install', owner_id='user', operation_id='old-request', component_id=engine,
                          reviewed_bundle=releases.bundle(review), confirmed=True)
        terminal = finish(jobs, job['job_id'])
        new = install_scope(tmp_path / 'install-new', scopes, *release_fixture(revision='c' * 40))
        scopes.activate(new, expected_revision=1)
        assert [row['release'] for row in collect_superseded(releases)] == [old[:8]]
        # The page's request list and its record read from the stored rows alone.
        assert jobs.status(job['job_id'])['state'] == 'failed'
        assert [row['job_id'] for row in jobs.list()['jobs']] == [job['job_id']]
        assert releases.read(reference, owner_id='user')['selection_revision'] == 0
        assert releases.prepared_for_cleanup(reference, owner_id='user') is None
        with pytest.raises(JobDocumentConflict, match='removed after a newer one was selected'):
            releases.prepared(reference, owner_id='user')
        with pytest.raises(JobDocumentConflict, match='request a fresh release review'):
            releases.check_install(reference, owner_id='user')
        # The revision fence (optional_release_scopes.selection_revision): even the same release prepared and
        # installed again can't be switched on from the old review's revision.
        assert install_scope(tmp_path / 'install-again', scopes, *values) == old
        with pytest.raises(JobDocumentConflict):
            scopes.activate(old, expected_revision=review['selected_revision'])
        assert scopes.selected(engine)['scope_id'] == new
        # The Remove request record button still works, and its sweep (own thread, F8) clears the release that came
        # back.
        before = set(threading.enumerate())
        result = jobs.remove(job['job_id'], owner_id='user', revision=terminal['revision'])
        for thread in set(threading.enumerate()) - before:
            if thread.name == 'ar-superseded-releases':
                thread.join(10)
        assert result['removed'] and not (scopes.root / old).exists()
        with pytest.raises(KeyError):
            releases.read(reference, owner_id='user')
    finally:
        jobs.stop()


def test_an_update_that_switches_the_engine_removes_its_prior_release_and_logs_it(tmp_path, monkeypatch):
    monkeypatch.delenv('AR_OLD_ENGINE_COPIES', raising=False)
    releases, _, values = service(tmp_path)
    scopes, engine = releases.scopes, values[0]['component_id']
    old = install_scope(tmp_path / 'install-old', scopes, *values)
    scopes.activate(old, expected_revision=0)
    new = install_scope(tmp_path / 'install-new', scopes, *release_fixture(revision='c' * 40))
    review = releases.review(owner_id='user', operation_id='update', component_id=engine)

    def runner(*_):  # As the install child does: verify, then switch the selection.
        scopes.activate(new, expected_revision=review['selected_revision'])
        return {'components': [{'component_id': engine, 'update_phase': 'updated'}]}

    jobs = RuntimeUpdateJobs(tmp_path / 'runtime-jobs', inventory=None, cli_updates=None,
        native_manager=SimpleNamespace(install_root=tmp_path / 'base'), native_runner=runner,
        latest_releases=releases)
    jobs.operation_log = Log()
    try:
        job = jobs.submit('native_install', owner_id='user', operation_id='update', component_id=engine,
                          reviewed_bundle=releases.bundle(review), confirmed=True)
        assert finish(jobs, job['job_id'])['state'] == 'completed'
        assert not (scopes.root / old).exists() and scopes.selected(engine)['scope_id'] == new
        [row] = jobs.operation_log.rows
        assert row['event_type'] == 'components.superseded_release.removed' and row['outcome'] == 'removed'
        assert set(row['details']) == {'engine', 'release', 'bytes'} and row['details']['release'] == old[:8]
        assert no_path(row['details'])
    finally:
        jobs.stop()


def test_the_start_up_sweep_waits_for_a_running_update_and_then_runs(tmp_path, monkeypatch):
    monkeypatch.setenv('AR_OLD_ENGINE_COPIES', '0')
    releases, engine, old, new = two_releases(tmp_path)
    gate = threading.Event()

    def runner(*_):
        gate.wait(10)
        return {'components': [{'component_id': engine, 'update_phase': 'failed'}]}

    jobs = RuntimeUpdateJobs(tmp_path / 'runtime-jobs', inventory=SimpleNamespace(start=lambda: None), cli_updates=None,
        native_manager=SimpleNamespace(install_root=tmp_path / 'base'), native_runner=runner,
        latest_releases=releases)
    try:
        review = releases.review(owner_id='user', operation_id='busy', component_id=engine)
        job = jobs.submit('native_install', owner_id='user', operation_id='busy', component_id=engine,
                          reviewed_bundle=releases.bundle(review), confirmed=True)
        housekeeping_done = threading.Event()
        housekeeping = threading.Thread(target=housekeeping_done.wait, args=(10,))
        housekeeping.start()
        before = set(threading.enumerate())
        jobs.start(after=housekeeping)  # Its sweep waits for AR to serve, then for the start-up reads.
        [sweeper] = [thread for thread in set(threading.enumerate()) - before if thread.name == 'ar-superseded-releases']
        housekeeping_done.set()
        sweeper.join(0.5)
        assert sweeper.is_alive() and (releases.scopes.root / old).exists(), 'AR does not serve yet: nothing runs'
        jobs.serving()
        sweeper.join(10)
        assert jobs._sweep_pending and (releases.scopes.root / old).exists(), 'an update is running: it waits'
        gate.set()
        finish(jobs, job['job_id'])
        assert not jobs._sweep_pending and not (releases.scopes.root / old).exists()
    finally:
        gate.set()
        jobs.stop()


def test_a_start_up_sweep_still_waiting_for_ar_to_serve_ends_at_stop_and_removes_nothing(tmp_path):
    releases, engine, old, new = two_releases(tmp_path)
    jobs = RuntimeUpdateJobs(tmp_path / 'runtime-jobs', inventory=SimpleNamespace(start=lambda: None, stop=lambda: None),
        cli_updates=None, latest_releases=releases)
    before = set(threading.enumerate())
    jobs.start()
    [sweeper] = [thread for thread in set(threading.enumerate()) - before if thread.name == 'ar-superseded-releases']
    jobs.stop()
    sweeper.join(10)
    assert not sweeper.is_alive() and (releases.scopes.root / old).exists()


def test_the_settings_file_does_not_import_the_component_machinery():
    import subprocess
    import sys
    code = ('import sys, agent_rocko.harness_settings as s; '
            'print(s.OLD_ENGINE_COPIES_RANGE, "agent_rocko.optional_preparation_retention" in sys.modules, '
            '"agent_rocko.native_component_usage" in sys.modules)')
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=60, check=True).stdout
    assert out.split() == ['(0,', '16)', 'False', 'False']


def test_the_setting_is_checked_exported_and_read_live(tmp_path, monkeypatch):
    from agent_rocko.harness_settings import (HarnessSettingsStore, defaults, normalize_settings,
                                              startup_environment)
    snapshot = lambda settings: {'settings': settings, 'revision': 1, 'sha256': '0' * 64}
    assert 'AR_OLD_ENGINE_COPIES' not in startup_environment(snapshot(defaults()), {}), 'unset: 0, in the code'
    settings = normalize_settings({**defaults(), 'old_engine_copies': 2})
    assert startup_environment(snapshot(settings), {})['AR_OLD_ENGINE_COPIES'] == '2'
    for wrong in (-1, 17, True, '2', None):
        with pytest.raises(ValueError):
            normalize_settings({**defaults(), 'old_engine_copies': wrong})
    monkeypatch.setenv('AR_OLD_ENGINE_COPIES', '3')
    jobs = RuntimeUpdateJobs(tmp_path / 'state/jobs/runtime-updates', inventory=None, cli_updates=None)
    try:
        assert jobs.keep_superseded() == 3, 'no settings store given: the value AR started with'
        jobs.settings_root = tmp_path / 'state'
        store = HarnessSettingsStore(jobs.settings_root)
        assert jobs.keep_superseded() == 3, 'blank when saved, 3 at start'
        store.save(normalize_settings({**defaults(), 'old_engine_copies': 1}), expected_revision=0,
                   command_id='lower', actor_id='user')
        assert jobs.keep_superseded() == 3, 'F7: lowering applies from the next start'
        store.save(normalize_settings({**defaults(), 'old_engine_copies': 5}), expected_revision=1,
                   command_id='raise', actor_id='user')
        assert jobs.keep_superseded() == 5, 'raising applies at once'
        store.save(defaults(), expected_revision=2, command_id='cleared', actor_id='user')
        assert jobs.keep_superseded() == 3
        monkeypatch.setenv('AR_OLD_ENGINE_COPIES', '0')  # The next start, with the cleared value exported as unset.
        assert jobs.keep_superseded() == 0
        monkeypatch.setenv('AR_SAVED_HARNESS_SETTINGS', '{"overridden": ["old_engine_copies"]}')
        store.save(settings, expected_revision=3, command_id='keep-two', actor_id='user')
        assert jobs.keep_superseded() == 2, 'no override list is read any more'
    finally:
        jobs.stop()


def test_a_review_saved_after_the_inventory_keeps_its_release(tmp_path, monkeypatch):
    """F5: the sweep re-reads the reviews inside the selection fence, right before the rename."""
    import agent_rocko.optional_preparation_retention as retention
    releases, engine, old, new = two_releases(tmp_path)
    real, calls, late = retention._switchable_scopes, [], {}

    def switchable(given):
        calls.append(1)
        if len(calls) == 2:  # The re-check: after the inventory, a switch back to `old` was reviewed and saved.
            late.update(releases.review(owner_id='user', operation_id='late', component_id=engine))
            archive = tmp_path / 'late.tar.gz'
            archive.write_bytes(two_releases.values[2])
            releases.scopes.retain_native_artifact(old, archive)
            releases.retain_prepared(late['review_reference'], old, owner_id='user')
        return real(given)
    monkeypatch.setattr(retention, '_switchable_scopes', switchable)
    rows = collect_superseded(releases)
    assert rows == [{'engine': engine, 'release': old[:8], 'outcome': 'kept', 'reason': 'review_current'}]
    assert releases.scopes.read(old)[1].exists() and len(calls) == 2
    monkeypatch.setattr(retention, '_switchable_scopes', real)
    releases.remove_review(late['review_reference'], owner_id='user')
    assert [row['outcome'] for row in collect_superseded(releases)] == ['removed']


def _claim(engine, runtime):
    return dict(claim_id='use-' + 'a' * 32, component_id=engine, install_root=str(runtime),
                configuration_sha256='b' * 64, runtime_identity_sha256='c' * 64)


def test_a_load_that_resolved_the_removed_release_is_refused_and_recreates_nothing(tmp_path):
    """F6: the load resolved `old` before the selection moved; both releases give the same runtime identity."""
    from agent_rocko.native_component_usage import NativeComponentInUse
    releases, engine, old, new = two_releases(tmp_path)
    claim = _claim(engine, releases.scopes.read(old)[1] / 'runtime')
    assert [row['outcome'] for row in collect_superseded(releases)] == ['removed']
    with pytest.raises(NativeComponentInUse, match='folder is gone'):
        claim_native_runtime_use(claim, lambda: claim['runtime_identity_sha256'])
    release_native_runtime_use(claim)  # The fleet's exact cleanup after the refused claim: nothing to do.
    assert not any(path.name.endswith(old) for path in releases.scopes.root.iterdir()), 'no folder at the old name'
    assert releases.scopes.selected(engine)['scope_id'] == new


@pytest.mark.parametrize('when', ['before_its_lock_file_opens', 'after_its_lock_file_opened'])
def test_a_load_racing_the_rename_is_refused_and_recreates_nothing(tmp_path, monkeypatch, when):
    """F6: the sweep's rename lands between the load's lock folders and its lock file, or after it opened the lock
    file but before it took the lock (the sweep held it). Either way the claim is refused."""
    import agent_rocko.native_component_usage as usage
    from contextlib import contextmanager
    releases, engine, old, new = two_releases(tmp_path)
    runtime = releases.scopes.read(old)[1] / 'runtime'
    real, done = usage.component_execution_lock, []

    @contextmanager
    def racing(directory, **options):
        if done or options.get('create', True):
            with real(directory, **options):
                yield
            return
        done.append(1)
        if when == 'before_its_lock_file_opens':
            assert [row['outcome'] for row in collect_superseded(releases)] == ['removed']
            with real(directory, **options):
                yield
        else:
            with real(directory, **options):
                (releases.scopes.root / old).rename(releases.scopes.root / ('.superseded-removing-' + old))
                yield
    monkeypatch.setattr(usage, 'component_execution_lock', racing)
    claim = _claim(engine, runtime)
    with pytest.raises(usage.NativeComponentInUse, match='folder is gone'):
        claim_native_runtime_use(claim, lambda: claim['runtime_identity_sha256'])
    monkeypatch.setattr(usage, 'component_execution_lock', real)
    collect_superseded(releases)  # Finishes the renamed folder in the second case.
    assert not any(old in path.name for path in releases.scopes.root.iterdir()), 'nothing left at either name'


def test_the_remove_button_only_asks_for_a_sweep_that_stop_can_end(tmp_path, monkeypatch):
    """F8: the request returns at once; the sweep runs in the update slot on its own thread; stop() cancels it."""
    import time
    import agent_rocko.optional_preparation_retention as retention
    releases, engine, old, new = two_releases(tmp_path)
    review = releases.review(owner_id='user', operation_id='button', component_id=engine)
    jobs = RuntimeUpdateJobs(tmp_path / 'runtime-jobs', inventory=None, cli_updates=None,
        native_manager=SimpleNamespace(install_root=tmp_path / 'base'),
        native_runner=lambda *args: {'components': [{'component_id': engine, 'update_phase': 'failed'}]},
        latest_releases=releases)
    started, seen = threading.Event(), {}

    def slow(given, *, keep, component_id, cancelled, log):
        started.set()
        deadline = time.monotonic() + 20
        while not cancelled() and time.monotonic() < deadline:
            time.sleep(0.01)  # Stands in for a long delete; it checks for cancel as the real sweep does.
        seen['cancelled'] = cancelled()
        return []
    try:
        job = jobs.submit('native_install', owner_id='user', operation_id='button-request', component_id=engine,
                          reviewed_bundle=releases.bundle(review), confirmed=True)
        terminal = finish(jobs, job['job_id'])
        monkeypatch.setattr(retention, 'collect_superseded', slow)
        clock = time.monotonic()
        assert jobs.remove(job['job_id'], owner_id='user', revision=terminal['revision'])['removed']
        assert time.monotonic() - clock < 5 and started.wait(10)
        assert jobs._active[0] == 'superseded-releases', 'the sweep holds the update slot'
        assert jobs.list()['jobs'] == [], 'the page reads status while the sweep runs'
    finally:
        jobs.stop()
    assert seen == {'cancelled': True} and jobs._active is None


def test_the_settings_page_shows_the_old_engine_copies_control():
    from pathlib import Path
    page = (Path(__file__).resolve().parents[2] / 'src/agent_rocko/ui/endpoint-settings.js').read_text(encoding='utf-8')
    start = page.index('harnessDraft.old_engine_copies')
    assert 'Older engine copies kept' in page[start - 200:start] and 'Blank: 0.' in page[start:start + 800]
    assert 'Raising it applies at once; lowering it applies from the next start.' in page[start:start + 800]
