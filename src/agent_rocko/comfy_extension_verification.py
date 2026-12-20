"""Observe declared node ownership in an exact, restarted Comfy worker.

This verifies import/registration and reviewed source files. It deliberately
does not claim that every node executes correctly or load any model weights.
"""
from __future__ import annotations

from collections.abc import Mapping
import json
import time

from .comfy_api import ComfyPrivateApiClient, ComfyPrivateInstance
from .comfy_extensions import ComfyExtensionError, ComfyExtensionInventory
from .comfy_workflow_runtime import MAX_COMFY_DISCOVERY_RESULTS
from .component_transaction import component_execution_lock


MAX_VERIFICATION_JOURNAL_BYTES = 64 * 1024 - 64


def _assert_latest_completed(publication, name, transaction_id, published_at):
    transactions = getattr(publication, 'transactions', None)
    if transactions is None or not transactions.is_dir():
        return
    for entry in transactions.glob('*.json'):
        other_id = entry.stem
        if other_id == transaction_id:
            continue
        try:
            other = publication._load(other_id)
        except Exception:
            continue
        if other.get('phase') != 'completed':
            continue
        other_plan = other.get('plan')
        if not isinstance(other_plan, Mapping) or other_plan.get('name') != name:
            continue
        other_published = other.get('published_at_ns', other.get('updated_at_ns', 0))
        if isinstance(other_published, int) and other_published >= published_at:
            raise ComfyExtensionError('Only the current completed installation can be verified')


def node_names(value):
    if (not isinstance(value, (list, tuple)) or not 1 <= len(value) <= 50
            or any(not isinstance(name, str) or not 1 <= len(name) <= 240
                   or name != name.strip() or any(ord(char) < 32 for char in name) for name in value)):
        raise ComfyExtensionError('Choose 1 to 50 exact node class names to verify')
    return sorted(set(value))


def verify_extension_nodes(directory, operation_id, transaction_id, instance_id, node_classes,
                           *, check_active=lambda: None, client_factory=ComfyPrivateApiClient):
    names = node_names(node_classes)
    if directory.extension_jobs is None:
        raise ComfyExtensionError('The exact source preparation is required for verification')
    publication = directory.extension_publication
    publication.assert_ready()
    journal = publication._load(transaction_id)
    if journal['phase'] != 'completed':
        raise ComfyExtensionError('Only the current completed installation can be verified')
    plan = journal['plan']
    published_at = journal.get('published_at_ns', journal['updated_at_ns'])
    _assert_latest_completed(publication, plan['name'], transaction_id, published_at)

    def observe_worker():
        check_active()
        worker = directory.lifecycle.get(instance_id)
        if (worker is None or worker.definition.capability_id != 'comfy.workflows'
                or worker.state not in {'ready', 'loaded', 'busy'} or worker.process is None
                or directory._resource_receipt(worker) is None):
            raise ComfyExtensionError('Choose an exact ready, resource-owned Comfy instance')
        if (worker.process.registered_at_ns <= published_at or worker.ready_observed_at_ns is None
                or worker.ready_observed_at_ns <= published_at):
            raise ComfyExtensionError('Restart this Comfy instance after the extension installation before verifying it')
        return worker

    with directory.extension_jobs.reserve(operation_id) as (prepared, _source):
        component = plan['component']
        if (prepared['repository'] != component['repository'] or prepared['commit'] != component['commit']
                or prepared['tree_sha256'] != component['tree_sha256']
                or publication._installed(plan['name']) != component):
            raise ComfyExtensionError('The prepared source does not match the current installed component')
        enabled = publication.inventory.root/plan['name']
        if not enabled.exists() or (publication.inventory.root/(plan['name']+'.disabled')).exists():
            raise ComfyExtensionError('Enable the installed extension and start Comfy before verification')
        files = ComfyExtensionInventory._tree(enabled, check_active=check_active)
        actual = {row[0]: (row[1], row[2]) for row in files if isinstance(row[1], int)}
        for row in prepared['files']:
            if actual.get(row['path']) != (row['size_bytes'], row['sha256']):
                raise ComfyExtensionError('An installed source file changed; review or repair the extension before verifying it')
        worker = observe_worker()
        identity = (worker.generation, worker.process.pid, worker.process.process_start_token)
        instance = ComfyPrivateInstance(worker.worker_id, worker.worker_id, worker.definition.host,
                                       worker.definition.port, worker.generation)
        inventory = client_factory(instance, timeout_seconds=10).object_info()
        if not isinstance(inventory, Mapping) or len(inventory) > MAX_COMFY_DISCOVERY_RESULTS:
            raise ComfyExtensionError('The live Comfy node inventory exceeds its bounds')
        module = 'custom_nodes.'+plan['name']
        rows = []
        for name in names:
            record = inventory.get(name)
            origin = record.get('python_module') if isinstance(record, Mapping) else None
            if origin is not None and (not isinstance(origin, str) or len(origin) > 512):
                raise ComfyExtensionError('Comfy returned an invalid node module identity')
            status = 'missing' if record is None else 'ownership_unknown' if origin is None else 'available' if origin == module else 'different_extension'
            rows.append({'class_type': name, 'status': status, 'python_module': origin})
        result = {'transaction_id': transaction_id, 'component_id': component['component_id'],
                  'instance_id': worker.worker_id, 'instance_generation': worker.generation,
                  'process_start_token': worker.process.process_start_token,
                  'checked_at_ns': time.time_ns(), 'source_files_matched': True,
                  'additional_file_count': len(actual)-len(prepared['files']), 'nodes': rows,
                  'all_nodes_available': all(row['status'] == 'available' for row in rows),
                  'loads_weights': False, 'node_execution_tested': False}
        # Serialize receipt publication with rollback/update and recheck the
        # exact worker after the network observation. No stale success can
        # revive a rolled-back journal or attach to a replacement process.
        with component_execution_lock(publication.root):
            publication.assert_ready()
            current = observe_worker()
            if (current.generation, current.process.pid, current.process.process_start_token) != identity:
                raise ComfyExtensionError('Comfy restarted during verification; inspect the new instance')
            current_journal = publication._load(transaction_id)
            if current_journal['phase'] != 'completed' or publication._installed(plan['name']) != component:
                raise ComfyExtensionError('The extension changed during verification')
            _assert_latest_completed(publication, plan['name'], transaction_id, published_at)
            current_journal['published_at_ns'] = published_at
            current_journal['verification'] = result
            candidate_size = len(
                json.dumps(
                    {**current_journal, 'phase': 'completed', 'updated_at_ns': time.time_ns()},
                    indent=2,
                    sort_keys=True,
                ).encode('utf-8')
            )
            if candidate_size > MAX_VERIFICATION_JOURNAL_BYTES:
                raise ComfyExtensionError(
                    'The verification receipt exceeds the publication journal size limit; verify fewer node class names'
                )
            publication._save(current_journal, 'completed')
        return result
