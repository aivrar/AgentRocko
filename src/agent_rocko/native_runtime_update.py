"""Reuse process containment to cancel a long native install without detaching it."""
import json
import os
from pathlib import Path
import time

from .bounded_json import read_bounded_bytes, read_bounded_json
from .group_launch import base_interpreter
from .global_resource_contracts import GLOBAL_RESOURCE_SCHEMA_VERSION, GlobalResourceRequest
from .native_cli_runtime import write_document
from .native_component_installation import NativeComponentInstallationReceipt
from .resource_contracts import AdmissionClass, ResourceVector
from .python_release_preparation import PACK_PREPARATION_RECIPES
from .resource_governed_native_process import ResourceGovernedNativeProcessRunner


def native_build_jobs(allocation, *, planning_ram_per_job=2 * 1024**3,
                      requested_ram_per_job=1536 * 1024**2):
    """Scale within the existing half-CPU policy and batch reserve buckets."""
    total = allocation.total

    def batch_room(field):
        return max(0, getattr(total, field)
            - getattr(allocation.interactive_reserve, field)
            - getattr(allocation.recovery_reserve, field))

    # One job remains the minimum request. If even that cannot fit, ordinary
    # broker admission refuses it before a worker starts, as for other installs.
    return max(1, min(128, total.cpu_millicores // 2000,
        total.ram_bytes // planning_ram_per_job,
        batch_room('cpu_millicores') // 1000,
        max(0, batch_room('ram_bytes') - 512 * 1024**2) // requested_ram_per_job,
        max(0, batch_room('process_slots') - 4) // 4))


class NativeRuntimeUpdate:
    def __init__(self, composition, *, latest_releases=None):
        self.composition = composition
        self.latest_releases = latest_releases

    def command(self, request, result):
        return [base_interpreter(), '-I', '-B', '-m', 'agent_rocko.native_runtime_update_worker', str(request),
                str(result)]

    def assert_stopped(self, job_id):
        if any(view.receipt.request.operation_id == job_id
               for view in self.composition.resource_broker.active_leases()):
            raise RuntimeError('Native update resource cleanup remains pending')

    def _admit(self, lease, cancellation):
        # A busy observer has admitted nothing and started no installer. Let
        # that short check finish, then request a fresh admission with the same
        # identity. Never retry a process, uncertain outcome, or real pressure.
        for delay in (0, 0.25, 0.5, 1.0, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0):
            if cancellation.is_set() or (delay and cancellation.wait(delay)):
                raise RuntimeError('Native installation cancelled before resource admission; no installer started')
            outcome = self.composition.resource_broker.admit(lease, now_ns=time.time_ns())
            if (outcome.admitted or outcome.receipt is not None
                    or not isinstance(outcome.reason, str)
                    or not outcome.reason.startswith('host_pressure_sampling:')):
                return outcome
        return outcome

    def __call__(self, job_id, request, cancellation, root):
        composition = self.composition
        config = composition.resource_configuration
        if config is None or composition.resource_broker is None:
            raise RuntimeError('Native background installation needs resource admission')
        # Bundled installs keep the light control/probe profile. A saved current-
        # source review gets explicit build/download resources when required.
        budget = composition.resource_broker.budget.total
        resource = ResourceVector(max(100, min(1000, budget.cpu_millicores // 4)),
                                  256 * 1024**2, 2, 0, 0, {})
        latest = request['reviewed_bundle'].get('schema_version') == 3
        if latest:
            if self.latest_releases is None:
                raise RuntimeError('Current upstream installation service is unavailable')
            reviewed = self.latest_releases.validate_bundle(request['reviewed_bundle'], request['component_id'], owner_id='user')
            prepared_scope = self.latest_releases.prepared(request['reviewed_bundle']['upstream_review']['review_reference'], owner_id='user')
            compile_required = reviewed['preparation']['may_compile'] and prepared_scope is None
            if prepared_scope is None and budget.network_receive_bytes_per_second <= 0:
                raise RuntimeError('Current optional downloads need configured network receive capacity')
            jobs = native_build_jobs(composition.resource_broker.budget) if compile_required else 1
            resource = ResourceVector(jobs * 1000 if compile_required else resource.cpu_millicores,
                jobs * 1536 * 1024**2 + 512 * 1024**2 if compile_required else 512 * 1024**2,
                jobs * 4 + 4 if compile_required else 4,
                min(budget.io_read_bytes_per_second, 32 * 1024**2),
                min(budget.io_write_bytes_per_second, 32 * 1024**2), {},
                network_receive_bytes_per_second=min(budget.network_receive_bytes_per_second, 32 * 1024**2))
        if latest and compile_required and reviewed['preparation']['recipe'] in ('tqllm-cmake', 'maya-cmake'):
            jobs = native_build_jobs(composition.resource_broker.budget,
                planning_ram_per_job=6 * 1024**3, requested_ram_per_job=3 * 1024**3)
            resource = ResourceVector(jobs * 1000, jobs * 3 * 1024**3 + 512 * 1024**2, jobs * 4 + 4,
                resource.io_read_bytes_per_second, resource.io_write_bytes_per_second, {},
                network_receive_bytes_per_second=resource.network_receive_bytes_per_second)
        if latest and not compile_required and reviewed['preparation']['recipe'] in PACK_PREPARATION_RECIPES:
            resource = ResourceVector(max(500, min(2000, budget.cpu_millicores // 4)), 2 * 1024**3, 8,
                resource.io_read_bytes_per_second, resource.io_write_bytes_per_second, {},
                network_receive_bytes_per_second=resource.network_receive_bytes_per_second)
        timeout = request['timeout_seconds']
        lease = GlobalResourceRequest(GLOBAL_RESOURCE_SCHEMA_VERSION, job_id, job_id, job_id,
            'system', config.owner_instance_id, AdmissionClass('batch'), resource,
            time.time_ns(), (timeout + 15) * 10**9, 250, True)
        native_request = root / (job_id + '.request.json')
        result = root / (job_id + '.result.json')
        if native_request.is_symlink() or result.exists() or result.is_symlink():
            raise RuntimeError('Native update files already exist; inspect the previous operation')
        body = {key: request[key] for key in ('component_id', 'reviewed_bundle', 'timeout_seconds')}
        if request.get('prepared_review_sha256') is not None:
            body.update(prepared_review_sha256=request['prepared_review_sha256'], accepted_license_sha256=request['accepted_license_sha256'])
        body['operation_id'] = job_id
        if len(json.dumps(body).encode()) > 32 * 1024:
            raise ValueError('Native update review exceeds its bound')
        admitted = self._admit(lease, cancellation)
        if not admitted.admitted or admitted.receipt is None:
            logger = getattr(composition, 'operation_log', None)
            if logger is not None:
                logger.emit(level='WARNING', event_type='components.native.resource_refused',
                    component='native-runtime-update', message='Native installation resource admission refused',
                    correlation={'operation_id': job_id, 'component_id': request['component_id']},
                    details={'reason': admitted.reason}, outcome='refused', durable=True)
            raise RuntimeError('Native update resource admission refused; no installer started: ' + str(admitted.reason))
        receipt = admitted.receipt
        dispatched = False
        try:
            body['parent_receipt'] = receipt.as_dict()
            write_document(native_request, body)
            runner = ResourceGovernedNativeProcessRunner(composition.resource_broker,
                composition.log_root / 'components/runtime-updates', max_log_bytes=65536,
                containment=composition.containment)
            arguments = self.command(native_request, result)
            # The process runner intentionally strips AR_* from inheritance.
            # Pass only this owner's portable roots and resource configuration,
            # never account settings or the caller's arbitrary environment.
            environment = {key: str(Path(os.environ[key]).absolute()) for key in (
                'AR_COMPONENT_ROOT', 'AR_CACHE_ROOT', 'AR_GLOBAL_RESOURCE_CONFIG',
                'AGENT_ROCKO_SOURCE_UPDATE_ROOT') if key in os.environ}
            # The payload home settings travel verbatim: the folder may be a
            # Windows or POSIX path and the address is a URL, so neither is
            # resolved here; payload_home reads them as it always does.
            environment.update({key: os.environ[key] for key in (
                'AR_PAYLOAD_FOLDER', 'AR_PAYLOAD_ADDRESS', 'AR_PAYLOAD_HOME') if key in os.environ})
            from .host_resource_pressure import windows_host_observer_environment
            environment.update(windows_host_observer_environment())
            environment.update(AR_STATE_ROOT=str(composition.state_root),
                AR_LOG_ROOT=str(composition.log_root), AR_ENABLE_GLOBAL_RESOURCE_BROKER='1',
                AR_GLOBAL_RESOURCE_DATABASE=str(composition.resource_broker.database_path))
            dispatched = True
            run = runner.run_admitted(receipt, arguments, cwd=composition.state_root,
                                     timeout_seconds=timeout, cancellation=cancellation,
                                     environment_overrides=environment)
        except BaseException:
            # The process runner owns cleanup after attachment. Its uncertainty
            # must retain its lease. Only release a never-attached admission here.
            if not dispatched:
                composition.resource_broker.release(lease_id=receipt.lease_id,
                    fencing_token=receipt.fencing_token, owner_instance_id=receipt.request.owner_instance_id,
                    operation_id=receipt.request.operation_id, now_ns=time.time_ns(), reason='native_update_not_started')
            raise
        if run.status != 'completed':
            detail = ''
            log_path = getattr(run, 'log_path', None)
            if isinstance(log_path, (str, Path)):
                try:
                    raw = read_bounded_bytes(Path(log_path), max_bytes=65536).decode('utf-8', errors='replace')
                    lines = [line.strip() for line in raw.splitlines() if line.strip()]
                    if lines:
                        detail = ' | '.join(lines[-4:])[-400:]
                except Exception:
                    detail = ''
            logger = getattr(composition, 'operation_log', None)
            if logger is not None:
                logger.emit(
                    level='WARNING',
                    event_type='components.native.install_failed',
                    component='native-runtime-update',
                    message='Native installer worker failed; inspect the bounded worker error tail before retrying.',
                    correlation={'operation_id': job_id, 'component_id': request['component_id']},
                    details={
                        'status': run.status,
                        'returncode': getattr(run, 'returncode', None),
                        'log_sha256': getattr(run, 'log_sha256', None),
                        'worker_error_tail': detail or None,
                    },
                    outcome='failed',
                    durable=True,
                )
            suffix = f' ({detail})' if detail else ''
            raise RuntimeError('Native installer stopped; inspect its exact component transaction before retrying' + suffix)
        python_runtime = latest and reviewed['preparation']['recipe'] in PACK_PREPARATION_RECIPES
        result_bound = 1024**2 if python_runtime else 65536
        if result.is_symlink() or os.path.getsize(result) > result_bound:
            raise ValueError('Native result file is invalid')
        value = read_bounded_json(result, max_bytes=result_bound)
        if python_runtime:
            from .optional_python_installation import validate_current_python_result
            return validate_current_python_result(value, releases=self.latest_releases, reviewed=reviewed,
                reference=request['reviewed_bundle']['upstream_review']['review_reference'], operation_id=job_id, request=request)
        fields = {'schema_version', 'operation_id', 'installation_receipt'}
        if latest:
            fields |= {'selected_release', 'components'}
        if (set(value) != fields or value['schema_version'] != (2 if latest else 1)
                or value['operation_id'] != job_id
                or value['installation_receipt'].get('component_id') != request['component_id']):
            raise ValueError('Native installation result differs from its request')
        checked = NativeComponentInstallationReceipt(**value['installation_receipt'])
        if checked.operation_id != job_id:
            raise ValueError('Native receipt operation differs')
        if latest:
            selection = value['selected_release']
            source = reviewed['preparation']['release']
            if (not isinstance(selection, dict) or set(selection) != {'scope_id', 'component_id', 'version', 'revision', 'activated'}
                    or selection['component_id'] != source['component_id'] or selection['version'] != source['version']
                    or selection['revision'] != source['revision'] or type(selection['activated']) is not bool):
                raise ValueError('Native selected release differs from the reviewed source')
            scopes = self.latest_releases.scopes
            prepared, _ = scopes.read(selection['scope_id'])
            if prepared['lock_sha256'] != checked.qualified_lock_sha256:
                raise ValueError('Native receipt does not identify its prepared release')
            current = scopes.selected(source['component_id'])
            activated = current is not None and current['scope_id'] == selection['scope_id']
            if activated != selection['activated']:
                raise ValueError('Native activation result differs from current selection')
            expected_phases = {'updated', 'current'} if activated else {'deferred'}
            components = value['components']
            if (not isinstance(components, list) or len(components) != 1
                    or set(components[0]) != {'component_id', 'update_phase'}
                    or components[0]['component_id'] != source['component_id']
                    or components[0]['update_phase'] not in expected_phases):
                raise ValueError('Native activation phase is invalid')
        return value
