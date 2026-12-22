"""One durable, idempotent runtime check/update; no inference or arbitrary code."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from .python_release_preparation import PACK_PREPARATION_RECIPES
import re
import stat
import threading
import time
import uuid
from collections.abc import Mapping

from .contract_spine.json_value import thaw_json_value
from .harness_event_store import _try_lock_descriptor
from .job_document_store import DurableJobDocumentStore, JobDocumentConflict, JobDocumentError
from .native_cli_startup import STARTUP_COMPONENTS, NativeCliUpdateBusy
from .native_install_limits import native_install_timeout_limit
from .log_failure import failure_fields
from .log_failure_note import note_failure

SCHEMA = 'components.runtime-update'
MAX_JOBS = 32
TERMINAL = {'completed', 'failed', 'cancelled', 'interrupted', 'deferred'}
ROOM_ACTIONS = {'check', 'cli_update', 'cli_switch_back'}
# W19.5: a removed job's preparation folder, renamed aside under the jobs lock and deleted outside it.
_SET_ASIDE = re.compile(r'runtime-update-[0-9a-f]{40}\.preparing\.removed-[0-9a-f]{32}')


class RuntimeUpdateBusy(RuntimeError):
    pass


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _record_shape_error(document):
    """CLI25: why a verified record cannot be read as a runtime update, or None when it can.

    The integrity check proves the bytes are the ones saved, not that they hold the fields a listing or
    an eviction reads; a record without them is skipped and left as saved, never guessed at or deleted."""
    if not isinstance(document, Mapping):
        return ValueError('Runtime update record is not an object')
    request = document.get('request')
    if not isinstance(request, Mapping):
        return ValueError('Runtime update record has no request')
    if not isinstance(request.get('action'), str):
        return ValueError('Runtime update record has no action')
    if request.get('action') == 'native_install' and not isinstance(request.get('reviewed_bundle'), Mapping):
        return ValueError('Native runtime update record has no reviewed bundle')
    if not isinstance(document.get('owner_id'), str) or not isinstance(document.get('state'), str):
        return ValueError('Runtime update record has no owner or state')
    if type(document.get('created_at_ns')) is not int:
        return ValueError('Runtime update record has no creation time')
    return None


def identity(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}', value):
        raise ValueError('Runtime update requires a bounded owner/operation identity')
    return value


class RuntimeUpdateJobs:
    participant_id = 'runtime-update-jobs'

    def __init__(self, root, *, inventory, cli_updates, native_manager=None, native_runner=None, latest_releases=None,
                 operation_log=None):
        self.root = Path(root).absolute()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.root.is_symlink() or self.root.resolve() != self.root:
            raise ValueError('Runtime update jobs require real owned storage')
        marker = self.root / '.owner'
        if marker.is_symlink():
            raise ValueError('Runtime update owner cannot be a link')
        self._fd = os.open(marker, os.O_CREAT | os.O_RDWR, 0o600)
        os.set_inheritable(self._fd, False)
        try:
            if not _try_lock_descriptor(self._fd):
                raise RuntimeError('Runtime updates already have an owner')
            self.store = DurableJobDocumentStore(self.root / 'jobs.sqlite3')
            self.inventory, self.cli = inventory, cli_updates
            self.native_manager, self.native_runner = native_manager, native_runner
            self.latest_releases = latest_releases
            # Source350: where the person's settings are read live, and AR's log; both set by the composition.
            self.settings_root = None
            self.operation_log = operation_log
            self._sweep_pending = False
            self._serving = threading.Event()  # Source350a F2: set by serving(), when AR's listener serves.
            self._lock = threading.RLock()
            self._leftovers_lock = threading.Lock()  # W19.5: one deleter of set-aside folders at a time.
            self._leftovers_thread = None
            self._active = None
            self._unsaved_receipts = {}
            self._closed = False
            self.delivery = None
            # These records are the history of requests, not install truth: a fresh request never re-runs one,
            # and installs recover through their own transactions. One that can't be closed is left as saved.
            for checked in self.store.enumerate_current_checked(document_schema=SCHEMA, limit=MAX_JOBS):
                row = checked.snapshot
                if row is None:
                    note_failure('job_document.saved_record_damaged',
                                 'A saved record failed its integrity check at start; it was left as saved and not used.',
                                 component='runtime_update_jobs', error=checked.error, code='job_document.saved_record_damaged',
                                 correlation={'document_id': checked.document_id}, log=operation_log, collection=SCHEMA)
                    continue
                try:
                    if row.document.get('state') not in TERMINAL:
                        self._update(row.document_id, state='interrupted',
                            message='Update interrupted. Inspect runtime status before a fresh request; nothing was resubmitted.')
                except Exception as exc:
                    note_failure('components.runtime_update.restart_record_skipped',
                                 'A saved runtime update record could not be closed at start; it was left as saved.',
                                 component='runtime_update_jobs', error=exc,
                                 code='components.runtime_update.restart_record_skipped',
                                 correlation={'document_id': row.document_id}, log=operation_log)
        except BaseException:
            os.close(self._fd)
            raise

    def _update(self, job_id, **changes):
        row = self.store.load(job_id)
        document = thaw_json_value(row.document)
        document.update(changes, updated_at_ns=time.time_ns())
        self.store.save(job_id, document, expected_revision=row.revision,
                        command_id='runtime-update-step-' + uuid.uuid4().hex)

    def start(self, after=None):
        self.inventory.start()
        if self._set_aside_names():
            self._remove_leftovers_soon()  # W19.5: folders a stop or crash left mid-delete.
        if self.latest_releases is not None:
            # Wait for the listener and any explicitly supplied predecessor before sweeping.
            threading.Thread(target=self._startup_sweep, args=(after,), name='ar-superseded-releases',
                             daemon=True).start()

    def serving(self):
        """Source350a F2: AR's listener serves now; the start-up sweep may begin."""
        self._serving.set()

    def _startup_sweep(self, after):
        self._serving.wait()  # stop() sets it too; _sweep_when_idle then sees the store closed and returns.
        if after is not None:
            after.join()
        self._sweep_when_idle()

    def request_sweep(self):
        """Source350a F8: ask for a sweep and return at once. It runs on its own thread through the same idle path as
        the start-up one: the update slot (pending behind a running update), cancellable by stop()."""
        if self.latest_releases is not None:
            threading.Thread(target=self._sweep_when_idle, name='ar-superseded-releases', daemon=True).start()

    def _sweep_when_idle(self):
        """Run the superseded-release sweep in the update slot, so no install, check or CLI update runs meanwhile.
        A busy slot leaves it pending: the running update's end runs it."""
        with self._lock:
            if self._closed or self.latest_releases is None:
                return
            if self._active is not None:
                self._sweep_pending = True
                return
            self._sweep_pending = False
            cancel = threading.Event()
            self._active = ('superseded-releases', cancel, threading.current_thread())
        try:
            self._sweep(cancel)
        finally:
            with self._lock:
                self._active = None

    def keep_superseded(self):
        """Superseded copies kept per engine (Source350a F7): the larger of the value saved now and the value AR
        started with (AR_OLD_ENGINE_COPIES), since a removal cannot be undone. Raising it applies at once; lowering
        it applies from the next start. An unreadable store keeps the start value."""
        from .harness_settings import OLD_ENGINE_COPIES_ENV, OLD_ENGINE_COPIES_RANGE, HarnessSettingsStore
        low, high = OLD_ENGINE_COPIES_RANGE
        started = os.environ.get(OLD_ENGINE_COPIES_ENV, '')
        started = int(started) if started.isdigit() and low <= int(started) <= high else 0
        if self.settings_root is None:
            return started
        try:
            value = HarnessSettingsStore(self.settings_root).snapshot()['settings'].get('old_engine_copies')
        except (OSError, ValueError, KeyError, TypeError):
            return started
        return max(started, value if type(value) is int and low <= value <= high else 0)

    def _log_superseded(self, row):
        removed = row.get('outcome') == 'removed'
        details = {key: row[key] for key in ('engine', 'release', 'bytes', 'reason', 'finishing') if key in row}
        if self.operation_log is None:
            import logging
            logging.getLogger(__name__).info('Superseded engine release %s: %s', row.get('outcome'), details)
            return
        self.operation_log.emit(
            level='INFO', event_type='components.superseded_release.' + ('removed' if removed else 'kept'),
            component='runtime-update-jobs',
            message=('An engine release a newer selection replaced was removed.' if removed else
                     'An engine release a newer selection replaced was kept for now; it is tried again next time.'),
            details=details, outcome='removed' if removed else 'kept', durable=True)

    def _sweep(self, cancel, component_id=None):
        """Never fails the update it follows: an error is logged and the releases stay for the next sweep."""
        from .optional_preparation_retention import collect_superseded
        try:
            return collect_superseded(self.latest_releases, keep=self.keep_superseded(), component_id=component_id,
                                      cancelled=cancel.is_set, log=self._log_superseded)
        except Exception as error:
            try:
                if self.operation_log is not None:
                    self.operation_log.emit(
                        level='WARNING', event_type='components.superseded_release.sweep_failed',
                        component='runtime-update-jobs',
                        message='The sweep of replaced engine releases stopped; they stay for the next sweep.',
                        details={'failure_type': type(error).__name__,
                                 **({'engine': component_id} if component_id else {}),
                                 **failure_fields(error, code='components.superseded_release.sweep_failed',
                                                  words='The sweep of replaced engine releases stopped; '
                                                        'they stay for the next sweep.')},
                        outcome='failed', durable=True)
            except Exception:
                pass  # A log row that can't be written never fails the update this sweep follows.
            import logging
            logging.getLogger(__name__).warning('Superseded release sweep stopped: %s', type(error).__name__)
            return []

    def cli_releases(self):
        """Installed and previous CLI versions, so the panel and agents can offer switching back."""
        releases = getattr(self.cli, 'releases', None)
        return [] if releases is None else releases()

    def submit(self, action, *, owner_id, operation_id, component_ids=(), confirmed=False, origin=None,
               component_id=None, reviewed_bundle=None, timeout_seconds=300,
               prepared_review_sha256=None, accepted_license_sha256=None):
        owner_id, operation_id = identity(owner_id), identity(operation_id)
        if action not in {'check', 'cli_update', 'cli_switch_back', 'native_install'}:
            raise ValueError('Unsupported runtime update action')
        if (not isinstance(component_ids, (list, tuple)) or len(component_ids) > len(STARTUP_COMPONENTS)
                or any(not isinstance(item, str) or item not in STARTUP_COMPONENTS for item in component_ids)
                or len(set(component_ids)) != len(component_ids)
                or (action in {'cli_update', 'cli_switch_back'} and (not component_ids or confirmed is not True))
                or (action not in {'cli_update', 'cli_switch_back'} and component_ids)):
            raise ValueError('Choose exact supported CLIs and confirm the update; checks take no component IDs')
        request = {'action': action, 'component_ids': sorted(component_ids)}
        if action == 'native_install':
            if self.native_manager is None or self.native_runner is None:
                raise ValueError('Native installation is unavailable')
            if confirmed is not True:
                raise ValueError('Confirm the exact native installation review')
            from .optional_components import load_optional_component_catalog
            catalog = getattr(self.native_manager, 'catalog', None)
            if catalog is None:
                catalog = load_optional_component_catalog()
            entry = next((row for row in catalog['components'] if row['id'] == component_id), None)
            # Retain current-release inference/Comfy routes; discover bundled
            # native creative runtimes from the same catalog as their review.
            if (entry is None or entry['id'].startswith('cli.') or not (
                    entry['install_method'] == 'native_archive'
                    or entry['kind'] == 'inference-engine' or entry['id'] == 'omni.comfyui')):
                raise ValueError('Choose a supported native-install component')
            if not isinstance(reviewed_bundle, dict):
                raise ValueError('An exact native installation review is required')
            maximum = native_install_timeout_limit(reviewed_bundle, prepared_review_sha256=prepared_review_sha256)
            if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= maximum:
                raise ValueError(f'Native installation timeout must be between 1 and {maximum} seconds')
            request.update(component_id=component_id, reviewed_bundle=reviewed_bundle, timeout_seconds=timeout_seconds)
            if prepared_review_sha256 is not None or accepted_license_sha256 is not None:
                if (reviewed_bundle.get('schema_version') != 3
                        or reviewed_bundle.get('upstream_review', {}).get('preparation', {}).get('recipe') not in PACK_PREPARATION_RECIPES
                        or not isinstance(prepared_review_sha256, str) or re.fullmatch(r'[0-9a-f]{64}', prepared_review_sha256) is None
                        or not isinstance(accepted_license_sha256, dict) or len(accepted_license_sha256) > 128
                        or any(not isinstance(k, str) or not isinstance(v, str) or re.fullmatch(r'[0-9a-f]{64}', v) is None for k,v in accepted_license_sha256.items())):
                    raise ValueError('An exact prepared Python license review is required')
                request.update(prepared_review_sha256=prepared_review_sha256, accepted_license_sha256=accepted_license_sha256)
        elif component_id is not None or reviewed_bundle is not None or prepared_review_sha256 is not None or accepted_license_sha256 is not None:
            raise ValueError('Native parameters cannot be used for another update action')
        job_id = 'runtime-update-' + digest([owner_id, operation_id])[:40]
        with self._lock:
            try:
                old = self.store.load(job_id)
            except KeyError:
                old = None
            if old is not None:
                if old.document['owner_id'] != owner_id or thaw_json_value(old.document['request']) != request:
                    raise JobDocumentConflict('Update ID belongs to a different exact request')
                return self.status(job_id)  # Never repeats a completed update or enrolls another chat.
            if self._closed or self._active is not None:
                raise RuntimeUpdateBusy('A runtime check/update is active; other work can continue')
            if action == 'native_install':
                if reviewed_bundle.get('schema_version') == 3:
                    if self.latest_releases is None:
                        raise ValueError('Current upstream installation is unavailable')
                    self.latest_releases.validate_bundle(reviewed_bundle, component_id, owner_id=owner_id)
                    if prepared_review_sha256 is not None:
                        from .optional_pack_reviews import validate_pack_approval
                        validate_pack_approval(self.latest_releases, reviewed_bundle['upstream_review']['review_reference'],
                            prepared_review_sha256, accepted_license_sha256, owner_id=owner_id)
                else:
                    if self.latest_releases is not None:
                        self.latest_releases.check_bundled_install(component_id)
                    confirmation = reviewed_bundle.get('reviewed_plan', {}).get('confirmation', {}).get('confirmed')
                    if type(confirmation) is not bool:
                        raise ValueError('Native review has no exact confirmation state')
                    current = self.native_manager.plan(component_id, confirm_expensive=confirmation)
                    if current != reviewed_bundle or not current['reviewed_plan']['execution_ready']:
                        raise ValueError('Native review changed or is blocked; review it again')
            if origin is not None:
                from .render_completion_delivery import validate_render_origin
                origin = validate_render_origin(origin, owner_id)
            # CLI25: every stored row counts, a damaged one too; it still holds its place in the history.
            if len(self.store.enumerate_current_checked(document_schema=SCHEMA, limit=MAX_JOBS)) >= MAX_JOBS:
                self._make_room()
            now = time.time_ns()
            document = {'schema_version': 1, 'job_id': job_id, 'owner_id': owner_id,
                        'request': request, 'state': 'queued', 'message': 'Queued; existing work keeps its runtime.',
                        'created_at_ns': now, 'updated_at_ns': now, 'cancel_requested': False,
                        'chat_delivery_origin': origin, 'result': None}
            self.store.create(job_id, document, document_schema=SCHEMA, document_schema_version=1,
                              command_id=job_id + ':create')
            cancel = threading.Event()
            thread = threading.Thread(target=self._run, args=(job_id, cancel), name='ar-runtime-update', daemon=True)
            self._active = job_id, cancel, thread
            try:
                thread.start()
            except BaseException:
                self._active = None
                self._update(job_id, state='failed', message='Update worker could not start; no work ran.')
                raise
            return self.status(job_id)

    def _run(self, job_id, cancel):
        request = {'action': 'unknown'}
        try:
            request = thaw_json_value(self.store.load(job_id).document['request'])
            self._update(job_id, state='running', message={
                'check': 'Checking bounded upstream metadata; nothing will be installed.',
                'cli_update': 'Downloading and checking CLI releases. This may take several minutes; existing calls retain their version.',
                'cli_switch_back': 'Checking the previous CLI release and switching back. No download; existing calls retain their version.',
                'native_install': 'Installing and verifying the reviewed native engine. This may take several minutes. Busy engines are refused; other work can continue.',
            }[request['action']])
            if request['action'] == 'check':
                result = self.inventory.refresh(cancelled=cancel.is_set)
            elif request['action'] == 'native_install':
                result = self.native_runner(job_id, request, cancel, self.root)
            else:
                result = self.cli.run_selected(request['component_ids'], cancel,
                                               **({'switch_back': True} if request['action'] == 'cli_switch_back' else {}))
            phases = {row['update_phase'] for row in result.get('components', [])}
            selected = request['action'] in {'cli_update', 'cli_switch_back'} and 'updated' in phases
            state = ('cancelled' if (cancel.is_set() and not selected) or result.get('cancelled') is True or 'cancelled' in phases else
                     'failed' if 'failed' in phases else 'deferred' if phases & {'deferred', 'review_required'} else 'completed')
            # Store compact receipts; the inventory remains separately readable and cached.
            if request['action'] == 'check':
                result = {key: result[key] for key in ('checked_sources', 'cancelled')}
            message = ('Dependencies prepared. Review the exact runtime and license notices before installation.' if 'review_required' in phases else {
                'completed': (' '.join(row.get('detail', 'Release installed and selected.') for row in result.get('components', []) if row['update_phase'] == 'updated')
                              if selected else 'Update request finished; inspect the recorded versions and any upstream check errors.'),
                'cancelled': 'Update stopped. Completed changes and verified downloads may remain; inspect runtime status.',
                'failed': ' '.join(row['detail'] for row in result.get('components', []) if row['update_phase'] == 'failed')
                          or 'Update failed. Inspect status before retrying.',
                'deferred': 'Activation deferred because a runtime is busy; existing calls were preserved. Retry when idle.',
            }[state])
            with self._lock:
                if selected:
                    if state != 'completed':
                        message += ' ' + ' '.join(row['detail'] for row in result['components'] if row['update_phase'] == 'updated')
                    if cancel.is_set() and "after selection" not in message:
                        message += " Stop arrived after selection."
                    try:
                        self._update(job_id, state=state, result=result, message=message)
                    except Exception:
                        receipt = dict(state=state, result=result, message=message + " The final job status could not be saved.")
                        try:
                            self._update(job_id, **receipt)
                        except Exception:
                            self._unsaved_receipts[job_id] = receipt
                else:
                    self._update(job_id, state=state, result=result, message=message)
            if (request['action'] == 'native_install' and state == 'completed' and 'updated' in phases
                    and self.latest_releases is not None):
                # Source350: the engine's selection just moved; its prior release (and older ones) go now.
                self._sweep(cancel, component_id=request['component_id'])
        except NativeCliUpdateBusy:
            self._update(job_id, state='deferred', message='A CLI update is still active. Retry this request with a fresh operation ID when it finishes; existing calls were preserved.')
        except Exception as error:
            note_failure(
                'components.runtime_update.failed',
                'A background runtime update job did not finish.',
                component='runtime-update-jobs',
                error=error,
                code='components.runtime_update.failed',
                correlation={
                    'job_id': job_id,
                    'action': request.get('action'),
                    **({'component_id': request['component_id']} if request.get('component_id') else {}),
                },
                log=self.operation_log,
            )
            self._update(job_id, state='cancelled' if cancel.is_set() else 'failed',
                failure_type=type(error).__name__,
                inspection_required=request['action'] == 'native_install',
                message='Request did not finish. Inspect runtime status and any installation recovery before a fresh retry. Nothing will be automatically resubmitted.')
        finally:
            with self._lock:
                self._active = None
                pending = self._sweep_pending
            if self.delivery is not None:
                self.delivery.workflow.delivery.wake()
            if pending:
                self._sweep_when_idle()  # Source350: the start-up sweep found this update running.

    def status(self, job_id):
        with self._lock:
            return self._status_from_snapshot(self.store.load(job_id))

    def _status_from_snapshot(self, row):
        # Both callers hold the jobs lock. List already has verified store
        # snapshots; do not open another SQLite connection for every record.
        job_id = row.document_id
        if row.document_schema != SCHEMA:
            raise ValueError('Wrong runtime update record')
        document = thaw_json_value(row.document)
        document.update(self._unsaved_receipts.get(job_id, {}))
        active = self._active is not None and self._active[0] == job_id
        if (active and document['request']['action'] == 'native_install'
                and document['request']['reviewed_bundle'].get('schema_version') == 3):
            from .bounded_json import read_bounded_json
            path = self.root / (job_id + '.progress.json')
            phases = {'resolving': 'Resolving current compatible prebuilt Python dependencies.',
                'review_required': 'Dependencies prepared; exact license review is required.', 'preparing': 'Preparing the reviewed upstream source.',
                'downloading': 'Downloading the exact optional release.',
                'configuring': 'Configuring the optional engine build.',
                'building': 'Building the optional engine; this can take several minutes.',
                'prepared': 'Current release prepared; installing and verifying it.',
                'installing': 'Installing and verifying the current engine.',
                'activating': 'Selecting the verified engine when active routes are idle.',
                'updated': 'Finishing installation and resource cleanup.',
                'current': 'Finishing verification and resource cleanup.',
                'deferred': 'Verified engine is ready; activation is waiting for active routes.'}
            try:
                if path.is_symlink():
                    raise ValueError('Linked progress file')
                progress = read_bounded_json(path, max_bytes=16384)
                if (not isinstance(progress, dict) or progress.get('schema_version') != 1
                        or progress.get('operation_id') != job_id
                        or progress.get('component_id') != document['request']['component_id']
                        or not isinstance(progress.get('phase'), str) or progress.get('phase') not in phases):
                    raise ValueError('Progress does not belong to this update')
                document['message'] = phases[progress['phase']]
                received, total = progress.get('bytes_received'), progress.get('total_bytes')
                if type(received) is int and received >= 0:
                    document['message'] += f' {received / 1024**2:.1f} MiB received'
                    if type(total) is int and total >= received:
                        document['message'] += f' of {total / 1024**2:.1f} MiB'
                    document['message'] += '.'
            except (OSError, ValueError):
                pass  # Progress is informational, never installation authority.
        return {**document, 'revision': row.revision,
                'active': self._active is not None and self._active[0] == job_id}

    def _note_unreadable(self, document_id, error):
        note_failure('runtime_update.record_unreadable',
                     'A saved runtime update record could not be read; it was left as saved and not used.',
                     component='runtime_update_jobs', error=error, code='runtime_update.record_unreadable',
                     correlation={'document_id': document_id}, log=self.operation_log)

    def list(self):
        # CLI25: a damaged or malformed record is noted and skipped; the others still list. status() stays exact.
        with self._lock:
            jobs = []
            for checked in self.store.enumerate_current_checked(document_schema=SCHEMA, limit=MAX_JOBS):
                try:
                    if checked.snapshot is None:
                        raise checked.error or JobDocumentError('Runtime update record failed its integrity check')
                    problem = _record_shape_error(checked.snapshot.document)
                    if problem is not None:
                        raise problem
                    job = self._status_from_snapshot(checked.snapshot)
                except (JobDocumentError, KeyError, TypeError, ValueError) as error:
                    self._note_unreadable(checked.document_id, error)
                    continue
                jobs.append({k: value for k, value in job.items()
                             if k not in {'chat_delivery_origin', 'chat_delivery_receipt', 'chat_delivery_refusal'}})
            return {'jobs': jobs, 'available': not self._closed, 'maximum_active': 1, 'limit': MAX_JOBS}

    def cancel(self, job_id, *, owner_id):
        with self._lock:
            doc = self.status(job_id)
            if owner_id not in {doc['owner_id'], 'user'}:
                raise PermissionError('Only the update owner or the manual user may cancel it')
            if doc['state'] not in TERMINAL and self._active is not None and self._active[0] == job_id:
                self._update(job_id, cancel_requested=True, message='Cancellation requested; waiting for owned cleanup.')
                self._active[1].set()
            return self.status(job_id)

    def remove(self, job_id, *, owner_id, revision, collect_cache=True):
        """W19.5: the record goes under the jobs lock; the slow deletes run outside it, so status, list and cancel
        never wait for them. The job's preparation folder is renamed aside under the lock (a resubmitted job with the
        same id never meets it half-deleted) and deleted on its own thread; the uninstalled-cache collection runs in
        the update slot (no install, check or CLI update starts meanwhile) and this call still returns after it."""
        set_aside = False
        collector = None
        with self._lock:
            doc = self.status(job_id)
            if owner_id not in {doc['owner_id'], 'user'}:
                raise PermissionError('Only the update owner or the manual user may remove its record')
            if doc['active'] or doc['state'] not in TERMINAL or type(revision) is not int or doc['revision'] != revision:
                raise JobDocumentConflict('Update is active or its record changed')
            if doc['request']['action'] == 'native_install':
                self._assert_native_stopped(job_id)
                from .native_component_usage import assert_no_pending_native_maintenance
                assert_no_pending_native_maintenance(self.native_manager.install_root, doc['request']['component_id'])
                latest_reference = None
                if doc['request']['reviewed_bundle'].get('schema_version') == 3 and self.latest_releases is not None:
                    latest_reference = doc['request']['reviewed_bundle']['upstream_review']['review_reference']
                    scope = self.latest_releases.prepared_for_cleanup(latest_reference, owner_id=owner_id)
                    if scope is not None:
                        _, scope_root = self.latest_releases.scopes.read(scope)
                        assert_no_pending_native_maintenance(scope_root / 'runtime', doc['request']['component_id'])
                for suffix in ('.request.json', '.result.json', '.progress.json'):
                    path = self.root / (job_id + suffix)
                    if path.is_symlink() or (path.exists() and not path.is_file()):
                        raise RuntimeError('Native update cleanup file is unsafe')
                    path.unlink(missing_ok=True)
                if doc['request']['reviewed_bundle'].get('schema_version') == 3:
                    working = self.root / (job_id + '.preparing')
                    if working.is_symlink():
                        raise RuntimeError('Optional preparation cleanup target is unsafe')
                    set_aside = self._set_aside(working)
                    if latest_reference is not None:
                        # CLI25: fail closed. A sibling that can't be read (damaged, or without the exact fields
                        # that name its review) may still use this review, so the review stays.
                        referenced = False
                        for checked in self.store.enumerate_current_checked(document_schema=SCHEMA, limit=MAX_JOBS):
                            if checked.document_id == job_id:
                                continue
                            if checked.snapshot is None:
                                self._note_unreadable(checked.document_id, checked.error)
                                referenced = True
                                continue
                            document = checked.snapshot.document
                            request = document.get('request') if isinstance(document, Mapping) else None
                            action = request.get('action') if isinstance(request, Mapping) else None
                            if not isinstance(action, str):
                                self._note_unreadable(checked.document_id, ValueError('Runtime update record has no action'))
                                referenced = True
                                continue
                            if action != 'native_install':
                                continue
                            bundle = request.get('reviewed_bundle')
                            version = bundle.get('schema_version') if isinstance(bundle, Mapping) else None
                            if type(version) is not int:
                                self._note_unreadable(checked.document_id,
                                                      ValueError('Native runtime update record has no bundle version'))
                                referenced = True
                                continue
                            if version != 3:
                                continue
                            upstream = bundle.get('upstream_review')
                            reference = upstream.get('review_reference') if isinstance(upstream, Mapping) else None
                            if not isinstance(reference, str) or not reference:
                                self._note_unreadable(checked.document_id,
                                                      ValueError('Native runtime update record has no review reference'))
                                referenced = True
                            elif reference == latest_reference:
                                referenced = True
                        if not referenced:
                            self.latest_releases.remove_review(latest_reference, owner_id=owner_id)
            self.store.delete(job_id, expected_revision=revision, command_id='runtime-update-remove-' + uuid.uuid4().hex,
                              confirmation=f'delete:{job_id}:{revision}')
            self._unsaved_receipts.pop(job_id, None)
            if collect_cache and self._active is None and not self._closed and self.latest_releases is not None:
                failures = []
                collector = threading.Thread(target=self._collect_uninstalled, args=(job_id, failures),
                                             name='ar-runtime-update-cleanup', daemon=True)
                # W19.5 review P1-5: publish and start under _lock (rolling back on startup failure) so stop() can
                # never observe an unstarted thread in _active and raise RuntimeError on join().
                self._active = ('runtime-update-cleanup', threading.Event(), collector)
                try:
                    collector.start()
                except BaseException:
                    self._active = None
                    raise
        if set_aside:
            self._remove_leftovers_soon()
        if collector is not None:
            collector.join()
            if failures:
                if self._sweep_pending:
                    self.request_sweep()  # A start-up sweep that found the slot taken still runs.
                raise failures[0]
            self.request_sweep()  # Source350a F8: the button asks; the sweep runs after this returns.
        return {'removed': True, 'job_id': job_id, 'installed_packages_preserved': True}

    def _collect_uninstalled(self, job_id, failures):
        """W19.5: remove()'s cache collection, in the update slot remove() claimed, outside the jobs lock."""
        from .optional_preparation_retention import collect_uninstalled
        # Wait until remove() has exited self._lock after starting/publishing this thread.
        with self._lock:
            pass
        try:
            collect_uninstalled(self.latest_releases)
        except (OSError, ValueError) as error:
            note_failure('components.preparation_cache_retained',
                         'Cleanup of the uninstalled optional-preparation cache could not prove a complete '
                         'inventory, so downloaded packages stay on disk.',
                         component='runtime_update_jobs', error=error,
                         code='components.cache_inventory_unproven',
                         correlation={'job_id': job_id}, log=self.operation_log)
            import logging
            logging.getLogger(__name__).warning('Retained optional preparation cache: cleanup could not prove a complete inventory')
        except BaseException as error:
            failures.append(error)  # remove() raises it, as it did when the collection ran on its own thread.
        finally:
            with self._lock:
                self._active = None

    def _set_aside(self, working):
        """W19.5: rename a removed job's preparation folder aside (fast, same folder) for _remove_leftovers.
        True when it was set aside; a missing folder is False; a folder the rename refuses (Windows, an open file) is
        deleted here as before, and a target that is not a real directory raises remove_managed_directory's error."""
        from .component_transaction import remove_managed_directory
        try:
            meta = working.lstat()
        except FileNotFoundError:
            return False
        is_reparse = bool(
            getattr(meta, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)
        )
        if stat.S_ISDIR(meta.st_mode) and not stat.S_ISLNK(meta.st_mode) and not is_reparse:
            try:
                os.rename(working, working.with_name(f'{working.name}.removed-{uuid.uuid4().hex}'))
                return True
            except OSError:
                pass
        remove_managed_directory(working, self.root)
        return False

    def _set_aside_names(self):
        try:
            with os.scandir(self.root) as entries:
                return sorted(entry.name for entry in entries if _SET_ASIDE.fullmatch(entry.name))
        except OSError:
            return []

    def _remove_leftovers_soon(self):
        # W19.5 review3: schedule solely under _leftovers_state_lock (never waiting on self._lock) with one worker
        # and a rescan flag so removals never block behind jobs operations or accumulate threads.
        state_lock = self.__dict__.setdefault('_leftovers_state_lock', threading.Lock())
        with state_lock:
            if self._closed:
                return
            self._leftovers_rescan = True
            existing = self._leftovers_thread
            if existing is not None and existing.is_alive():
                return
            thread = threading.Thread(target=self._remove_leftovers, name='ar-runtime-update-leftovers', daemon=True)
            thread.start()
            self._leftovers_thread = thread

    def _remove_leftovers(self):
        """W19.5: delete the preparation folders removals set aside (also ones a stop or crash left behind). Nothing
        else uses them, so no lock or update slot is held; one that can't go is tried again on the next removal or
        start."""
        from .component_transaction import remove_managed_directory
        state_lock = self.__dict__.setdefault('_leftovers_state_lock', threading.Lock())
        while True:
            with state_lock:
                self._leftovers_rescan = False
            with self._leftovers_lock:
                resolved_root = self.root.resolve(strict=True)
                for name in self._set_aside_names():
                    candidate = self.root / name
                    try:
                        # W19.5 review P1-6: reject links/reparse points on the un-resolved entry before resolving, and
                        # require the resolved path to be the exact direct named child of self.root.
                        try:
                            meta = candidate.lstat()
                        except FileNotFoundError:
                            continue
                        is_reparse = bool(
                            getattr(meta, 'st_file_attributes', 0)
                            & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)
                        )
                        if stat.S_ISLNK(meta.st_mode) or is_reparse or not stat.S_ISDIR(meta.st_mode):
                            raise ValueError('Refusing set-aside entry that is a link or non-directory')
                        if candidate.resolve(strict=True) != resolved_root / name:
                            raise ValueError('Refusing set-aside entry whose resolved path differs from its named child')
                        remove_managed_directory(candidate, self.root)
                    except Exception as error:
                        note_failure('components.runtime_update.leftover_kept',
                                     'A removed runtime update\'s preparation folder could not be deleted; it is tried '
                                     'again on the next removal or start.',
                                     component='runtime_update_jobs', error=error,
                                     code='components.runtime_update.leftover_kept', log=self.operation_log)
            with state_lock:
                if self._closed or not getattr(self, '_leftovers_rescan', False):
                    if self._leftovers_thread is threading.current_thread():
                        self._leftovers_thread = None
                    return

    def _make_room(self):
        """Evict the oldest finished check or CLI record with no pending chat notice.

        Deferred records stay, because they hold a prepared review someone may still approve.
        Native records stay for the user, because removing one can drop prepared downloads.
        No cache collection runs here: this is inside submit's lock, under the client's 15 s
        limit, and a large delete on a slow disk must not time out a switch back.
        """
        from .runtime_update_delivery import _has_matching_refusal

        # CLI25: a damaged or malformed record is never evicted here: it is noted, skipped and left as saved.
        rows = []
        for checked in self.store.enumerate_current_checked(document_schema=SCHEMA, limit=MAX_JOBS):
            row = checked.snapshot
            if row is None:
                problem = checked.error or JobDocumentError('Runtime update record failed its integrity check')
            else:
                problem = _record_shape_error(row.document)
            if problem is not None:
                self._note_unreadable(checked.document_id, problem)
                continue
            doc = row.document
            if doc['state'] in TERMINAL - {'deferred'} and doc['request']['action'] in ROOM_ACTIONS:
                if (doc.get('chat_delivery_origin') and not doc.get('chat_delivery_receipt')
                        and not _has_matching_refusal(doc)):
                    continue
                rows.append(row)
        rows.sort(key=lambda row: row.document['created_at_ns'])
        for row in rows:
            try:
                self.remove(row.document_id, owner_id='user', revision=row.revision, collect_cache=False)
                return
            except (JobDocumentConflict, OSError, RuntimeError, ValueError):
                continue  # A record that can't go stays; try the next oldest.
        raise ValueError('Runtime update history is full of records that are still needed; remove one first')

    def _assert_native_stopped(self, job_id):
        if self.native_runner is not None and callable(getattr(self.native_runner, 'assert_stopped', None)):
            self.native_runner.assert_stopped(job_id)

    def stop(self):
        self._serving.set()  # Source350a: a start-up sweep still waiting for AR to serve ends now; it runs nothing.
        with self._lock:
            self._closed = True
            active = self._active
            if active is not None:
                active[1].set()
        with self.__dict__.setdefault('_leftovers_state_lock', threading.Lock()):
            self._closed = True
            leftovers = self._leftovers_thread
        if callable(getattr(self.inventory, 'stop', None)):
            self.inventory.stop()
        # W19.5 review3: share one monotonic 15 s deadline across both joins so shutdown never doubles its budget.
        join_deadline = time.monotonic() + 15.0
        if active is not None:
            active[2].join(max(0.0, join_deadline - time.monotonic()))
            if active[2].is_alive():
                raise RuntimeError('Runtime update cleanup is still active')
        if leftovers is not None:
            leftovers.join(max(0.0, join_deadline - time.monotonic()))  # Stuck delete finishes at next start.
        for checked in self.store.enumerate_current_checked(document_schema=SCHEMA, limit=MAX_JOBS):
            row = checked.snapshot
            if row is None:
                # Its action can't be read, so it is treated as a native install: the check is by id only.
                note_failure('job_document.saved_record_damaged',
                             'A saved record failed its integrity check; it was left as saved and not used.',
                             component='runtime_update_jobs', error=checked.error, code='job_document.saved_record_damaged',
                             correlation={'document_id': checked.document_id}, log=self.operation_log, collection=SCHEMA)
                self._assert_native_stopped(checked.document_id)
                continue
            request = row.document.get('request')
            if not isinstance(request, dict) or request.get('action') == 'native_install':
                self._assert_native_stopped(row.document_id)
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
        return {'stopped': True, 'active_updates': 0}
