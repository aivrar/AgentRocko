"""Reviewed application source -> stopped guardian update -> owned task result.

Only one exact update may be outstanding. The existing delivery loop advances
it; no updater subprocess or arbitrary source path is exposed to the model.
"""
from collections.abc import Mapping
from dataclasses import dataclass, field, InitVar
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import threading
import time

from .harness_event_store import HarnessEventSpec, HarnessExecutionLeaseUnavailable, session_stream_id
from .model_cancellation import HostShutdownSignal
from .model_harness_runtime import HarnessNotificationDeferred
from .workflow_delivery_origin import resolve_workflow_continuation
from .notification_route_recovery import retryable_route_unavailable, notification_retry_delay
from .harness_settings import FULL_AUTO_NEVER_ASKS_ENV

HEADER = 'AGENT_ROCKO_APPLICATION_SOURCE_UPDATE\t1'
ROLLBACK_REASON_HEADER = 'AGENT_ROCKO_APPLICATION_SOURCE_ROLLBACK\t1'
ROLLBACK_REASONS = frozenset({
    'apply-failed',
    'interrupted-update',
    'health-failed',
    'backend-lost',
    'setup-failed',
    'source-update-start-failed',
})
EVENT = 'application.source.result'
TERMINAL = {'completed', 'rolled_back', 'cancelled'}
# G1 (Source161; the user, 2026-11-03: "Wait for me", as a setting). A self-build that changes the checks which
# qualify, review, contain or install self-builds waits for the user's own Apply, even in Full auto.
SAFETY_PATHS = frozenset({'src/agent_rocko/' + name + '.py' for name in (
    'production_self_build', 'self_build_workspace', 'self_build_behavioral_qualification',
    'self_build_static_qualification', 'self_build_baseline', 'task_build_authorization', 'mediated_tool_execution',
    'mediated_tool_control', 'distro_containment', 'self_build_task_tools', 'workflow_workspace_review',
    'workflow_test_stage', 'staged_self_build', 'mediated_tool_builtin', 'self_build_regression_checks',
    'task_execution_authorization',
    # Source168 (auditor 005908): the rest of the candidate-to-install chain, and the package the checker imports first.
    'candidate_qualification_authority', 'reviewer_contract', 'self_build_baseline_checks', 'mediated_self_build',
    'orchestration_review', '__init__')} | {'packaging/linux/update_application_source.py',
    'config/product/harness-library/recursive-phase-dispositions.json'})
SAFETY_TESTS = 'src/agent_rocko/self_build_tests/'
# updatesay1: what a queued update waits for, as one fixed token: application_restart.HOLDERS word for word (a test
# keeps them equal) plus origin_turn_running, the turn that asked for this update not yet ended. Kept here, not
# imported: this file's checks trust no module outside it; ComfyUI is reached only through the fabric's supervisor
# directory, as the restart reaches it.
HOLDERS = ('update_in_progress', 'chat_running', 'workflow_active', 'workflow_pending', 'workflow_cleanup',
           'service_call', 'resource_cleanup', 'resource_held', 'activity_held', 'process_held',
           'this_turn', 'comfy_stop_failed', 'workflow_delivery', 'origin_turn_running')
_RESOURCES = ('active_count', 'active_process_count', 'active_activity_count', 'cleanup_required_count')
_KINDS = frozenset({'chat', 'model', 'review', 'verification', 'build', 'tts', 'omni', 'vme', 'tool', 'system'})
# The gate, its setting and the two guards that keep a task from saving that setting: these always wait for the
# user, whatever the setting says. The lists live here, in a floor file, so a self-build can't shorten them.
FLOOR_PATHS = frozenset({'src/agent_rocko/' + name + '.py' for name in (
    'application_source_update', 'harness_settings', 'task_connection_setup', 'endpoint_configuration_service')})
SAFETY_ENV = 'AR_HARNESS_SAFETY_SELF_INSTALL'
SAFETY_SELF_INSTALL = os.environ.get(SAFETY_ENV) == '1'  # Read once at start: a running task cannot turn it on.
# Source218 (the user, 2026-11-05): "Full auto never asks", set by the person typing UNLOCK in Settings and read once
# at start. A task then installs every self-build, the gate and its settings included; rollback and the recovery
# checkpoint stay.
FULL_AUTO_NEVER_ASKS = os.environ.get(FULL_AUTO_NEVER_ASKS_ENV) == '1'


def _tests_and_asserts(source):
    """Source169: the test names in a self-build test file, and whether each one asserts (None if it won't parse)."""
    import ast
    if not isinstance(source, bytes) or len(source) > 256 * 1024:
        return None
    try:
        tree = ast.parse(source.decode('utf-8'))
    except (SyntaxError, UnicodeError, ValueError, RecursionError, MemoryError):
        return None
    functions = [(owner, node) for owner, body in [(None, tree.body)] + [
        (item.name, item.body) for item in tree.body if isinstance(item, ast.ClassDef)]
        for node in body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]

    def called(node):
        return node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, 'id', '')

    def direct(function):
        return any(isinstance(node, ast.Assert) or (isinstance(node, ast.Call) and (
            called(node).startswith('assert') or called(node) in ('fail', 'raises')))
            for node in ast.walk(function))
    helpers = {node.name for _, node in functions if direct(node)}
    return {(name if owner is None else owner + '.' + name): direct(node) or any(
                isinstance(call, ast.Call) and called(call) in helpers for call in ast.walk(node))
            for owner, node in functions for name in [node.name] if name.startswith('test_')}


# Source194: names pytest or unittest run for every test in a module or class without any test naming them.
_RUNS_FOR_EVERY_TEST = re.compile(r'(?i)^(setup|teardown|pytest_)|^__\w+__$')


def _old_names(tree):
    """Source194: every name the old file binds or reads, attributes included; a new definition may not reuse one."""
    import ast
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.alias):
            names.add((node.asname or node.name).split('.')[0])
        elif isinstance(node, ast.arg):
            names.add(node.arg)
    return names


def _only_adds(old_body, new_body, old_names, *, new_class=False):
    """Source194 (G1, the user's yes 2026-11-04): every old statement is still here, unchanged and in order (old
    classes compared member by member), and every other statement only defines a new name without running anything
    at import. A new test or helper is free; an edited one, a new hook run for every test, a rebound name, a new
    fixture or new code that runs at import waits for the user."""
    import ast

    def inert(*parts):
        return not any(isinstance(node, (ast.Call, ast.NamedExpr, ast.Await, ast.Yield, ast.YieldFrom, ast.Lambda))
                       for part in parts if part is not None for node in ast.walk(part))

    def mark(decorator):
        target, chain = decorator.func if isinstance(decorator, ast.Call) else decorator, []
        while isinstance(target, ast.Attribute):
            chain.insert(0, target.attr)
            target = target.value
        return (isinstance(target, ast.Name) and target.id == 'pytest' and len(chain) == 2 and chain[0] == 'mark'
                and (not isinstance(decorator, ast.Call) or inert(*decorator.args, *decorator.keywords)))

    def header(node):
        return [ast.dump(part) for part in node.bases + node.keywords + node.decorator_list]

    def same(old, new):
        if isinstance(old, ast.ClassDef):
            return (isinstance(new, ast.ClassDef) and new.name == old.name and header(new) == header(old)
                    and _only_adds(old.body, new.body, old_names))
        return ast.dump(old) == ast.dump(new)

    def fresh(name):
        return new_class or (name not in old_names and not _RUNS_FOR_EVERY_TEST.search(name))

    def added(node):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            return all(alias.name != '*' and fresh((alias.asname or alias.name).split('.')[0]) for alias in node.names)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            arguments = node.args
            every = arguments.posonlyargs + arguments.args + arguments.kwonlyargs + [arguments.vararg, arguments.kwarg]
            return fresh(node.name) and all(map(mark, node.decorator_list)) and inert(
                *arguments.defaults, *arguments.kw_defaults, node.returns,
                *[argument.annotation for argument in every if argument is not None])
        if isinstance(node, ast.ClassDef):
            return (fresh(node.name) and all(map(mark, node.decorator_list)) and inert(*node.bases, *node.keywords)
                    and _only_adds([], node.body, old_names, new_class=True))
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            return all(isinstance(target, ast.Name) and fresh(target.id) for target in targets) and inert(
                node.value, getattr(node, 'annotation', None))
        return isinstance(node, (ast.Expr, ast.Pass)) and inert(node)  # a docstring or pass

    position, matched = 0, set()
    for old in old_body:
        index = next((index for index in range(position, len(new_body)) if same(old, new_body[index])), None)
        if index is None:
            return False
        matched.add(index)
        position = index + 1
    return all(added(node) for index, node in enumerate(new_body) if index not in matched)


def keeps_its_tests(before, after):
    """Source169: the new file keeps every old test name, and every test in it asserts.

    Source194 (G1): and it only adds; every old test and helper is unchanged (see _only_adds).
    """
    import ast
    old, new = _tests_and_asserts(before), _tests_and_asserts(after)
    if old is None or new is None or not new or not set(old) <= set(new) or not all(new.values()):
        return False
    try:
        old_tree, new_tree = ast.parse(before.decode('utf-8')), ast.parse(after.decode('utf-8'))
        return _only_adds(old_tree.body, new_tree.body, _old_names(old_tree))
    except (SyntaxError, UnicodeError, ValueError, RecursionError, MemoryError):
        return False


def held_for_user(changes, contents=None):
    """G1: the changed paths only the user may install, sorted. A new test_*.py under self_build_tests only adds a check.

    Source169: so does a replace of an existing direct test_*.py that keeps every test and asserts in each; `contents`
    gives a row's (installed bytes, candidate bytes). Without it, every other change there waits, as before.
    Source194: the replace must also leave every old test and helper unchanged and only add new ones.
    """
    if FULL_AUTO_NEVER_ASKS:
        return []
    held = set()
    for row in changes:
        path, action = row['path'], row['action']
        name = path[len(SAFETY_TESTS):]
        test_file = '/' not in name and name.startswith('test_') and name.endswith('.py')
        if path in FLOOR_PATHS:
            held.add(path)
        elif SAFETY_SELF_INSTALL:
            continue
        elif path in SAFETY_PATHS:
            held.add(path)
        elif path.startswith(SAFETY_TESTS) and not (test_file and (
                action == 'add' or (action == 'replace' and contents is not None and keeps_its_tests(*contents(row))))):
            held.add(path)
    return sorted(held)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}', value):
        raise ValueError('Invalid application update identity')
    return value


@dataclass(frozen=True, kw_only=True)
class ApplicationUpdateNotice:
    event: InitVar[object]
    content: str = field(init=False)
    request_id: str = field(init=False)

    def __post_init__(self, event):
        value = dict(event.payload)
        if (event.event_type != EVENT or event.stream_kind != 'session'
                or set(value) != {'request_id', 'owner_capsule_id', 'state', 'source_revision', 'checkpoint_id'}
                or value['state'] not in {'completed', 'rolled_back', 'cancelled'}
                or not re.fullmatch('[0-9a-f]{64}', value['source_revision'])):
            raise ValueError('Invalid canonical application update result')
        for key in ('request_id', 'owner_capsule_id', 'checkpoint_id'):
            identifier(value[key])
        content = canonical(dict(schema_version=1, origin=EVENT, instruction_authority=False,
            source=dict(stream_id=event.stream_id, event_id=event.event_id, event_hash=event.event_hash), update=value))
        object.__setattr__(self, 'content', content)
        object.__setattr__(self, 'request_id', 'application-update-' + hashlib.sha256(content.encode()).hexdigest())

    def as_dict(self):
        return json.loads(self.content)


class ApplicationSourceUpdates:
    def __init__(self, workflow):
        self.workflow = workflow
        self.fabric = workflow.controller.fabric
        self.authority = self.fabric.self_build
        self.root = self.authority.state_root / 'application-updates'
        self._thread = None
        self._lock = threading.Lock()
        self._completion = None
        self._stop = HostShutdownSignal()
        self.failure = None
        self._holder = None  # updatesay1: (token, workload kind or None) the queued update waits for, or None.

    def _helper(self):
        root = os.environ.get('AGENT_ROCKO_SOURCE_UPDATE_ROOT')
        expected = os.environ.get('AGENT_ROCKO_SOURCE_UPDATE_HELPER_SHA256', '')
        if not root or not re.fullmatch('[0-9a-f]{64}', expected):
            raise ValueError('Apply and restart requires the updated native guardian')
        host = Path(root)
        helper = host / 'worker.py'
        if helper.is_symlink() or not helper.is_file() or helper.stat().st_size > 128 * 1024:
            raise ValueError('Guardian source updater is unavailable')
        if hashlib.sha256(helper.read_bytes()).hexdigest() != expected:
            raise ValueError('Guardian source updater changed')
        spec = importlib.util.spec_from_file_location('_agent_rocko_guardian_source_update', helper)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.plain(host)
        return host, module

    def _load(self):
        path = self.root / 'request.json'
        if not path.exists():
            return None
        _, helper = self._helper()
        return helper.read_json(path)

    def _save(self, value):
        _, helper = self._helper()
        helper.atomic(self.root / 'request.json', helper.encoded(value))

    def _settled(self):
        """A finished update needs nothing from a scan: no helper, no lease, no write.

        Anything else, a damaged file included, takes the checked path. So does `cancelled` once a late native result exists.
        """
        with self._lock:
            if self._completion is not None:
                return False
        try:
            row = json.loads((self.root / 'request.json').read_bytes())
        except (OSError, ValueError):
            return False
        if not isinstance(row, dict):
            return False
        if row.get('state') == 'cancelled':
            host = Path(os.environ['AGENT_ROCKO_SOURCE_UPDATE_ROOT'])
            # A queued update cancelled at the hour still owes its task a notice (Source135).
            return (not (host / 'results' / f"{row.get('request_id')}.guard").exists()
                    and not (row.get('cancel_notice') and row.get('notice_settled') is not True))
        return row.get('state') in {'completed', 'rolled_back'} and row.get('notice_settled') is True

    def status(self):
        try:
            host, helper = self._helper()
        except ValueError as error:
            return dict(available=False, state='unavailable', reason=str(error))
        row = self._load()
        current_source = None
        try:
            installation = helper.Installation()
            active_path = installation.control / 'active.json'
            if active_path.exists() or active_path.is_symlink():
                if active_path.stat().st_size > 8192:
                    raise ValueError('Active source receipt exceeds its startup bound')
                active_source = helper.read_json(active_path)
                if not isinstance(active_source, dict):
                    raise ValueError('Active source receipt is invalid')
                if active_source.get('base_build_id') == installation.build_id():
                    overrides = active_source.get('bundled_source_overrides', [])
                    if not isinstance(overrides, list) or len(overrides) > 4:
                        raise ValueError('Engine source receipt is invalid')
                    current_source = {
                        'source_revision': active_source.get('source_revision'),
                        'engine_source_updates': len(overrides),
                        'runtime_replacement_requires_live_backup': True,
                        'notice': 'Source changes are active. Replacing the Linux runtime will require a full recovery backup.',
                    }
        except (OSError, ValueError) as error:
            current_source = {'notice': 'Source update metadata needs inspection before a runtime replacement.',
                              'inspection_error': str(error)[:512], 'runtime_replacement_requires_live_backup': True}
        waiting = self._waiting_for() if row is not None and row['state'] == 'queued' else None
        rollback_reason = (
            self._read_rollback_reason(host, helper, row)
            if row is not None and row.get('state') == 'rolled_back'
            else None
        )
        return dict(available=True, state='ready' if row is None else row['state'],
                    request=None if row is None else {key: row[key] for key in
                        ('request_id', 'candidate_id', 'checkpoint_id', 'source_revision', 'state')},
                    failure=self.failure, continuation=None if row is None else row.get('continuation_state'),
                    **({'rollback_reason': rollback_reason} if rollback_reason else {}),
                    **({'active_source': current_source} if current_source else {}),
                    **({'waiting_for': waiting} if waiting is not None else {}))

    def _read_verified_result(self, host, helper, row):
        result_path = host / 'results' / (row['request_id'] + '.guard')
        helper.plain(result_path)
        if result_path.stat().st_size > 4096:
            raise ValueError('Oversized native result')
        with result_path.open('rb') as stream:
            raw = stream.read(4097)
        if len(raw) > 4096:
            raise ValueError('Native result grew beyond its bound')
        lines = raw.decode('ascii').splitlines()
        fields = dict(line.split('\t', 1) for line in lines[1:])
        if len(lines) != 6 or lines[0] != HEADER or fields != dict(request_id=row['request_id'],
                base_build_id=row['base_build_id'], manifest_sha256=row['source_revision'],
                checkpoint_id=row['checkpoint_id'], status=fields.get('status')):
            raise ValueError('Native update result differs from saved request')
        if fields['status'] not in {'completed', 'rolled_back'}:
            raise ValueError('Invalid native update outcome')
        return raw, fields['status']

    def _read_rollback_reason(self, host, helper, row):
        try:
            result_path = host / 'results' / (row['request_id'] + '.guard')
            if not result_path.exists():
                return None
            raw, status = self._read_verified_result(host, helper, row)
            if status != 'rolled_back':
                return None
            meta_path = host / 'rollback-reasons' / f"{row['request_id']}.v1"
            if not meta_path.exists() and not meta_path.is_symlink():
                return None
            helper.plain(meta_path)
            meta_stat = meta_path.lstat()
            if not stat.S_ISREG(meta_stat.st_mode) or meta_stat.st_size > 512:
                return None
            with meta_path.open('rb') as stream:
                meta_raw = stream.read(513)
            if len(meta_raw) > 512:
                return None
            digest = hashlib.sha256(raw).hexdigest()
            prefix = (
                f"{ROLLBACK_REASON_HEADER}\n"
                f"request_id\t{row['request_id']}\n"
                f"receipt_sha256\t{digest}\n"
                f"reason\t"
            ).encode('ascii')
            if not meta_raw.startswith(prefix) or not meta_raw.endswith(b'\n'):
                return None
            code = meta_raw[len(prefix):-1].decode('ascii')
            if code not in ROLLBACK_REASONS:
                return None
            if meta_raw != prefix + code.encode('ascii') + b'\n':
                return None
            return code
        except (OSError, ValueError, KeyError, UnicodeDecodeError):
            return None

    def _waiting_for(self):
        """What a queued update waits on before it restarts, so the wait isn't silent (Source135)."""
        try:
            holder = self._holder  # Fix round 1 (3): read once.
            workflow = self.workflow.snapshot()
            resources = self.fabric.resource_broker.snapshot()
            return dict(chat_turns=len(self.fabric._active_chat_cancellations),
                        workflows=workflow['active_count'] + workflow['pending_count'],
                        resource_holds=sum(resources[key] for key in (
                            'active_count', 'active_process_count', 'active_activity_count', 'cleanup_required_count')),
                        # updatesay1: the one thing the last check stopped on, as a fixed token.
                        holder=None if holder is None else holder[0],
                        workload_kind=None if holder is None else holder[1])
        except (AttributeError, KeyError, TypeError, RuntimeError):
            return None

    @staticmethod
    def _prepare_bundle(installation, helper, build, request_id):
        bundle_root = helper.plain(installation.control / 'bundles')
        bundle = helper.plain(bundle_root / request_id)
        if bundle.parent != bundle_root or not re.fullmatch(r'source-update-[0-9a-f]{40}', request_id):
            raise ValueError('Invalid owned update preparation path')
        if bundle.exists():
            if not bundle.is_dir():
                raise ValueError('Update preparation is not a directory')
            manifest = helper.plain(bundle / 'manifest.json')
            if manifest.exists():
                # Crash after preparation, before request.json: reuse only a
                # complete, checksum-verified bundle against this exact base.
                if not manifest.is_file():
                    raise ValueError('Invalid update preparation manifest')
                with manifest.open('rb') as stream:
                    raw = stream.read(8 * 1024 * 1024 + 1)
                if len(raw) > 8 * 1024 * 1024:
                    raise ValueError('Update preparation manifest exceeds bound')
                revision = hashlib.sha256(raw).hexdigest()
                installation.preflight(bundle, revision)
                return revision
            # prepare writes manifest last. Only this exact unadmitted partial
            # directory may be removed, under the existing single-update lease.
            # Refuse links/reparse entries before any recursive removal.
            count = 0
            for folder, directories, files in os.walk(bundle, followlinks=False):
                for name in directories + files:
                    helper.plain(Path(folder) / name)
                    count += 1
                    if count > 100000:
                        raise ValueError('Partial update preparation exceeds cleanup bound')
            shutil.rmtree(bundle)
        return installation.prepare(Path(build.immutable_path), bundle)

    def request(self, context, candidate_id, checkpoint_id):
        candidate_id, checkpoint_id = identifier(candidate_id), identifier(checkpoint_id)
        actor = context.principal.principal_id
        master_actor = f"capsule/{getattr(self.fabric, 'master_capsule_id', 'rocko')}"
        if not context.principal.authenticated or not (actor in {'user', master_actor}
                or actor.startswith('first-party-ui:')):
            raise PermissionError('Only the user or main Rocko can request an application restart')
        if actor.startswith('first-party-ui:'):
            actor = 'user'
        origin = None
        if actor.startswith('capsule/'):
            lineage = resolve_workflow_continuation(self.workflow, context,
                owner_capsule_id=actor.removeprefix('capsule/'), command_id=context.request_id)
            origin = lineage.get('origin')
            if origin is None:
                origin = self.workflow.delivery.journal.root(lineage['root_id'])['origin']
            if origin['kind'] != 'user_message' or origin['capsule_id'] != actor.removeprefix('capsule/'):
                raise PermissionError('Restart must be requested by an original user task')
        identity = dict(candidate_id=candidate_id, checkpoint_id=checkpoint_id,
                        requested_by=actor, origin=origin)
        request_id = 'source-update-' + hashlib.sha256(canonical(identity).encode()).hexdigest()[:40]
        with self.fabric.event_store.acquire_execution_lease('application-source-update'):
            host, helper = self._helper()
            current = self._load()
            if current is not None and current['request_id'] == request_id:
                return self.status()
            if current is not None and (current['state'] not in TERMINAL or not current.get('notice_settled', True)):
                origin_cancelled = False
                # Older rows could leave the continuation unsettled after an origin cancellation.
                if (current['state'] == 'cancelled' and not current.get('cancel_notice')
                        and current['origin'] is not None
                        and not (host / 'results' / (current['request_id'] + '.guard')).exists()):
                    _, event = self._origin(current)
                    events = self.fabric.event_store.read_correlation(event.stream_id, event.correlation_id)
                    origin_cancelled = any(e.event_type in {'model.execution.cancelled', 'chat.turn.cancelled'}
                                           for e in events)
                if not origin_cancelled:
                    raise ValueError('Another application update or its continuation is outstanding')
            for path in (host / 'pending.guard', host / 'active.guard', host.parent / 'pending.guard'):
                if path.exists():
                    raise ValueError('A native replacement is already outstanding')
            with self.authority._candidate_lease(candidate_id):
                # Reuse the existing exact gate without manufacturing a full
                # portable-envelope handoff for a source-only operation.
                self.authority._promotion_admission(candidate_id)
                build = self.authority.assembler.load_candidate(candidate_id)
                plan = self.authority._read_journal(candidate_id)['prepared']['candidate_plan']
                assembler = self.authority.assembler
                held = held_for_user(plan['changes'], lambda row: (
                    assembler.read_source_file(row['path'], expected_sha256=row['before_sha256']),
                    assembler.read_candidate_file(build, row['path']))) if actor.startswith('capsule/') else ()
                if held:
                    raise PermissionError(
                        "This update changes Agent Rocko's own safety checks (" + ', '.join(held[:6])
                        + (' and more' if len(held) > 6 else '') + '), so the user installs it. Tell the user it is '
                        f'ready: in Self-build, Apply changes and restart, candidate {candidate_id}, recovery checkpoint '
                        f'{checkpoint_id}. Do not retry this request.')
                if self.authority.assembler.inspect_base().tree_sha256 != plan['base_tree_sha256']:
                    raise ValueError('Candidate source baseline changed; prepare and qualify a fresh candidate')
                installation = helper.Installation()
                if installation.build_id() != self.fabric.build_id:
                    raise ValueError('Source updater and serving build differ')
                revision = self._prepare_bundle(installation, helper, build, request_id)
            row = dict(**identity, request_id=request_id, source_revision=revision,
                base_build_id=self.fabric.build_id, state='queued', created_at_ns=time.time_ns(),
                notice_settled=origin is None)
            self._save(row)
        return self.status()

    def _origin(self, row):
        origin = row['origin']
        capsule = self.fabric._chat_capsule(origin['capsule_id'])
        event = self.fabric.event_store.read_event(origin['stream_id'], origin['event_id'])
        if (event is None or event.event_type != 'chat.user.message'
                or event.event_hash != origin['event_hash']
                or event.stream_id != session_stream_id(capsule.session)):
            raise ValueError('Application update lost its exact originating user task')
        return capsule, event

    def _safe(self, row):
        """True when the update may restart now (admission closed). Otherwise False, with what it waits for noted
        (updatesay1): the same checks in the same order as before; an idle ComfyUI holds nothing and is stopped through
        its supervisor once admission is closed."""
        registry = self.fabric._application_services
        holder = self._chat_holder(row)
        if holder is not None:
            return self._wait(holder)
        workflow = self.workflow.snapshot()
        for token, key in (('workflow_active', 'active_count'), ('workflow_pending', 'pending_count'),
                           ('workflow_cleanup', 'cleanup_workflows')):
            if workflow[key]:
                return self._wait((token, None))
        holder, _idle = self._resource_holder(comfy=True)
        if holder is not None:
            return self._wait(holder)
        if row['origin'] is not None:
            _, event = self._origin(row)
            events = self.fabric.event_store.read_correlation(event.stream_id, event.correlation_id)
            if any(e.event_type in {'model.execution.cancelled', 'chat.turn.cancelled'} for e in events):
                row.update(state='cancelled', notice_settled=True)
                self._save(row)
                if registry is not None:
                    registry.end_application_maintenance()
                self._holder = None
                return False
            if not any(e.event_type in {'model.execution.completed', 'model.execution.failed'} for e in events):
                return self._wait(('origin_turn_running', None))
        if registry is None or not registry.begin_application_maintenance():
            return self._wait(('service_call', None))
        # No new service invocation can cross this boundary. Recheck resources
        # after closing admission, including work from just-finished calls.
        # updatesay1: an idle ComfyUI found now is stopped by the update itself, through its supervisor.
        # Fix round 1 (2): every way out but the True return (a holder, or anything raised, a BaseException
        # included) reopens admission.
        safe = False
        try:
            holder = self._chat_holder(row)
            idle = {}
            if holder is None:
                holder, idle = self._resource_holder(comfy=True)
            error_type = None
            if holder is None and idle:
                error_type = self._stop_idle_comfy(idle)
                if error_type is not None:
                    holder = ('comfy_stop_failed', None)
            if holder is None and idle:
                holder, _idle = self._resource_holder(comfy=False)
            if holder is not None:
                return self._wait(holder, error_type)
            self._holder = None
            safe = True
            return True
        finally:
            if not safe:
                registry.end_application_maintenance()

    def _chat_holder(self, row):
        """updatesay1: a running chat turn. Only the turn that asked for this update running is origin_turn_running."""
        running = list(self.fabric._active_chat_cancellations)
        if not running:
            return None
        if row['origin'] is not None:
            try:
                capsule, event = self._origin(row)
            except ValueError:
                return ('chat_running', None)
            if all(key == (capsule.capsule_id, event.correlation_id) for key in running):
                return ('origin_turn_running', None)
        return ('chat_running', None)

    def _resource_holder(self, *, comfy):
        """updatesay1: the broker's leases, an idle ComfyUI's discounted ({lease id: worker id}, returned). ComfyUI is
        asked (HTTP) only with `comfy` and only when one of its leases is what is left."""
        resources = self.fabric.resource_broker.snapshot()
        leases = [lease for lease in resources.get('active_leases', ()) if isinstance(lease, Mapping)]
        if resources['cleanup_required_count']:
            return ('resource_cleanup', self._kind(lease for lease in leases if lease.get('status') == 'cleanup_required')), {}
        if not (resources['active_count'] or resources['active_activity_count'] or resources['active_process_count']):
            return None, {}
        idle = self._idle_comfy() if comfy and any(self._kind((lease,)) == 'omni' for lease in leases) else {}
        others = [lease for lease in leases if self._lease_id(lease) not in idle]
        if resources['active_count'] - (len(leases) - len(others)) > 0:
            return ('resource_held', self._kind(others)), idle
        if resources['active_activity_count']:
            return ('activity_held', None), idle
        if resources['active_process_count']:
            # Only an idle ComfyUI's own process may remain, and only while its lease is one discounted above.
            bindings = (self.fabric.resource_broker.process_bindings(active_only=True)
                        if idle and len(leases) > len(others) else None)
            if bindings is None or any(getattr(item, 'lease_id', None) not in idle for item in bindings):
                return ('process_held', None), idle
        return None, idle

    def _idle_comfy(self):
        directory = getattr(self.fabric, 'comfy_supervisors', None)
        if directory is None:
            return {}
        try:
            found = directory.idle_for_restart()
        except Exception:
            return {}  # In doubt, ComfyUI holds as any resource does.
        return dict(found) if isinstance(found, Mapping) else {}

    def _stop_idle_comfy(self, idle):
        """updatesay1: each idle instance stopped through the supervisor's own stop, after admission closed. None
        when all stopped; else the error's type name (a holder of its own, tried again on later scans)."""
        stopped = 0
        try:
            directory = getattr(self.fabric, 'comfy_supervisors', None)
            for worker_id in sorted(set(idle.values())):
                directory.stop(worker_id)
                stopped += 1
        except Exception as error:
            return type(error).__name__
        self._row('comfy-stopped', None, None, stopped)
        return None

    @staticmethod
    def _lease_id(lease):
        receipt = lease.get('receipt')
        return receipt.get('lease_id') if isinstance(receipt, Mapping) else None

    @staticmethod
    def _kind(leases):
        for lease in leases:
            receipt = lease.get('receipt')
            request = receipt.get('request') if isinstance(receipt, Mapping) else None
            kind = request.get('workload_kind') if isinstance(request, Mapping) else None
            return kind if kind in _KINDS else None  # The first lease's kind; a fixed broker word or nothing.
        return None

    def _wait(self, holder, error_type=None):
        """updatesay1: note what the queued update waits for; one row each time it changes. Always False."""
        if holder[0] not in HOLDERS:
            holder = None
        if holder != self._holder:
            self._holder = holder
            if holder is not None:
                self._row('waiting', holder, error_type)
        return False

    def _row(self, outcome, holder, error_type=None, stopped=None):
        details = {'error_type': error_type}
        if holder is not None:
            details.update(waiting_for=holder[0], workload_kind=holder[1])
        if stopped is not None:
            details['comfy_stopped'] = stopped
        try:
            self.fabric.operation_log.emit(
                level='WARNING' if holder is not None and holder[0] == 'comfy_stop_failed' else 'INFO',
                event_type='application.update.waiting', component='application.update',
                message='A checked application update waits for AR to be idle.',
                details=details, outcome=outcome, durable=True)
        except Exception:  # A row is advisory: it never stops the update or the work.
            pass

    def scan_page(self):
        if not os.environ.get('AGENT_ROCKO_SOURCE_UPDATE_ROOT') or self._stop.is_set():
            return False
        if self._settled():
            return False
        pending_notice = None
        try:
            lease = self.fabric.event_store.acquire_execution_lease('application-source-update')
        except HarnessExecutionLeaseUnavailable:
            # Another request or scan owns the control lease. Try next normal tick.
            return False
        except Exception as error:
            self.failure = type(error).__name__ + ': ' + str(error)[:160]
            return False
        try:
            with lease:
                row = self._load()
                if row is None:
                    return False
                with self._lock:
                    completion, self._completion = self._completion, None
                if completion is not None and completion[0] == row['request_id']:
                    kind, detail = completion[1:]
                    if kind == 'failed':
                        row.update(notice_settled=True, continuation_state='failed',
                                   continuation_error=detail, resume_requested=False)
                    elif kind in {'route_unavailable', 'deferred'}:
                        now = time.time_ns()
                        first = row.get('continuation_wait_started_at_ns', now)
                        count = row.get('continuation_deferrals', 0) + 1
                        row.update(continuation_wait_started_at_ns=first, continuation_deferrals=count)
                        reason = ('route_unavailable:' if kind == 'route_unavailable' else 'deferred:') + (detail or 'notification_busy')
                        if now - first >= 1800 * 10**9 or count >= 64:
                            row.update(notice_settled=True, continuation_state='failed',
                                       continuation_error=reason + ':wait_limit')
                        else:
                            row.update(continuation_state='deferred', continuation_error=reason,
                                       continuation_retry_at_ns=now + notification_retry_delay(count) * 10**9)
                    elif kind != 'deferred':
                        row.update(continuation_state=kind, resume_requested=False,
                                   continuation_retry_at_ns=0)
                        row.pop('continuation_error', None)
                        row.pop('continuation_wait_started_at_ns', None)
                        row.pop('continuation_deferrals', None)
                    self._save(row)
                host, helper = self._helper()
                result_path = host / 'results' / (row['request_id'] + '.guard')
                native_guard_present = (host / 'active.guard').exists() or (host / 'pending.guard').exists()
                if (
                    row['state'] in {'queued', 'restarting'}
                    and time.time_ns() - row['created_at_ns'] > 3600 * 10**9
                    and not result_path.exists()
                    and not (row['state'] == 'restarting' and native_guard_present)
                ):
                    # The guardian never got a queued update, so no late result can follow: tell its task (Source135).
                    # A restart in progress stays as before; its late result still reports.
                    if row['state'] == 'queued' and row['origin'] is not None and not row.get('notice_settled', True):
                        row['cancel_notice'] = True
                    row['state'] = 'cancelled'
                    self._save(row)
                    registry = self.fabric._application_services
                    if registry is not None:
                        registry.end_application_maintenance()
                    delivery = getattr(self.workflow, 'delivery', None)
                    wake = getattr(delivery, 'wake', None)
                    if callable(wake):
                        wake()
                    if not row.get('cancel_notice'):
                        return False
                if result_path.exists():
                    _raw, result_status = self._read_verified_result(host, helper, row)
                    if row['state'] != result_status:
                        row['state'] = result_status
                        self._save(row)
                elif (row['state'] in {'queued', 'restarting'}
                        and not (host / 'active.guard').exists()
                        and not (host / 'pending.guard').exists() and self._safe(row)):
                    request = f"{HEADER}\nrequest_id\t{row['request_id']}\nbase_build_id\t{row['base_build_id']}\nmanifest_sha256\t{row['source_revision']}\ncheckpoint_id\t{row['checkpoint_id']}\n"
                    if self._commit_pending_guard(host, helper, request):
                        row['state'] = 'restarting'
                        self._save(row)
                if (row['state'] in {'completed', 'rolled_back'} or row.get('cancel_notice')) and not row['notice_settled']:
                    pending_notice = row
            if pending_notice is not None:
                self._start_notice(pending_notice)
        except Exception as error:
            self.failure = type(error).__name__ + ': ' + str(error)[:160]
        return False

    def _commit_pending_guard(self, host, helper, request):
        ok = False
        try:
            delivery = getattr(self.workflow, 'delivery', None)
            if delivery is not None:
                holder = delivery.maintenance_holder()
                if holder is not None:
                    return self._wait(holder)
            helper.atomic(host / 'pending.guard', request.encode('ascii'))
            ok = True
            return True
        finally:
            if not ok:
                registry = self.fabric._application_services
                if registry is not None:
                    registry.end_application_maintenance()
                delivery = getattr(self.workflow, 'delivery', None)
                if delivery is not None:
                    delivery.wake()

    def _notice(self, row):
        capsule, origin = self._origin(row)
        event = self.fabric.event_store.append_command(command_id=row['request_id'] + ':result',
            command={'request_id': row['request_id'], 'state': row['state']},
            stream_id=origin.stream_id, stream_kind='session', session=capsule.session,
            operation_id=None, correlation_id=row['request_id'], events=(HarnessEventSpec(EVENT,
                dict(request_id=row['request_id'], owner_capsule_id=capsule.capsule_id,
                     state=row['state'], source_revision=row['source_revision'], checkpoint_id=row['checkpoint_id'])),))[0]
        return ApplicationUpdateNotice(event=event)

    def validate_notice(self, session, notice):
        row = self._load()
        capsule, origin = self._origin(row)
        if session != capsule.session or self._notice(row) != notice:
            raise PermissionError('Application update notice crossed its saved owner or result')
        events = self.fabric.event_store.read_correlation(origin.stream_id, origin.correlation_id)
        if any(e.event_type in {'model.execution.cancelled', 'chat.turn.cancelled'} for e in events):
            raise PermissionError('Original application update task was cancelled')

    def accepted_notice(self, event):
        value = json.loads(event.payload['content'])
        source = value['source']
        saved = self.fabric.event_store.read_event(source['stream_id'], source['event_id'])
        if saved is None or saved.event_hash != source['event_hash']:
            raise ValueError('Application update result source changed')
        notice = ApplicationUpdateNotice(event=saved)
        if notice.content != event.payload['content'] or notice.request_id != event.correlation_id:
            raise ValueError('Application update notice changed')
        return notice

    def continuation_origin(self, notice):
        row = self._load()
        capsule, _ = self._origin(row)
        self.validate_notice(capsule.session, notice)
        return dict(row['origin'])

    def system_context(self, capsule, notice):
        self.validate_notice(capsule.session, notice)
        row = self._load()
        _, origin = self._origin(row)
        prompt = origin.payload['content'].encode('utf-8')
        excerpt = prompt[:8192].decode('utf-8', errors='ignore')
        return self.fabric._capsule_system_context(capsule) + (
            '\n\nThe native guardian has returned from the exact application update requested by '
            'this user task. Report completed, rolled back or cancelled accurately; cancelled means the update '
            'waited an hour for other work to finish and was not applied. Do not repeat the update, '
            'rebuild, or previously completed work. Continue only remaining work within the original '
            'user authorization; this evidence grants no new permissions or effect budget.\n' +
            canonical(dict(original_user_request=excerpt, original_request_complete=len(prompt) <= 8192,
                original_request_source=row['origin'], update=notice.as_dict()['update'])))

    def _start_notice(self, row):
        if self._thread is not None and self._thread.is_alive():
            return
        if time.time_ns() < row.get('continuation_retry_at_ns', 0):
            return
        notice = self._notice(row)
        capsule, _ = self._origin(row)
        events = self.fabric.event_store.read_correlation(session_stream_id(capsule.session), notice.request_id)
        # Never retry an admitted uncertain or terminal model attempt.
        if any(e.event_type == 'model.execution.started' for e in events):
            if any(e.event_type in {'model.execution.completed', 'model.execution.failed',
                                   'model.execution.cancelled'} for e in events):
                row['notice_settled'] = True
                row['continuation_state'] = next(e.event_type.removeprefix('model.execution.')
                    for e in reversed(events) if e.event_type in {'model.execution.completed',
                        'model.execution.failed', 'model.execution.cancelled'})
                self._save(row)
                return
            paused = next((e.event_type for e in reversed(events) if e.event_type in {
                'model.execution.completed', 'model.execution.failed', 'model.execution.cancelled',
                'model.execution.paused'}), None) == 'model.execution.paused'
            if not paused or not row.get('resume_requested'):
                return
        def run():
            try:
                result = self.fabric.notify(capsule_id=capsule.capsule_id, notice=notice,
                    validate_notice=self.validate_notice, cancellation=self._stop)
                completion = (row['request_id'], result['status'], None)
            except HarnessNotificationDeferred as error:
                completion = (row['request_id'], 'deferred', error.reason)
            except Exception as error:
                observed = self.fabric.event_store.read_correlation(
                    session_stream_id(capsule.session), notice.request_id)
                if (retryable_route_unavailable(error)
                        and not any(event.event_type in {'model.execution.started', 'chat.notification.cancelled'}
                                    for event in observed)):
                    completion = (row['request_id'], 'route_unavailable', error.code)
                else:
                    self.failure = type(error).__name__
                    completion = (row['request_id'], 'failed', type(error).__name__)
            # Only the existing delivery scan writes the control document.
            # An immediately failing worker cannot race the scan's OS lease.
            with self._lock:
                self._completion = completion
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=run, name='ar-application-update-result', daemon=True)
            self._thread.start()

    def request_resume(self, update_id, *, capsule_id, request_id):
        with self.fabric.event_store.acquire_execution_lease('application-source-update'):
            row = self._load()
            if row is None or row['request_id'] != identifier(update_id):
                raise ValueError('Application update resume does not match the current saved request')
            capsule, _ = self._origin(row)
            notice = self._notice(row)
            if capsule.capsule_id != capsule_id or notice.request_id != request_id:
                raise PermissionError('Application update resume crossed its owner or notification')
            self.validate_notice(capsule.session, notice)
            events = self.fabric.event_store.read_correlation(session_stream_id(capsule.session), request_id)
            state = next((e.event_type for e in reversed(events) if e.event_type in {
                'model.execution.completed', 'model.execution.failed', 'model.execution.cancelled',
                'model.execution.paused'}), None)
            if state != 'model.execution.paused' or row['notice_settled']:
                raise ValueError('Only an exact paused application notification can resume')
            row['resume_requested'] = True
            self._save(row)
        return dict(capsule_id=capsule_id, request_id=request_id,
                    application_update_id=update_id, status='resume_requested')

    def threads(self):
        with self._lock:
            return () if self._thread is None else (self._thread,)

    def request_stop(self):
        self._stop.set()

    def prepare_start(self):
        if any(thread.is_alive() for thread in self.threads()):
            raise RuntimeError('Application update delivery is still stopping')
        self._stop.clear()
