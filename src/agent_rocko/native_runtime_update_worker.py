"""One exact native package installation inside its owned process boundary."""
import json
import hashlib
import os
from pathlib import Path
import signal
import re
import subprocess
import sys
import tempfile
import time

class ParentOwnedProbe:
    """Exact no-model probes inherit the installer's bounded process group."""
    def __init__(self, receipt):
        self.receipt = receipt

    def verify(self, executable, arguments, *, expected_stdout_utf8, timeout_seconds, phase):
        if (phase not in {'prepared', 'committed'} or executable.is_symlink()
                or not executable.is_file() or os.getpgrp() != os.getpid()):
            raise ValueError('Native probe lacks its contained parent')
        with tempfile.TemporaryFile() as output:
            process = subprocess.Popen([str(executable), *arguments], cwd=executable.parent,
                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, shell=False)
            try:
                deadline = time.monotonic() + timeout_seconds
                while process.poll() is None:
                    if time.monotonic() >= deadline or os.fstat(output.fileno()).st_size > 65536:
                        raise RuntimeError('Native probe exceeded its bound')
                    time.sleep(.05)
                output.seek(0)
                actual = output.read(65537)
                if process.returncode != 0 or actual != expected_stdout_utf8:
                    raise ValueError('Native probe differs from the qualified lock')
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=2)
        digest = hashlib.sha256(actual).hexdigest()
        return {'status': 'passed', 'phase': phase, 'lease_id': self.receipt.lease_id,
                'fencing_token': self.receipt.fencing_token, 'output_bytes': len(actual),
                'output_sha256': digest, 'process_log_sha256': digest,
                'command_sha256': hashlib.sha256(json.dumps([str(executable), *arguments]).encode()).hexdigest()}


def main(argv=None):
    from .bounded_json import read_bounded_json
    from .native_cli_runtime import write_document
    from .native_component_product import NativeComponentProductService
    from .harness_bootstrap import global_resource_broker_from_environment
    from .global_resource_contracts import GlobalResourceLeaseReceipt
    from .process_identity import observe_process_identity

    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        raise ValueError('Expected an exact request and result path')
    request, result = (Path(value).absolute() for value in args)
    root = Path(os.environ['AR_STATE_ROOT']).absolute() / 'jobs/runtime-updates'
    if (request.parent != root or result.parent != root or root.resolve() != root
            or request.is_symlink() or result.is_symlink()
            or request.suffix != '.json' or result.suffix != '.json'):
        raise ValueError('Native update files escaped their owned state directory')
    value = read_bounded_json(request, max_bytes=256 * 1024)
    fields = {'component_id', 'reviewed_bundle', 'operation_id', 'timeout_seconds', 'parent_receipt'}
    if 'prepared_review_sha256' in value or 'accepted_license_sha256' in value:
        fields |= {'prepared_review_sha256', 'accepted_license_sha256'}
    if set(value) != fields:
        raise ValueError('Invalid native update request')
    operation = value['operation_id']
    if (not isinstance(operation, str) or not re.fullmatch(r'runtime-update-[0-9a-f]{40}', operation)
            or request.name != operation + '.request.json' or result.name != operation + '.result.json'):
        raise ValueError('Native update file identity differs from its operation')
    def cancelled(*_args):
        raise RuntimeError('Native update cancellation requested')
    signal.signal(signal.SIGTERM, cancelled)
    manager = NativeComponentProductService.from_environment()
    receipt = GlobalResourceLeaseReceipt.from_dict(value['parent_receipt'])
    resource = global_resource_broker_from_environment(state_root=manager.state_root, log_root=manager.log_root)
    live = resource.broker.lease_view(receipt.lease_id)
    if (live.status != 'active' or live.receipt != receipt
            or receipt.request.operation_id != operation or receipt.request.workload_kind != 'system'
            or receipt.request.owner_instance_id != resource.configuration.owner_instance_id
            or receipt.request.requested.process_slots < 2 or os.getpgrp() != os.getpid()):
        raise ValueError('Native update lacks its exact active parent resource receipt')
    identity = observe_process_identity(os.getpid(), observed_at_ns=max(1, time.time_ns()))
    deadline = time.monotonic() + 2
    while True:
        bindings = resource.broker.process_bindings(active_only=True, lease_id=receipt.lease_id)
        if any(row.pid == os.getpid() and row.process_start_token == identity.process_start_token
               and row.process_group_id == os.getpid() for row in bindings):
            break
        if time.monotonic() >= deadline:
            raise ValueError('Native update process is not bound to its parent resource receipt')
        time.sleep(.05)
    if value['reviewed_bundle'].get('schema_version') == 3:
        from .optional_native_installation import install_current_native
        outcome = install_current_native(value, manager=manager, resource=resource,
            parent_receipt=receipt, parent_probe=ParentOwnedProbe(receipt), jobs_root=root)
    else:
        installed = manager.install(value['component_id'], value['reviewed_bundle'], confirmed=True,
            operation_id=value['operation_id'], timeout_seconds=value['timeout_seconds'],
            _parent_probe=ParentOwnedProbe(receipt))
        outcome = {'schema_version': 1, 'operation_id': value['operation_id'],
            'installation_receipt': installed.as_dict()}
    write_document(result, outcome)
    print(json.dumps({'completed': True, 'operation_id': value['operation_id']}), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
