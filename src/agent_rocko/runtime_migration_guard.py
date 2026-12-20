"""Quiesce the existing component/SDK owners during runtime-disk migration.

The caller already holds the supervisor lock. This guard does not recover jobs,
expire runtime claims, install components or change selected releases.
"""
from contextlib import ExitStack, contextmanager
import json
import os
import re

from .runtime_storage import plain, require
from .source_tree_identity import _read
from .component_transaction import component_execution_lock, ComponentTransactionJournalStore
from .native_component_usage import native_component_mutation_guard
from .native_cli_runtime import NativeCliRuntimeStore
from .claude_sdk_runtime import ClaudeSdkRuntimeStore, CodexSdkRuntimeStore
from .optional_components import load_optional_component_catalog


def pending_transactions(state):
    require(all(row['phase'] in {'completed', 'rolled_back'}
        for row in ComponentTransactionJournalStore(state).list()),
        'component installation or recovery must finish before runtime migration')


@contextmanager
def _job_owner(root, schema, terminal):
    from .harness_event_store import _try_lock_descriptor
    from .job_document_store import DurableJobDocumentStore
    root = plain(root)
    root.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(plain(root / '.owner'), os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        require(_try_lock_descriptor(descriptor), 'a component update controller is still running')
        path = root / 'jobs.sqlite3'
        if path.exists():
            plain(path)
            store = DurableJobDocumentStore(path)
            cursor, count = None, 0
            while True:
                rows = store.enumerate_current(document_schema=schema, after_document_id=cursor, limit=32)
                count += len(rows)
                require(count <= 4096, 'component job inventory exceeds migration bound')
                require(all(row.document['state'] in terminal for row in rows),
                    'component setup or update jobs still need completion or recovery')
                if len(rows) < 32:
                    break
                cursor = rows[-1].document_id
        yield
    finally:
        os.close(descriptor)


@contextmanager
def quiesce(state, *, catalog=None, runtime_sources=None):
    state = plain(state)
    catalog = load_optional_component_catalog() if catalog is None else catalog
    components = sorted({row['id'] for row in catalog['components']})
    require(0 < len(components) <= 256, 'component inventory exceeds migration bound')
    from .runtime_storage import TARGETS
    sources = {} if runtime_sources is None else runtime_sources
    require(set(sources) <= set(TARGETS), 'unknown migration lease root')
    def source(key, default):
        return plain(sources.get(key, default))
    with ExitStack() as stack:
        stack.enter_context(component_execution_lock(state / 'components', blocking=False))
        stack.enter_context(_job_owner(state / 'jobs/component-setup', 'components.setup',
            {'completed', 'failed', 'cancelled', 'interrupted'}))
        stack.enter_context(_job_owner(state / 'jobs/runtime-updates', 'components.runtime-update',
            {'completed', 'failed', 'cancelled', 'interrupted', 'deferred'}))
        pending_transactions(state)
        roots = (source('components', state / 'components/runtime'),
            source('releases', state / 'component-updates/releases'))
        for root in roots:
            plain(root)
            for component in components:
                stack.enter_context(native_component_mutation_guard(root, component))
        # Scoped releases own their own execution lock and pending journals.
        scopes = roots[1]
        if scopes.exists():
            from itertools import islice
            entries = list(islice(scopes.iterdir(), 4097))
            require(len(entries) <= 4096, 'release inventory exceeds migration bound')
            for directory in sorted(entries):
                if not re.fullmatch('[0-9a-f]{64}', directory.name):
                    continue
                plain(directory)
                body = json.loads(_read(directory / 'prepared.json', 8 * 1024 * 1024))
                from .optional_release_scopes import _digest
                require(isinstance(body, dict) and _digest(body) == directory.name
                    and body.get('component_id') in components,
                    'scoped runtime ownership is invalid')
                stack.enter_context(component_execution_lock(directory / 'state/components', blocking=False))
                pending_transactions(directory / 'state')
                stack.enter_context(native_component_mutation_guard(directory / 'runtime', body['component_id']))
        cli = NativeCliRuntimeStore(state)
        cli.root = source('sdk_runtimes', cli.root)
        for component in ('cli.codex', 'cli.grok', 'cli.antigravity'):
            stack.enter_context(cli.lock(component, writer=True, update=True))
            stack.enter_context(cli.lock(component, writer=True))
        for sdk in (ClaudeSdkRuntimeStore(state), CodexSdkRuntimeStore(state)):
            sdk.root = source('sdk_runtimes', sdk.root.parent) / sdk.folder
            stack.enter_context(sdk.lock(writer=True, update=True))
            stack.enter_context(sdk.lock(writer=True))
        yield
