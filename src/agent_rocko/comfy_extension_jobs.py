"""Bounded, durable extension preparation using AR's owned-process runner."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import threading
import time
import uuid

from .bounded_json import read_bounded_json
from .group_launch import base_interpreter
from .comfy_extension_catalog import _repository
from .comfy_extension_worker import write_record
from .comfy_extensions import ComfyExtensionError, _name, _real
from .contract_spine.json_value import thaw_json_value
from .global_resource_contracts import GLOBAL_RESOURCE_SCHEMA_VERSION, GlobalResourceRequest
from .harness_event_store import _try_lock_descriptor
from .job_document_store import DurableJobDocumentStore, JobDocumentConflict, JobDocumentIntegrityError
from .log_failure_note import note_failure
from .resource_contracts import AdmissionClass, ResourceVector

SCHEMA = 'comfy.extension.acquisition'
MAX_JOBS = 16
_ID = re.compile(r'extension-[0-9a-f]{40}\Z')
_TERMINAL = {'prepared', 'failed', 'cancelled', 'interrupted', 'removing'}


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def normalize_request(repository, ref=None, extras=(), expected_nodes=(), package_name=None):
    repository = _repository(repository)
    if repository is None:
        raise ComfyExtensionError('Choose a public GitHub repository')
    if ref is not None and (not isinstance(ref, str) or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,127}', ref) is None
                            or any(part in {'', '.', '..'} for part in ref.split('/'))):
        raise ComfyExtensionError('Extension revision selector is invalid')
    if (not isinstance(extras, (tuple, list)) or len(extras) > 32
            or any(not isinstance(item, str) or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', item) is None for item in extras)):
        raise ComfyExtensionError('Select at most 32 named optional features')
    if (not isinstance(expected_nodes, (tuple, list)) or len(expected_nodes) > 50
            or any(not isinstance(name, str) or not 1 <= len(name) <= 240 or name != name.strip()
                   or any(ord(char) < 32 for char in name) for name in expected_nodes)):
        raise ComfyExtensionError('Expected nodes must contain at most 50 exact class names')
    if package_name is not None:
        _name(package_name)
        if package_name.endswith(('.disabled', '.py')):
            raise ComfyExtensionError('Choose the package name without a disabled or Python-file suffix')
    return {'repository': repository, 'ref': ref, 'extras': sorted(set(extras)),
            'expected_nodes': sorted(set(expected_nodes)), 'package_name': package_name}


class ComfyExtensionJobs:
    def __init__(self, root, *, process_runner, owner_instance_id, operation_log=None):
        self.root = Path(root).absolute()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        _real(self.root)
        self.runner, self.owner_instance_id = process_runner, owner_instance_id
        self._lock, self._active, self._closed = threading.RLock(), {}, False
        self._reserved = set()
        self.operation_log = operation_log
        owner = self.root/'.owner'
        if owner.exists() or owner.is_symlink():
            _real(owner)
        self._owner_fd = os.open(owner, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if not _try_lock_descriptor(self._owner_fd):
                raise ComfyExtensionError('Extension preparation already has a live owner')
            self.store = DurableJobDocumentStore(self.root/'jobs.sqlite3')
            for checked in self.store.enumerate_current_checked(document_schema=SCHEMA, limit=MAX_JOBS):
                row = checked.snapshot
                if row is None:
                    # Its record fails the store's integrity check: left exactly as saved, never closed or used.
                    note_failure('job_document.saved_record_damaged',
                                 'A saved record failed its integrity check at start; it was left as saved and not used.',
                                 component='comfy_extension_jobs', error=checked.error, code='job_document.saved_record_damaged',
                                 correlation={'document_id': checked.document_id}, log=operation_log, collection=SCHEMA)
                    continue
                try:
                    if row.document.get('state') not in _TERMINAL:
                        self._update(row.document_id, state='interrupted', message='Preparation interrupted. Inspect or remove the saved files before a new attempt.')
                except Exception as exc:
                    # One saved preparation never stops AR's start: it is left as saved and the others carry on.
                    note_failure('comfy_extension.restart_record_skipped',
                                 'A saved extension preparation could not be closed at start; it was left as saved.',
                                 component='comfy_extension_jobs', error=exc, code='comfy_extension.restart_record_skipped',
                                 correlation={'document_id': row.document_id}, log=operation_log)
        except BaseException:
            os.close(self._owner_fd)
            self._owner_fd = None
            raise

    def _folder(self, operation_id):
        if not isinstance(operation_id, str) or _ID.fullmatch(operation_id) is None:
            raise ComfyExtensionError('Invalid extension preparation identity')
        path = self.root/operation_id
        if path.exists() or path.is_symlink():
            _real(path)
        if path.resolve().parent != self.root:
            raise ComfyExtensionError('Extension preparation escaped its storage')
        return path

    def _document(self, operation_id, row=None):
        self._folder(operation_id)
        if row is None:
            row = self.store.load(operation_id)
        if row.document_schema != SCHEMA or row.document.get('operation_id') != operation_id:
            raise ComfyExtensionError('Extension preparation identity differs')
        return thaw_json_value(row.document)

    def _update(self, operation_id, **changes):
        with self._lock:
            row = self.store.load(operation_id)
            document = thaw_json_value(row.document)
            document.update(changes, updated_at_ns=time.time_ns())
            self.store.save(operation_id, document, expected_revision=row.revision,
                            command_id='extension-update-'+uuid.uuid4().hex)
            return document

    def _worker_active(self, operation_id):
        if self.runner is None:
            raise ComfyExtensionError('Process ownership is unavailable')
        return any(row.operation_id == operation_id for row in self.runner.broker.process_bindings(active_only=True))

    def status(self, operation_id):
        with self._lock:
            document = self._document(operation_id)
            active = operation_id in self._active
            document['in_use'] = operation_id in self._reserved
        document['active'] = active
        document['phase'] = document['state']
        path = self._folder(operation_id)/'progress.json'
        if active and path.exists():
            _real(path)
            progress = read_bounded_json(path, max_bytes=4096)
            if progress.get('operation_id') != operation_id:
                raise ComfyExtensionError('Extension progress identity differs')
            document.update({key: progress[key] for key in ('phase', 'bytes_done', 'total_bytes') if key in progress})
        document['removal_token'] = _digest({key: document[key] for key in ('operation_id', 'state', 'updated_at_ns')})
        return document

    def _record_entry(self, operation_id, row=None):
        """The entry from the saved record alone, when only live progress could not be read.
        Raises when the record itself lacks what the entry needs. Given the row already read, it
        judges only the record's content, never a passing read error."""
        with self._lock:
            document = self._document(operation_id, row)
            document['active'] = operation_id in self._active
            document['in_use'] = operation_id in self._reserved
        request = document.get('request')
        if (document.get('state') not in {'queued', 'preparing', 'prepared', 'failed', 'cancelled', 'interrupted', 'removing'}
                or not isinstance(request, dict) or not isinstance(request.get('repository'), str)
                or not isinstance(document.get('message'), str) or 'updated_at_ns' not in document):
            raise ComfyExtensionError('Extension preparation record lacks the fields its entry needs')
        document['phase'] = document['state']
        document['message'] += ' (Live progress could not be read; this is the saved preparation record.)'
        document['removal_token'] = _digest({key: document[key] for key in ('operation_id', 'state', 'updated_at_ns')})
        return document

    @staticmethod
    def _unreadable_token(row):
        return _digest({'operation_id': row.document_id, 'revision': row.revision, 'unreadable': True})

    @staticmethod
    def _damaged_token(operation_id):
        return _digest({'operation_id': operation_id, 'damaged': True})

    def _damaged_entry(self, operation_id):
        """A saved preparation whose stored record fails the store's integrity check: only its id is known.
        Its Discard discards the record (the store keeps its bytes as evidence) and its own folder."""
        return {'operation_id': operation_id, 'state': 'failed', 'phase': 'unreadable', 'unreadable': True, 'damaged': True,
                'message': "This saved preparation's record is damaged and could not be read. Discard it to clear it: "
                           "only its own saved files go; installed extensions stay unchanged.",
                'request': {'repository': 'damaged preparation'}, 'active': False, 'in_use': False,
                'removal_token': self._damaged_token(operation_id)}

    def entry(self, operation_id):
        """status(); when that fails, the entry from the saved record with its real state; only when the
        record itself is unusable, a minimal failed entry so it can be discarded; when it fails the
        store's integrity check, the damaged entry. A missing preparation raises KeyError."""
        try:
            row = self.store.load(operation_id)
        except JobDocumentIntegrityError:
            self._folder(operation_id)
            return self._damaged_entry(operation_id)
        try:
            return self.status(operation_id)
        except Exception as exc:
            note_failure('comfy_extension.preparation_status_unreadable',
                         'A saved extension preparation\'s live status could not be read; it is listed from its saved record.',
                         component='comfy_extension_jobs', error=exc, code='comfy_extension.preparation_status_unreadable',
                         correlation={'document_id': row.document_id}, log=self.operation_log)
        try:
            return self._record_entry(operation_id, row)
        except Exception as exc:
            note_failure('comfy_extension.saved_preparation_unreadable',
                         'A saved extension preparation record could not be read; it is listed as failed and can be discarded.',
                         component='comfy_extension_jobs', error=exc, code='comfy_extension.saved_preparation_unreadable',
                         correlation={'document_id': row.document_id}, log=self.operation_log)
        return {'operation_id': row.document_id, 'state': 'failed', 'phase': 'unreadable', 'unreadable': True,
                'message': 'This saved preparation could not be read. Discard it to clear it.',
                'request': {'repository': 'unreadable preparation'}, 'active': False, 'in_use': False,
                'removal_token': self._unreadable_token(row)}

    def list(self):
        rows = self.store.enumerate_current_checked(document_schema=SCHEMA, limit=MAX_JOBS)
        jobs = []
        for row in rows:
            if _ID.fullmatch(row.document_id) is None:
                # The page cannot show, and the folder checks cannot remove, a row under another identity.
                try:
                    raise ComfyExtensionError('Extension preparation identity is invalid')
                except ComfyExtensionError as exc:
                    note_failure('comfy_extension.saved_preparation_not_listed',
                                 'A saved extension preparation has an invalid identity; it is left out of the list.',
                                 component='comfy_extension_jobs', error=exc,
                                 code='comfy_extension.saved_preparation_not_listed',
                                 correlation={'document_id': row.document_id}, log=self.operation_log)
                continue
            try:
                jobs.append(self.entry(row.document_id) if row.snapshot is not None else self._damaged_entry(row.document_id))
            except KeyError:
                continue
        return {'jobs': jobs, 'limit': MAX_JOBS,
                'available': self.runner is not None and not self._closed}

    def result(self, operation_id):
        document = self._document(operation_id)
        if document['state'] != 'prepared':
            raise ComfyExtensionError('Extension source preparation has not completed')
        path = self._folder(operation_id)/'result.json'
        _real(path)
        result = read_bounded_json(path, max_bytes=8*1024**2)
        if (result.get('operation_id') != operation_id or result.get('schema_version') != 1
                or result.get('installed') is not False or result.get('executes_extension_code') is not False
                or _digest(result) != document.get('result_sha256')):
            raise ComfyExtensionError('Extension preparation receipt changed')
        return result

    def submit(self, repository, *, ref=None, extras=(), expected_nodes=(), package_name=None, idempotency_key, owner_id):
        request = normalize_request(repository, ref, extras, expected_nodes, package_name)
        if any(not isinstance(value, str) or not 1 <= len(value) <= 256 or any(ord(c) < 32 for c in value)
               for value in (idempotency_key, owner_id)):
            raise ComfyExtensionError('A bounded request identity and owner are required')
        operation_id = 'extension-'+_digest([owner_id, idempotency_key])[:40]
        with self._lock:
            try:
                old = self._document(operation_id)
            except KeyError:
                old = None
            if old is not None:
                if {**old['request'], 'expected_nodes': old['request'].get('expected_nodes', []),
                    'package_name': old['request'].get('package_name')} != request:
                    raise JobDocumentConflict('This request identity belongs to another extension preparation')
                return self.status(operation_id)
            if self._closed or self.runner is None:
                raise ComfyExtensionError('Extension process supervision is unavailable')
            if self._active:
                raise ComfyExtensionError('An extension preparation is already active; wait or cancel it')
            if any(row.operation_id.startswith('extension-') for row in self.runner.broker.process_bindings(active_only=True)):
                raise ComfyExtensionError('An earlier extension worker is still owned; finish its recovery before preparing another source')
            # A damaged record holds its slot until the person discards it (Discard works on it).
            held = self.store.enumerate_current_checked(document_schema=SCHEMA, limit=MAX_JOBS)
            if len(held) >= MAX_JOBS:
                if any(row.snapshot is None for row in held):
                    raise ComfyExtensionError('Extension preparation storage is full; remove a finished preparation. '
                                              'One of the saved preparations is damaged and can be discarded')
                raise ComfyExtensionError('Extension preparation storage is full; remove a finished preparation')
            now = time.time_ns()
            document = {'schema_version': 1, 'operation_id': operation_id, 'owner_id': owner_id,
                        'request': request, 'state': 'queued', 'message': 'Waiting for resource admission',
                        'created_at_ns': now, 'updated_at_ns': now}
            self.store.create(operation_id, document, document_schema=SCHEMA, document_schema_version=1,
                              command_id=operation_id+':create')
            cancel = threading.Event()
            thread = threading.Thread(target=self._run, args=(operation_id, cancel), name='comfy-extension-prepare', daemon=True)
            self._active[operation_id] = (cancel, thread)
            try:
                thread.start()
            except BaseException:
                del self._active[operation_id]
                self._update(operation_id, state='failed', message='Could not start extension preparation')
                raise
            return self.status(operation_id)

    def _run(self, operation_id, cancel):
        try:
            document = self._update(operation_id, state='preparing', message='Downloading and checking source; no code is installed or executed')
            folder = self._folder(operation_id)
            folder.mkdir(mode=0o700)
            worker_request = {key: document['request'][key] for key in ('repository', 'ref', 'extras')}
            write_record(folder, 'request.json', {'operation_id': operation_id, **worker_request})
            identity = 'comfy-extension/'+operation_id
            request = GlobalResourceRequest(GLOBAL_RESOURCE_SCHEMA_VERSION, identity, operation_id, identity,
                'omni', self.owner_instance_id, AdmissionClass('batch'),
                ResourceVector(500, 512*1024**2, 1, 8*1024**2, 8*1024**2, {},
                    network_receive_bytes_per_second=8*1024**2, network_send_bytes_per_second=1024**2),
                time.time_ns(), 200*10**9, 400, True)
            from .python_environment_use import background_repair, launch_argv
            completed = self.runner.run(request,  # Baby step 8 (W5): through the wrapper only when an environment is selected; otherwise argv as it was.
                tuple(launch_argv((str(Path(base_interpreter()).resolve(strict=True)), '-m', 'agent_rocko.comfy_extension_worker', '--job-root', str(folder)), repair=background_repair)),
                cwd=folder, timeout_seconds=190, cancellation=cancel,
                environment_overrides={'PYTHONPATH': str(Path(__file__).resolve().parent.parent)})
            if completed.status != 'completed':
                detail = f'Preparation {completed.status}.'
                if (folder/'failure.json').is_file():
                    _real(folder/'failure.json')
                    failure = read_bounded_json(folder/'failure.json', max_bytes=8192)
                    if failure.get('operation_id') == operation_id and isinstance(failure.get('message'), str):
                        detail += ' ' + failure['message'][:1024]
                with self._lock:
                    self._update(operation_id, state='cancelled' if completed.status == 'cancelled' else 'failed',
                                 message=detail+' No extension was installed. Saved working files can be removed.')
                    self._active.pop(operation_id, None)
                return
            _real(folder/'result.json')
            result = read_bounded_json(folder/'result.json', max_bytes=8*1024**2)
            if (result.get('operation_id') != operation_id or result.get('schema_version') != 1
                    or result.get('repository') != document['request']['repository']
                    or result.get('installed') is not False or result.get('executes_extension_code') is not False):
                raise ComfyExtensionError('Extension worker returned a mismatched receipt')
            with self._lock:
                self._update(operation_id, state='prepared', message='Source prepared for review. Nothing installed.',
                             result_sha256=_digest(result), commit=result['commit'], total_bytes=result['total_bytes'],
                             requirements_satisfied=result['dependencies']['declared_requirements_satisfied'])
                self._active.pop(operation_id, None)
        except Exception as error:
            # Broker reason codes are public; arbitrary runner errors may include
            # paths or credentials and must not be copied into the UI.
            detail = ('The available resource budget cannot admit extension preparation. '
                      'Check configured limits; waiting helps only when active work is using the required capacity.'
                      if isinstance(error, RuntimeError) and str(error).split(':', 1)[0] == 'insufficient_resources'
                      else f'Preparation could not finish ({type(error).__name__}).')
            with self._lock:
                self._update(operation_id, state='cancelled' if cancel.is_set() else 'failed',
                             message=detail+' Nothing installed; inspect or remove its files.')
                self._active.pop(operation_id, None)
        finally:
            with self._lock:
                self._active.pop(operation_id, None)

    def cancel(self, operation_id):
        with self._lock:
            active = self._active.get(operation_id)
            if active and not active[0].is_set():
                active[0].set()
                if self._document(operation_id)['state'] not in _TERMINAL:
                    self._update(operation_id, message='Stopping the owned acquisition process')
            return self.status(operation_id)

    @contextmanager
    def reserve(self, operation_id):
        """Keep a prepared tree in place during review or publication."""
        with self._lock:
            if self._closed or operation_id in self._reserved or operation_id in self._active:
                raise ComfyExtensionError('This source preparation is busy or shutting down')
            result = self.result(operation_id)
            self._reserved.add(operation_id)
        try:
            yield result, self._folder(operation_id)/'source'
        finally:
            with self._lock:
                self._reserved.discard(operation_id)

    def remove(self, operation_id, *, removal_token):
        with self._lock:
            document = self.entry(operation_id)
            if document.get('damaged'):
                return self._remove_damaged(operation_id, removal_token=removal_token)
            if document.get('unreadable'):
                return self._remove_unreadable(operation_id, removal_token=removal_token)
            if operation_id in self._active or operation_id in self._reserved or document['state'] not in _TERMINAL or self._worker_active(operation_id):
                raise ComfyExtensionError('Stop the owned preparation before removing its files')
            if removal_token != document['removal_token']:
                raise JobDocumentConflict('Preparation changed. Inspect it again before removal')
            self._update(operation_id, state='removing', message='Removing only preparation files')
            folder = self._folder(operation_id)
            if folder.exists():
                # Exact opaque child, already resolved and checked above.
                shutil.rmtree(folder)
            row = self.store.load(operation_id)
            self.store.delete(operation_id, expected_revision=row.revision,
                              command_id='extension-remove-'+uuid.uuid4().hex,
                              confirmation=f'delete:{operation_id}:{row.revision}')
            return {'operation_id': operation_id, 'removed': True, 'installed_extensions_preserved': True}

    def _remove_damaged(self, operation_id, *, removal_token):
        # Only for a record that failed the store's integrity check; the store discards it only if it
        # still fails the check now; then only this preparation's own folder goes.
        if operation_id in self._active or operation_id in self._reserved or self._worker_active(operation_id):
            raise ComfyExtensionError('Stop the owned preparation before removing its files')
        if removal_token != self._damaged_token(operation_id):
            raise JobDocumentConflict('Preparation changed. Inspect it again before removal')
        folder = self._folder(operation_id)
        try:
            self.store.load(operation_id)
        except JobDocumentIntegrityError:
            pass
        else:
            raise JobDocumentConflict('Preparation changed. Inspect it again before removal')
        # Folder first, record last: until the record is discarded the entry stays listed, so a
        # failed removal of either can be retried (with the folder already gone, only the record goes).
        if folder.exists():
            shutil.rmtree(folder)
        self.store.discard_damaged(SCHEMA, operation_id, operation_log=self.operation_log)
        return {'operation_id': operation_id, 'removed': True, 'installed_extensions_preserved': True}

    def _remove_unreadable(self, operation_id, *, removal_token):
        row = self.store.load(operation_id)
        if operation_id in self._active or operation_id in self._reserved or self._worker_active(operation_id):
            raise ComfyExtensionError('Stop the owned preparation before removing its files')
        if removal_token != self._unreadable_token(row):
            raise JobDocumentConflict('Preparation changed. Inspect it again before removal')
        folder = self._folder(operation_id)
        if folder.exists():
            shutil.rmtree(folder)
        self.store.delete(operation_id, expected_revision=row.revision,
                          command_id='extension-remove-'+uuid.uuid4().hex,
                          confirmation=f'delete:{operation_id}:{row.revision}')
        return {'operation_id': operation_id, 'removed': True, 'installed_extensions_preserved': True}

    def close(self, timeout=8):
        with self._lock:
            self._closed = True
            active = tuple(self._active.values())
            for cancel, _ in active:
                cancel.set()
        deadline = time.monotonic() + timeout
        for _, thread in active:
            thread.join(max(0, deadline-time.monotonic()))
        if any(thread.is_alive() for _, thread in active) or self._reserved:
            return False
        if self._owner_fd is not None:
            os.close(self._owner_fd)
            self._owner_fd = None
        return True
