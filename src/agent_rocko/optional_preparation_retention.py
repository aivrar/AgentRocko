"""Discard orphaned preparations only while the owning updater is idle.

Selections, installed versions, referenced reviews and uncertain process/repair
claims are retained. This is cache cleanup, never an implicit engine uninstall.

Source350 (baby step 8): collect_superseded also removes engine releases the engine's selection has moved past.
"""
import logging
import os
import re
from contextlib import ExitStack

from .component_transaction import (ComponentDriverError, ComponentExecutionLockBusy, ComponentTransactionError,
                                    remove_managed_directory)
from .contract_spine.json_value import thaw_json_value
from .native_component_usage import NativeComponentInUse, native_component_mutation_guard
from .job_document_store import MAX_JOB_DOCUMENT_ENUMERATION_PAGE
from .log_failure_note import note_failure
from .harness_settings import OLD_ENGINE_COPIES_RANGE as KEEP_SUPERSEDED_RANGE  # Source350a F3: the setting's range.

_SCOPE = re.compile('[0-9a-f]{64}')
# A superseded release is renamed to this before it is deleted, so a stop part-way never leaves a half-deleted
# release under its own name. The next sweep finishes any such folder.
_REMOVING = '.superseded-removing-'


def collect_uninstalled(releases):
    protected = set()
    for store, schema in ((releases.store,'components.prepared-optional-release'),
            (releases.store,'components.optional-pack-review'),(releases.scopes.store,'components.selected-release')):
        cursor = None
        for _ in range(32):
            rows = store.enumerate_current(document_schema=schema,limit=MAX_JOB_DOCUMENT_ENUMERATION_PAGE,
                after_document_id=cursor)
            for row in rows:
                value=thaw_json_value(row.document)
                if not isinstance(value,dict) or (value.get('scope_id') is not None and
                        (not isinstance(value['scope_id'],str) or re.fullmatch('[0-9a-f]{64}',value['scope_id']) is None)):
                    raise ValueError('Retention reference inventory is invalid')
                protected.add(value.get('scope_id'))
            if len(rows)<MAX_JOB_DOCUMENT_ENUMERATION_PAGE:
                break
            cursor=rows[-1].document_id
        else:
            raise ValueError('Retention requires a complete bounded reference inventory')
    directories = sorted(releases.scopes.root.iterdir())
    if len(directories)>4096:
        raise ValueError('Retention scope inventory exceeds its bounded scan')
    removed=[]
    for directory in directories:
        scope = directory.name
        if not re.fullmatch('[0-9a-f]{64}',scope) or scope in protected:
            continue
        try:
            body, checked = releases.scopes.read(scope)
            component=body['component_id']
            with ExitStack() as guards:
                guards.enter_context(native_component_mutation_guard(releases.scopes.root,component))
                current=releases.scopes.selected(component)
                if current is not None and current['scope_id']==scope:
                    continue
                # A claim survives a controller crash and must never be guessed
                # stale. The same fence protects incomplete installation work.
                with native_component_mutation_guard(checked/'runtime',component):
                    state=releases.scopes.authority(scope).observe()['components'].get(component,{})
                    if state.get('status') not in {None,'absent','failed'}:
                        continue
                # No selected loader can enter while the selection fence is
                # held. Release the inner descriptor before Windows deletion.
                remove_managed_directory(checked,releases.scopes.root)
                removed.append(scope)
        except (OSError,ValueError,ComponentDriverError) as error:
            if not isinstance(error, NativeComponentInUse):  # An engine in use keeps it: normal, not a failure.
                note_failure('optional_preparation.retained',
                             'An unneeded downloaded preparation was kept because its ownership or recovery state '
                             'could not be confirmed.',
                             component='optional_preparation_retention', error=error,
                             code='optional_preparation.kept_uncertain', correlation={'scope_id': scope})
            logging.getLogger(__name__).info('Retaining preparation with uncertain ownership or recovery: %.64s',scope)
    return removed


def collect_superseded(releases, *, keep=0, component_id=None, cancelled=lambda: False, log=None):
    """Remove the releases each engine's selection has moved past. Returns one row per release looked at.

    A release is superseded when its engine's selection names another, real release; the selected release, and every
    release of an engine with no selection, stay (collect_uninstalled keeps that rule). Also kept:
    - a release a saved review can still switch on: its prepared or license-review row's review was taken at the
      selection's current revision (an install waiting to be switched on, or a requested switch back);
    - the newest `keep` superseded releases of each engine, by when they were prepared.
    Removal takes the same fences as collect_uninstalled: the engine's selection fence, then the release's own use
    claims, install lock and pending maintenance. A fence that refuses leaves the release for the next sweep; a claim
    is never guessed stale. The caller holds the update slot, so no install runs meanwhile.
    Rows name the engine, the release's first 8 characters and bytes, never a path."""
    if type(keep) is not int or not KEEP_SUPERSEDED_RANGE[0] <= keep <= KEEP_SUPERSEDED_RANGE[1]:
        raise ValueError('Superseded copies to keep is out of range')
    note = log if callable(log) else (lambda row: None)
    scopes = releases.scopes
    results = []
    entries = sorted(scopes.root.iterdir())
    if len(entries) > 4096:
        raise ValueError('Superseded release scan exceeds its bound')
    for entry in entries:  # Finish removals a stop interrupted; they were superseded when renamed.
        if entry.name.startswith(_REMOVING) and _SCOPE.fullmatch(entry.name[len(_REMOVING):]):
            if cancelled():
                return results
            results.append(_note(note, _finish_removal(scopes.root, entry, None, entry.name[len(_REMOVING):])))
    switchable = _switchable_scopes(releases)
    by_engine = {}
    for entry in entries:
        if not _SCOPE.fullmatch(entry.name):
            continue
        try:
            body, directory = scopes.read(entry.name)
        except (OSError, ValueError, ComponentTransactionError):
            continue  # Not a readable release: collect_uninstalled's rule, not this one.
        if component_id is None or body['component_id'] == component_id:
            by_engine.setdefault(body['component_id'], []).append((entry.name, directory))
    for engine, rows in sorted(by_engine.items()):
        try:
            selected = scopes.selected(engine)
        except (OSError, ValueError, ComponentTransactionError):
            results.append(_note(note, {'engine': engine, 'release': None, 'outcome': 'kept',
                                           'reason': 'selection_unreadable'}))
            continue
        if selected is None:
            continue
        candidates = []
        for scope, directory in rows:
            if scope == selected['scope_id'] or scope in switchable:
                continue
            try:
                prepared_at = (directory / 'prepared.json').stat().st_mtime_ns
            except OSError:
                continue
            candidates.append((prepared_at, scope, directory))
        candidates.sort(reverse=True)  # Newest first: the kept copies are the latest ones.
        for prepared_at, scope, directory in candidates[keep:]:
            if cancelled():
                return results
            results.append(_note(note, _remove_superseded(releases, engine, scope, directory)))
    return results


def _note(note, row):
    try:
        note(row)
    except Exception:  # A log row that can't be written never stops or undoes a removal.
        logging.getLogger(__name__).warning('Superseded release row was not logged: %.64s', row.get('engine'))
    return row


def _switchable_scopes(releases):
    """Releases a saved review can still switch on: named by a prepared or license-review row whose review was taken
    at the engine's current selection revision. A row that can't be read protects its release."""
    from .optional_native_releases import _REF
    protected, revisions = set(), {}
    for schema in ('components.prepared-optional-release', 'components.optional-pack-review'):
        cursor = None
        for _ in range(32):
            rows = releases.store.enumerate_current(document_schema=schema, limit=MAX_JOB_DOCUMENT_ENUMERATION_PAGE,
                                                    after_document_id=cursor)
            for row in rows:
                value = thaw_json_value(row.document)
                scope = value.get('scope_id') if isinstance(value, dict) else None
                if not isinstance(scope, str) or not _SCOPE.fullmatch(scope):
                    continue
                match = _REF.fullmatch(value.get('review_reference') or '')
                if match is None:
                    protected.add(scope)
                    continue
                try:
                    review = releases.store.load('optional-review-' + match[1])
                except KeyError:
                    continue  # Its review is gone: nothing can switch this release on from this row.
                try:
                    review = thaw_json_value(review.document)
                    engine = review['preparation']['release']['component_id']
                    if engine not in revisions:
                        revisions[engine] = releases.scopes.selection_revision(engine)
                    if review.get('selection_revision') == revisions[engine]:
                        protected.add(scope)
                except (KeyError, OSError, TypeError, ValueError, ComponentTransactionError):
                    protected.add(scope)
            if len(rows) < MAX_JOB_DOCUMENT_ENUMERATION_PAGE:
                break
            cursor = rows[-1].document_id
        else:
            raise ValueError('Superseded release sweep requires a complete bounded reference inventory')
    return protected


def _refusal(error, runtime, engine):
    """The fence's own reason, from the error's type and the claim folder, never from its message text."""
    if isinstance(error, ComponentExecutionLockBusy) or isinstance(error.__cause__, ComponentExecutionLockBusy):
        return 'busy'
    if isinstance(error, NativeComponentInUse):
        uses = runtime / '.component-runtime-use' / engine / 'uses'
        try:
            return 'in_use' if uses.is_dir() and next(uses.iterdir(), None) is not None else 'maintenance'
        except OSError:
            return 'maintenance'
    return 'unreadable'


def _tree_bytes(directory):
    total = 0
    for root, _, names in os.walk(directory, followlinks=False):
        for name in names:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


def _remove_superseded(releases, engine, scope, directory):
    """Order (Source350a F1, F5, F6): selection fence, selection re-read, reviews re-read, the release's own fence,
    rename, both fences left, then the bytes counted and the folder deleted. Nothing slow runs under a fence."""
    scopes = releases.scopes
    row = {'engine': engine, 'release': scope[:8]}
    runtime = directory / 'runtime'
    target = scopes.root / (_REMOVING + scope)
    try:
        with native_component_mutation_guard(scopes.root, engine):
            current = scopes.selected(engine)
            if current is None or current['scope_id'] == scope:
                return {**row, 'outcome': 'kept', 'reason': 'selection_changed'}
            # F5: a review saved after the sweep's inventory is seen here, right before the rename.
            if scope in _switchable_scopes(releases):
                return {**row, 'outcome': 'kept', 'reason': 'review_current'}
            with native_component_mutation_guard(runtime, engine):
                # F6: renamed while both fences are held. No claim, install lock or pending maintenance is on it, and
                # a load that resolved it earlier finds no folder at the old name and is refused (a claim never
                # recreates its runtime folder: native_component_usage._use_lock(existing=True)).
                if target.exists() or target.is_symlink():
                    return {**row, 'outcome': 'kept', 'reason': 'unreadable'}
                os.rename(directory, target)
    except (OSError, ValueError, ComponentTransactionError) as error:
        return {**row, 'outcome': 'kept', 'reason': _refusal(error, runtime, engine)}
    return _finish_removal(scopes.root, target, engine, scope)


def _finish_removal(root, target, engine, scope, size=None):
    row = {'engine': engine, 'release': scope[:8]}
    try:
        if size is None:
            size = _tree_bytes(target)
        remove_managed_directory(target, root)
    except (OSError, ComponentTransactionError):
        return {**row, 'outcome': 'kept', 'reason': 'unreadable', 'finishing': True}
    return {**row, 'outcome': 'removed', 'bytes': size, **({'finishing': True} if engine is None else {})}
