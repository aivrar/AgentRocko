"""A1 (the user, 2026-11-16: "go with recomendation"): AR clears the project copies of conversations nobody uses, by
itself. How many unused days is a setting (project_copy_days: default 7, 0 never; 0 stops new clearing only).

A copy belongs to one conversation (workspace_session_bindings); its workers and reviewers share it. Before, freeing
one took archiving the whole conversation tree, then release, then remove, and twice the full store blocked tasks.
Retiring does not archive: the conversation keeps its text, history and place in the list. It loses its file view;
its file actions then say the copy was cleared, after how many days, what was kept and where, what was not kept by
kind, and how to continue (bound_workspace_root). The project lists mark it (own_projects, project_agents).

A copy is retired only when, under the same execution leases release takes (so no chat turn of the tree runs):
- its whole tree (the owner and every descendant) has not been used for the setting's days, and never sooner than
  the longest a chat approval can wait (MAX_STEP_TASK_BUDGET_SECONDS, a day). Used: the newest of each capsule's
  created and updated times and its newest user or notification message (a verified read, one per stream and type;
  a capsule's updated time moves only on a status or model change, a message moves the message time);
- no workflow owned by the tree is open (queued, working, waiting, cleaning up or delivering), read for this copy
  under its leases; when the workflows can't be read, the copy stays;
- the tree holds no resource lease (chat and model-call leases name the capsule as their owner; a workflow's own
  job leases name its coordinator, so open workflows are the check above).
Nothing a person made goes silently. In the owner's job area (cli-jobs/<copy>/<owner>), where its job patches are
kept: the changes as a patch, made by the existing patch maker (project_patch), and every changed or new file the patch
can't carry (binary, too large, a name git would quote, a secret-looking name) as a file beside it under its relative
path, with a list of their sizes and sha256 (the manifest; links are named there, not saved). Files git ignores and
the folders the patch maker never enters (package and cache folders) are not saved; the words say so. All of it is
written, synced and read back against its sha256 before the release row, and read back again before every remove.
When any of it can't be saved or proved, the copy stays and one row says why. Then a release row (reason
retired_after_idle_days, counts and hashes, no names) and the existing cleanup review and remove. A remove that was
cut short (the copy's folder, or only its remove marker, is left) is finished by the next pass.

When: once after AR serves, in the background (waiting while other work runs; a shutdown participant, so a stop ends
it at a safe point), and before a creation is refused at the copy limit, the oldest eligible copy first
(materialize_checkpoint calls the authority's make_room).
Rows (workspace.copy_retirement.*) carry the conversation and copy IDs, counts, reasons and error type names: no path,
no file name. A failed remove names its refusal by a short code (REMOVE_REFUSALS), never the error's words: one of
them holds a session ID, and an OS error's words hold paths.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
import threading
import time
from contextlib import ExitStack
from pathlib import Path

from .harness_event_store import HarnessExecutionLeaseUnavailable, session_stream_id
from .workspace_experiments import WorkspaceExperimentCancellationError, _canonical_bytes

PROJECT_COPY_DAYS_RANGE = (0, 365)
PROJECT_COPY_DAYS_DEFAULT = 7
PROJECT_COPY_DAYS_ENV = 'AR_HARNESS_PROJECT_COPY_DAYS'
REASON = 'retired_after_idle_days'
PATCH_NAME = 'retired-copy.patch'
FILES_NAME = 'retired-copy-files'  # The files the patch can't carry, under their relative paths.
MANIFEST_NAME = 'retired-copy-files.json'  # Their paths, sizes and sha256, and the links' names.
USE_EVENTS = ('chat.user.message', 'chat.notification.message')
CARRIED_AS_FILES = frozenset({'binary or not UTF-8 text', 'too large', 'a name git would quote', 'looks like a secret'})
BUSY = frozenset({'in_use', 'running', 'workflow_open', 'workflows_unknown', 'holds_lease', 'already_released'})
DAY_NS = 86_400 * 1_000_000_000
MAX_LINK_NAMES_SAID = 5
_one_at_a_time = threading.Lock()  # One retirement (save, release row, remove) at a time; never held while waiting.


class Kept(Exception):
    """This copy stays (or is not removed yet); the reason is a short word for the row."""


def _days(value):
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    low, high = PROJECT_COPY_DAYS_RANGE
    return value if type(value) is int and low <= value <= high else None


def _state_root(authority):
    return Path(authority.database_path).parents[1]


def copy_days(authority):
    return copy_days_at(_state_root(authority))


def copy_days_at(state_root):
    """The setting, read once per use from the saved settings, so a change applies to the next pass or creation; the
    one reading this clearing pass, the storage cleanup and its page share. A start-up override wins (the status
    lists it, or AR_HARNESS_PROJECT_COPY_DAYS was set at launch and not by the saved settings:
    harness_settings_live.start_override); an unreadable store falls back to the start value."""
    started = _days(os.environ.get(PROJECT_COPY_DAYS_ENV))
    started = PROJECT_COPY_DAYS_DEFAULT if started is None else started
    try:
        from .harness_settings import HarnessSettingsStore
        from .harness_settings_live import start_override
        if start_override('project_copy_days', PROJECT_COPY_DAYS_ENV):
            return started
        saved = HarnessSettingsStore(Path(state_root)).snapshot()['settings'].get('project_copy_days')
        return PROJECT_COPY_DAYS_DEFAULT if saved is None else _days(saved) if _days(saved) is not None else started
    except Exception:
        return started


def idle_ns(days):
    """How long a tree must be unused: the setting's days, and never less than a chat approval can wait."""
    from .mediated_model_tools import MAX_STEP_TASK_BUDGET_SECONDS
    return max(days * DAY_NS, MAX_STEP_TASK_BUDGET_SECONDS * 1_000_000_000)


def kept_area(authority, experiment_id, capsule_id):
    """The owner's job area, where its job patches are kept (cli_job_fabric._area's names)."""
    from .cli_job_fabric import _token
    return _state_root(authority) / 'cli-jobs' / _token(experiment_id) / _token(capsule_id)


def kept_patch_path(authority, experiment_id, capsule_id):
    return kept_area(authority, experiment_id, capsule_id) / PATCH_NAME


def last_use_ns(fabric, tree):
    """The newest use of a conversation tree (see the module's note); each read verifies its chain."""
    newest = 0
    for capsule in tree:
        newest = max(newest, capsule.created_at_ns, capsule.updated_at_ns)
        stream = session_stream_id(capsule.session)
        for kind in USE_EVENTS:
            found = fabric.event_store.read_stream_events_by_type(stream, kind, limit=1, newest=True)
            if found:
                newest = max(newest, found[-1].occurred_at_ns)
    return newest


def open_workflow_owners(fabric):
    """The capsules that own an open workflow. Unknown (the runtime can't say) raises Kept."""
    runtime = getattr(getattr(fabric, 'task_execution_authority', None), 'runtime', None)
    if runtime is None:
        return set()  # No workflow runtime in this AR: no workflows.
    available, owned = runtime.owned_workflows()
    if not available:
        raise Kept('workflows_unknown')
    owners = set()
    for workflow_id, state in owned.items():
        try:
            identity = runtime.controller._journal(workflow_id).activity_identity()
        except (KeyError, ValueError, TypeError, OSError, RuntimeError):
            raise Kept('workflows_unknown') from None
        if identity['terminal_status'] is not None and state == 'queued':
            continue  # An old run intent of a finished workflow (read_workflow_activity's rule).
        owners.add(identity['owner_capsule_id'])
    return owners


def _lease_owners(fabric):
    return {lease.receipt.request.owner_instance_id for lease in fabric.resource_broker.active_leases()}


def _check(fabric, tree, *, now_ns, days):
    """Raises Kept unless the tree is unused, has no open workflow and holds no lease. Fix 3: the workflows are read
    here, for this copy, under its leases, so one started or recovered during a long pass holds its copy."""
    owned = {capsule.capsule_id for capsule in tree}
    used = last_use_ns(fabric, tree)
    if now_ns - used < idle_ns(days):
        raise Kept('in_use')
    if owned & open_workflow_owners(fabric):
        raise Kept('workflow_open')
    if owned & _lease_owners(fabric):
        raise Kept('holds_lease')
    return used


def _open_file(path):
    return os.fdopen(os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0)), 'rb')


def _file_identity(path):
    """(size, sha256) of a regular file, read without following a link."""
    with _open_file(path) as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise Kept('not_a_regular_file')
        digest, size = hashlib.sha256(), 0
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            digest.update(chunk)
            size += len(chunk)
    return size, digest.hexdigest()


def _write_new(target, chunks):
    """Write a file whole (beside it first, synced, mode 600, then moved into place). Returns (size, sha256)."""
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = target.with_name('.' + target.name + '.ar-saving')
    digest, size = hashlib.sha256(), 0
    with open(temporary, 'wb') as stream:
        for chunk in chunks:
            stream.write(chunk)
            digest.update(chunk)
            size += len(chunk)
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(temporary, 0o600)
    os.replace(temporary, target)
    return size, digest.hexdigest()


def _skipped_folders(files_root, base):
    """How many folders the patch maker never enters (package and cache folders) hold a file the copy did not start
    with. Each such folder is read only up to its first such file."""
    from .workspace_experiments import _AGENT_SKIPPED_DIRECTORY_NAMES, _EXCLUDED_DIRECTORY_NAMES
    skipped, count, pending = _AGENT_SKIPPED_DIRECTORY_NAMES | _EXCLUDED_DIRECTORY_NAMES, 0, [files_root]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                if not entry.is_dir(follow_symlinks=False):
                    continue
                if entry.name not in skipped:
                    pending.append(Path(entry.path))
                    continue
                for folder, _, names in os.walk(entry.path):
                    if any(Path(folder, name).relative_to(files_root).as_posix() not in base for name in names):
                        count += 1
                        break
    return count


def _save(authority, experiment_id, owner, cancel_check):
    """Everything kept of this copy, in the owner's job area. Returns the kept facts for the release record (counts
    and hashes, no names). Raises Kept when something can't be saved."""
    from .workspace_materialization import PATCH_FILE, _fsync_directory, _root, _token, experiment_root, project_patch
    from .workspace_materialization import read_experiment
    try:
        # picfix1: pictures=False keeps a changed picture in left_out, so it is carried as a file below, as before.
        made = project_patch(authority, experiment_id, cancel_check=cancel_check, snapshots=0, left_out_limit=None,
                             pictures=False)
    except WorkspaceExperimentCancellationError:
        raise
    except Exception as error:
        raise Kept('patch_failed:' + type(error).__name__) from None
    if made['left_out_count'] != len(made['left_out']):
        raise Kept('patch_list_incomplete')
    receipt = read_experiment(authority, experiment_id)
    base = {row['path']: row['sha256'] for row in authority.get_snapshot(receipt['checkpoint_id'])['files']}
    files_root = experiment_root(authority, experiment_id)
    carried, links, ignored, deleted = [], [], 0, 0
    for row in made['left_out']:
        reason, relative = row['reason'], row['path']
        if reason == 'a link':
            links.append(relative)
        elif reason == 'ignored by the repo':
            ignored += 1
        elif reason not in CARRIED_AS_FILES:
            raise Kept('patch_left_out_unknown_kind')
        elif not os.path.lexists(files_root / relative):
            deleted += 1  # Its old version stays in the checkpoint; only the deletion isn't carried.
        elif base.get(relative) != _file_identity(files_root / relative)[1]:
            carried.append(relative)  # Changed or new; an unchanged one stays in the checkpoint.
    area = kept_area(authority, experiment_id, owner)
    area.mkdir(parents=True, exist_ok=True, mode=0o700)
    names = area / 'names.json'  # As cli_job_fabric._area writes it, for people reading the folder.
    if not names.exists():
        names.write_text(json.dumps({'experiment_id': experiment_id, 'for': owner}) + '\n', encoding='utf-8')
    kept = {'patch_sha256': None, 'patch_files': len(made['files']), 'files_saved': 0, 'files_bytes': 0,
            'files_sha256': None, 'links': len(links), 'ignored': ignored, 'deleted_not_carried': deleted,
            'skipped_folders': _skipped_folders(files_root, base)}
    if made['patch_path']:
        data = (_root(authority) / _token(experiment_id) / PATCH_FILE).read_bytes()
        if hashlib.sha256(data).hexdigest() != made['patch_sha256']:
            raise Kept('patch_changed')
        kept['patch_sha256'] = _write_new(area / PATCH_NAME, [data])[1]
    entries = []
    for relative in sorted(carried):
        if cancel_check is not None and cancel_check():
            raise WorkspaceExperimentCancellationError('Copy retirement cancelled')
        with _open_file(files_root / relative) as source:
            size, digest = _write_new(area / FILES_NAME / relative, iter(lambda: source.read(1 << 20), b''))
        entries.append([relative, size, digest])
    if entries or links:
        manifest = _canonical_bytes({'schema_version': 1, 'files': entries, 'links': sorted(links)})
        kept.update(files_saved=len(entries), files_bytes=sum(row[1] for row in entries),
                    files_sha256=_write_new(area / MANIFEST_NAME, [manifest])[1])
    for folder in sorted({area, *(path for path in (area / FILES_NAME).rglob('*') if path.is_dir())},
                         key=lambda path: -len(path.parts)):
        _fsync_directory(folder)
    _fsync_directory(area.parent)
    # Fix 1: nothing was lost only when the copy holds no entry beyond its checkpoint of any kind.
    kept['nothing_beyond_checkpoint'] = not (made['files'] or carried or links or ignored or deleted
                                             or kept['skipped_folders'])
    return kept


def prove_kept(authority, experiment_id, owner, record):
    """Fix 2: read back everything the record says was kept against its sha256 (and each saved file's size and
    sha256). Raises Kept when anything is missing or different. Called before the release row and before every
    remove."""
    area = kept_area(authority, experiment_id, owner)
    try:
        if record.get('patch_sha256') and _file_identity(area / PATCH_NAME)[1] != record['patch_sha256']:
            raise Kept('kept_patch_differs')
        if record.get('files_sha256'):
            with _open_file(area / MANIFEST_NAME) as stream:
                manifest = stream.read()
            if hashlib.sha256(manifest).hexdigest() != record['files_sha256']:
                raise Kept('kept_files_differ')
            files = json.loads(manifest)['files']
            if len(files) != record.get('files_saved'):
                raise Kept('kept_files_differ')
            for relative, size, digest in files:
                if _file_identity(area / FILES_NAME / relative) != (size, digest):
                    raise Kept('kept_files_differ')
    except (OSError, ValueError, KeyError, TypeError):
        raise Kept('kept_files_missing') from None


def retire_copy(fabric, experiment_id, *, days, now_ns=None, cancel_check=None):
    """Retire one copy, or raise Kept with the reason it stays. Returns the release record written."""
    from .workspace_session_release import _descendants
    authority = fabric.workspace_experiments
    if authority is None or fabric.resource_broker is None:
        raise Kept('owners_unavailable')
    now_ns = time.time_ns() if now_ns is None else now_ns
    connection = authority._connect()
    try:
        row = connection.execute('SELECT * FROM workspace_session_bindings WHERE experiment_id=?',
                                 (experiment_id,)).fetchone()
        if row is None:
            raise Kept('not_a_conversation_copy')
        binding = dict(row)
        owner = binding['capsule_id']
        tree = _descendants(fabric, owner)
        if not tree:
            raise Kept('interrupted_creation')  # Release's own case, with its own review.
        with ExitStack() as leases:
            leases.enter_context(fabric.event_store.acquire_execution_lease(
                'workspace-experiment:' + hashlib.sha256(experiment_id.encode()).hexdigest()))
            for capsule in tree:
                leases.enter_context(fabric.event_store.acquire_execution_lease(session_stream_id(capsule.session)))
            if connection.execute('SELECT 1 FROM workspace_session_releases WHERE capsule_id=?',
                                  (owner,)).fetchone() is not None:
                raise Kept('already_released')
            leased, tree = [c.capsule_id for c in tree], _descendants(fabric, owner)
            if [c.capsule_id for c in tree] != leased:
                raise Kept('ownership_changed')  # A new agent joined the tree after its leases were taken.
            used = _check(fabric, tree, now_ns=now_ns, days=days)
            if cancel_check is not None and cancel_check():
                raise WorkspaceExperimentCancellationError('Copy retirement cancelled')
            try:
                kept = _save(authority, experiment_id, owner, cancel_check)
            except (Kept, WorkspaceExperimentCancellationError):
                raise
            except Exception as error:
                raise Kept('files_not_saved:' + type(error).__name__) from None
            prove_kept(authority, experiment_id, owner, kept)  # Read back before the release row.
            connection.execute('BEGIN IMMEDIATE')
            current = connection.execute('SELECT * FROM workspace_session_bindings WHERE capsule_id=?',
                                         (owner,)).fetchone()
            if current is None or dict(current) != binding or connection.execute(
                    'SELECT 1 FROM workspace_session_releases WHERE capsule_id=?', (owner,)).fetchone() is not None:
                raise Kept('ownership_changed')
            material = {'binding': binding, 'capsules': [[c.capsule_id, c.revision] for c in tree],
                        'reason': REASON, 'kept': kept}
            digest = hashlib.sha256(_canonical_bytes(material)).hexdigest()
            record = {'schema_version': 1, 'experiment_id': experiment_id, 'capsule_id': owner,
                      'review_sha256': digest, 'conversation_count': len(tree), 'interrupted_creation': False,
                      'files_preserved': True, 'checkpoint_preserved': True, 'released': True, 'mutates': True,
                      'released_by': 'ar', 'reason': REASON, 'idle_days': days,
                      'unused_days': (now_ns - used) // DAY_NS, **kept}
            connection.execute('INSERT INTO workspace_session_releases VALUES(?,?,?)',
                               (owner, digest, _canonical_bytes(record)))
            connection.execute('COMMIT')
            return record
    except HarnessExecutionLeaseUnavailable:
        raise Kept('running') from None
    finally:
        if connection.in_transaction:
            connection.execute('ROLLBACK')
        connection.close()


def remove_retired(authority, experiment_id, owner, record, *, cancel_check=None, native_runner=None):
    """Fix 2: what was kept is proved again, then the existing cleanup review and remove. Returns the bytes freed."""
    from .workspace_materialization import experiment_cleanup_review, remove_experiment
    prove_kept(authority, experiment_id, owner, record)
    # c2fix: the host test runner, as AR's own remove action passes it (workspace_experiment_application_services):
    # a copy with a test run's log in its history can be reviewed and removed only with the runner that owns the log.
    review = experiment_cleanup_review(authority, experiment_id, cancel_check=cancel_check, native_runner=native_runner)
    return remove_experiment(authority, experiment_id, review_sha256=review['review_sha256'], cancel_check=cancel_check,
                             native_runner=native_runner)['freed_bytes']


def _row(fabric, level, event_type, message, details, outcome):
    emit = getattr(fabric, '_emit', None)
    if callable(emit):
        try:
            emit(level=level, event_type=event_type, message=message, details=details, outcome=outcome)
        except Exception:
            pass


def _record_of(release_json):
    try:
        record = json.loads(release_json)
    except (TypeError, ValueError):
        return None
    return record if isinstance(record, dict) and record.get('reason') == REASON else None


def cleared_after_days(release_json):
    """The setting's days a copy was cleared after, or None when this module did not clear it."""
    record = _record_of(release_json)
    return None if record is None else record.get('idle_days')


def _retired_rows(authority):
    """(owner, copy, record) for each copy this module released whose remove is not finished: its folder, or only the
    remove's own marker (fix 5), is still there. And (owner, copy) for each copy still held by a conversation."""
    from .workspace_materialization import _cleanup_marker, _root, _token
    connection = authority._connect()
    try:
        rows = connection.execute(
            'SELECT b.capsule_id, b.experiment_id, r.release_json FROM workspace_session_bindings b '
            'LEFT JOIN workspace_session_releases r ON r.capsule_id=b.capsule_id').fetchall()
    finally:
        connection.close()
    unfinished, held = [], []
    for row in rows:
        if row['release_json'] is None:
            held.append((row['capsule_id'], row['experiment_id']))
            continue
        record = _record_of(row['release_json'])
        target = _root(authority) / _token(row['experiment_id'])
        if record is not None and (os.path.lexists(target) or os.path.lexists(_cleanup_marker(target))):
            unfinished.append((row['capsule_id'], row['experiment_id'], record))
    return unfinished, held


# c2fix: the cleanup review's and remove's own refusals, by the start of their fixed words, as a short code for the
# remove_failed row. Never the words: "retained by session ..." holds a session ID and an OS error's words hold paths.
# Words not listed here give "other" (the row still has the error type); a test checks each start is still raised.
REMOVE_REFUSALS = (
    ('Run log ownership is unavailable', 'run_log_owner_unknown'),
    ('Run log is also retained by another copy', 'run_log_shared'),
    ('Run log is outside its owned directory', 'run_log_outside'),
    ('Run log is not a regular owned file', 'run_log_not_regular'),
    ('Retained test history exceeds its cleanup bound', 'test_history_over_bound'),
    ('Experiment is retained by session', 'held_by_a_session'),
    ('An executed experiment requires', 'executed'),
    ('Experiment is outside its owned root', 'outside_root'),
    ('Experiment cleanup exceeds its directory bound', 'over_folder_bound'),
    ('Experiment cleanup exceeds its entry bound', 'over_entry_bound'),
    ('Experiment cleanup exceeds its file or byte bound', 'over_file_or_byte_bound'),
    ('Experiment cleanup contains a link or reparse point', 'holds_a_link'),
    ('Experiment cleanup contains a special entry', 'holds_a_special_entry'),
    ('Experiment changed', 'changed_during_review'),
    ('Cleanup completion directory is no longer empty', 'remove_marker_folder_not_empty'),
    ('Experiment directory is not a real directory', 'not_a_real_folder'),
    ('Experiment receipt', 'receipt_unreadable'),
)


def remove_refusal(error):
    """The short code of a failed remove: a listed refusal, an OS error's errno name, or "other"."""
    if isinstance(error, OSError):
        import errno
        return 'os_' + errno.errorcode.get(error.errno, 'other').lower()
    said = str(error)
    return next((code for start, code in REMOVE_REFUSALS if said.startswith(start)), 'other')


def _remove_now(fabric, result, owner, experiment_id, record, cancel_check, native_runner=None):
    """The remove of a released copy; a failure is one row and the next pass tries again. Returns bytes or None."""
    try:
        return remove_retired(fabric.workspace_experiments, experiment_id, owner, record, cancel_check=cancel_check,
                              native_runner=native_runner)
    except WorkspaceExperimentCancellationError:
        raise
    except Kept as kept:
        result['failed'] += 1
        _row(fabric, 'WARNING', 'workspace.copy_retirement.not_removed',
             "A cleared project copy was not removed: what was kept of it is missing or changed.",
             {'capsule_id': owner, 'experiment_id': experiment_id, 'reason': str(kept)}, 'kept')
    except Exception as error:
        result['failed'] += 1
        _row(fabric, 'WARNING', 'workspace.copy_retirement.remove_failed',
             "A cleared project copy's files could not be removed; the next pass tries again.",
             {'capsule_id': owner, 'experiment_id': experiment_id, 'error': type(error).__name__,
              'reason': remove_refusal(error)}, 'failed')
    return None


def retire_idle_copies(fabric, *, now_ns=None, cancel_check=None, wait=None, first_only=False, native_runner=None):
    """One pass: finish removes that were cut short (also when the setting is 0, which stops new clearing only),
    then retire every eligible copy, the longest unused first (first_only: stop after one, for a creation waiting at
    the limit). One summary row; one row per copy retired, or kept for a reason other than being busy.
    native_runner: AR's host test runner (cli.py), which owns the test-run logs a copy's removal also removes."""
    from .workspace_session_release import _descendants
    authority = fabric.workspace_experiments
    result = {'days': None, 'retired': 0, 'finished': 0, 'in_use': 0, 'kept': 0, 'failed': 0, 'freed_bytes': 0,
              'removed': 0, 'kept_reasons': {}}
    if authority is None:
        return result
    days = result['days'] = copy_days(authority)
    now_ns = time.time_ns() if now_ns is None else now_ns

    def stopped():
        if cancel_check is not None and cancel_check():
            raise WorkspaceExperimentCancellationError('Copy retirement cancelled')

    unfinished, held = _retired_rows(authority)
    for owner, experiment_id, record in unfinished:
        stopped()
        with _one_at_a_time:
            freed = _remove_now(fabric, result, owner, experiment_id, record, cancel_check, native_runner)
        if freed is not None:
            result['finished'] += 1
            result['removed'] += 1
            result['freed_bytes'] += freed
            if first_only:
                break
    if days == 0 or (first_only and result['removed']):
        _row(fabric, 'INFO', 'workspace.copy_retirement.pass', 'The project copy clearing pass finished.', result,
             'completed')
        return result
    dated = []
    for owner, experiment_id in held:
        try:
            tree = _descendants(fabric, owner)
            if tree:
                dated.append((last_use_ns(fabric, tree), experiment_id))  # Order only; retire_copy checks again.
        except Exception:
            result['kept'] += 1
            result['kept_reasons']['unreadable'] = result['kept_reasons'].get('unreadable', 0) + 1
    for used, experiment_id in sorted(dated):
        if now_ns - used < idle_ns(days):
            result['in_use'] += 1
            continue
        if wait is not None:
            wait()  # Yield to running work.
        stopped()
        with _one_at_a_time:
            try:
                record = retire_copy(fabric, experiment_id, days=days, now_ns=now_ns, cancel_check=cancel_check)
            except Kept as kept:
                reason = str(kept)
                if reason == 'in_use':
                    result['in_use'] += 1
                    continue
                result['kept'] += 1
                result['kept_reasons'][reason] = result['kept_reasons'].get(reason, 0) + 1
                if reason not in BUSY:
                    _row(fabric, 'WARNING', 'workspace.copy_retirement.kept',
                         'A project copy unused past the setting was kept: ' + reason,
                         {'experiment_id': experiment_id, 'reason': reason, 'idle_days': days}, 'kept')
                continue
            stopped()  # A safe point: released and proved; a stop here leaves the remove to the next pass.
            freed = _remove_now(fabric, result, record['capsule_id'], experiment_id, record, cancel_check,
                                native_runner)
        result['retired'] += 1
        if freed is not None:
            result['removed'] += 1
            result['freed_bytes'] += freed
        _row(fabric, 'INFO', 'workspace.copy_retirement.retired',
             'A project copy unused past the setting was cleared; its conversation stays.',
             {'capsule_id': record['capsule_id'], 'experiment_id': experiment_id, 'idle_days': days,
              'unused_days': record['unused_days'], 'conversation_count': record['conversation_count'],
              'removed': freed is not None, 'freed_bytes': freed,
              **{key: record[key] for key in ('patch_files', 'files_saved', 'files_bytes', 'links', 'ignored',
                                              'deleted_not_carried', 'skipped_folders', 'nothing_beyond_checkpoint')},
              'patch_kept': record['patch_sha256'] is not None}, 'retired')
        if first_only and freed is not None:
            break
    result['caches_cleared'] = _clear_job_copy_caches(authority, days, now_ns)
    _row(fabric, 'INFO', 'workspace.copy_retirement.pass', 'The project copy clearing pass finished.', result,
         'completed')
    return result


def _clear_job_copy_caches(authority, days, now_ns):
    """copycache1: the job copies' clone caches (cli_job_copy_cache) unused for the same days go too; a cache in use
    stays for the next pass. None when they could not be cleared (the pass goes on)."""
    from .cli_job_copy_cache import cache_root_of, clear_idle_caches
    try:
        return clear_idle_caches(cache_root_of(_state_root(authority)), idle_ns(days), now_ns)
    except (OSError, ValueError):
        return None


def make_room(fabric, *, cancel_check=None, now_ns=None, native_runner=None):
    """At the copy limit: retire the oldest eligible copy now, so the creation that asked goes on. True if one went."""
    result = retire_idle_copies(fabric, now_ns=now_ns, cancel_check=cancel_check, first_only=True,
                                native_runner=native_runner)
    return result['removed'] > 0


class CopyRetirement:
    """Fix 7: the pass as a shutdown participant, as the Python follow is. stop() ends it at a safe point and waits:
    between copies, while it waits for other work, inside the patch maker and the remove (they take its cancel
    check). A stop inside a remove leaves the copy released with its folder (or only the remove's marker); the next
    pass proves what was kept and finishes the remove."""

    participant_id = 'project-copy-retirement'

    def __init__(self, fabric, native_runner=None, *, post_serve_delay=0.0):
        self.fabric = fabric
        self.native_runner = native_runner
        self._stopping = threading.Event()
        self._serving = threading.Event()
        self._serving.set()
        self._nudge = threading.Event()
        self._held = False
        self._fallback_seconds = 120.0
        self.post_serve_delay = float(post_serve_delay)
        self._thread = None

    def hold(self, fallback_seconds=120.0, *, post_serve_delay=None):
        """Before start(): no retirement scan until serving() is called, or `fallback_seconds` pass."""
        self._held = True
        self._fallback_seconds = float(fallback_seconds)
        if post_serve_delay is not None:
            self.post_serve_delay = float(post_serve_delay)
        self._serving.clear()

    def serving(self):
        """AR's listener serves now; the background pass may start after post_serve_delay."""
        self._serving.set()
        self._nudge.set()

    def start(self):
        authority = self.fabric.workspace_experiments
        authority.make_room = lambda cancel_check=None: make_room(self.fabric, cancel_check=cancel_check,
                                                                  native_runner=self.native_runner)
        self._thread = threading.Thread(target=self._run, name='ar-copy-retirement', daemon=True)
        self._thread.start()

    def _wait_before_pass(self):
        if self._held:
            deadline = time.monotonic() + self._fallback_seconds
            while not (self._stopping.is_set() or self._serving.is_set()):
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self._nudge.wait(min(left, 1.0))
                self._nudge.clear()
        if not self._stopping.is_set() and self.post_serve_delay > 0:
            self._stopping.wait(self.post_serve_delay)

    def _wait(self):
        """Yield to running work (a chat, workflow, build or media job), as the routing pass does; a stop ends it."""
        working = getattr(self.fabric, '_work_running', None)
        while callable(working) and not self._stopping.is_set() and working():
            self._stopping.wait(5.0)

    def _run(self):
        try:
            self._wait_before_pass()
            if self._stopping.is_set():
                return
            retire_idle_copies(self.fabric, cancel_check=self._stopping.is_set, wait=self._wait,
                               native_runner=self.native_runner)
        except WorkspaceExperimentCancellationError:
            pass
        except Exception as error:
            _row(self.fabric, 'WARNING', 'workspace.copy_retirement.pass_failed',
                 'The project copy clearing pass stopped; the next start tries again.',
                 {'error': type(error).__name__}, 'failed')

    def stop(self):
        self._stopping.set()
        self._serving.set()
        self._nudge.set()
        if self._thread is not None:
            self._thread.join()
        return {'project_copy_retirement_stopped': True}


def start_copy_retirement(fabric, native_runner=None, *, hold=False, post_serve_delay=0.0):
    """Once AR serves: let creations make room at the limit and run one pass in the background. Returns the shutdown
    participant, or None when this AR has no project copies. native_runner: as retire_idle_copies."""
    if getattr(fabric, 'workspace_experiments', None) is None or getattr(fabric, 'resource_broker', None) is None:
        return None
    retirement = CopyRetirement(fabric, native_runner, post_serve_delay=post_serve_delay)
    if hold:
        retirement.hold(post_serve_delay=post_serve_delay)
    retirement.start()
    return retirement


def _manifest_links(authority, binding):
    try:
        with _open_file(kept_area(authority, binding['experiment_id'], binding['capsule_id']) / MANIFEST_NAME) as stream:
            return json.loads(stream.read()).get('links') or []
    except (OSError, ValueError, AttributeError):
        return []


def cleared_words(authority, binding, release_json):
    """Fix 1: the true words a conversation shows when its copy was cleared by this module (None for another
    release): what was kept and where, what was not kept by kind, and how to continue."""
    record = _record_of(release_json)
    if record is None:
        return None
    said = (f"This conversation's project copy was cleared after {record.get('idle_days')} days without use; the "
            "conversation itself is kept. ")
    if record.get('nothing_beyond_checkpoint'):
        return said + ("It held nothing beyond the files it started with, so nothing was lost. To keep working on "
                       "these files, start a new project from the same folder.")
    from .workspace_materialization import _host_path
    area = kept_area(authority, binding['experiment_id'], binding['capsule_id'])
    kept, missing = [], []
    if record.get('patch_sha256'):
        kept.append(f"its changes as a patch, {_host_path(area / PATCH_NAME)}")
    if record.get('files_saved'):
        kept.append(f"{record['files_saved']} changed or new files the patch can't hold, under their own paths in "
                    f"{_host_path(area / FILES_NAME)}")
    if record.get('ignored'):
        missing.append(f"{record['ignored']} new files the project's git ignores")
    if record.get('skipped_folders'):
        missing.append(f"{record['skipped_folders']} package or cache folders (such as node_modules) with files "
                       "made in the copy")
    if record.get('links'):
        names = _manifest_links(authority, binding)
        named = ', '.join(names[:MAX_LINK_NAMES_SAID]) + (', ...' if len(names) > MAX_LINK_NAMES_SAID else '')
        missing.append(f"{record['links']} links" + (f" ({named})" if named else ""))
    if record.get('deleted_not_carried'):
        missing.append(f"the deletion of {record['deleted_not_carried']} files the patch can't hold (their old "
                       "versions stay in the project's starting files)")
    if kept:
        said += "Kept: " + "; ".join(kept) + ". "
    if missing:
        said += "Not kept: " + "; ".join(missing) + ". "
    if record.get('patch_sha256'):
        said += ("To use the patch, in the folder the files came from run git apply --check with that file, then git "
                 "apply. ")
    return said + "To keep working on these files, start a new project from the same folder."
