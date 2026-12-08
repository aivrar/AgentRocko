"""Exact reviewed-source admission, quiet restart and canonical result delivery."""
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceRegistry
from agent_rocko.application_source_update import ApplicationSourceUpdates
from agent_rocko.harness_event_store import HarnessEventStore
from tests.packaging.test_application_source_update import installed as installed, update, change, snapshot


@pytest.fixture
def updates(installed, monkeypatch):
    installation, candidate, _ = installed
    change(candidate)
    host = installation.state / 'guardian/application-source'
    host.mkdir(parents=True)
    monkeypatch.setenv('AGENT_ROCKO_SOURCE_UPDATE_ROOT', str(host))
    helper = SimpleNamespace(Installation=lambda: installation, plain=update.plain,
        atomic=update.atomic, encoded=update.encoded, read_json=update.read_json)
    approved = {'value': True}
    def handoff(*args, **kwargs):
        if not approved['value']:
            raise ValueError('candidate must have an approved independent review')
    authority = SimpleNamespace(state_root=installation.state, _promotion_admission=handoff,
        _candidate_lease=lambda ident: nullcontext(),
        _read_journal=lambda ident: dict(prepared=dict(candidate_plan=dict(base_tree_sha256='fixture-base',
            changes=[dict(action='replace', path='src/agent_rocko/fixture.py')]))),
        assembler=SimpleNamespace(load_candidate=lambda ident: SimpleNamespace(immutable_path=candidate),
                                  inspect_base=lambda: SimpleNamespace(tree_sha256='fixture-base')))
    registry = ApplicationServiceRegistry()
    fabric = SimpleNamespace(self_build=authority, build_id=installation.build_id(),
        event_store=HarnessEventStore(installation.state / 'events.sqlite3'),
        _application_services=registry, _active_chat_cancellations={},
        resource_broker=SimpleNamespace(snapshot=lambda: dict(active_count=0, active_process_count=0,
            active_activity_count=0, cleanup_required_count=0)))
    workflow = SimpleNamespace(controller=SimpleNamespace(fabric=fabric),
        snapshot=lambda: dict(active_count=0, pending_count=0, cleanup_workflows=[]))
    owner = ApplicationSourceUpdates(workflow)
    monkeypatch.setattr(owner, '_helper', lambda: (host, helper))
    context = ApplicationServiceContext('request-one', ApplicationPrincipal.internal('user', ('self-build:manage',)))
    return owner, context, host, installation, approved


def test_unrelated_checkout_edit_retains_separately_approved_add_edit_and_delete(installed):
    import shutil
    from tests.packaging.test_application_source_update import startup_fixture, write
    installation, checkout, control = startup_fixture(installed)
    assert installation.prepare_startup(checkout,control)["status"]=="unchanged"
    reviewed=checkout.parent/"reviewed-agent-source"
    shutil.copytree(checkout,reviewed)
    change(reviewed)  # two edits, one add, one delete, all actually applied/verified.
    bundle=installation.control/"bundles"/"source-update-seam-check"
    revision=installation.prepare(reviewed,bundle)
    installation.apply(bundle,revision)
    applied=snapshot(installation)
    write(checkout/"contracts/foundation/example.json",b'{"v":2}\n')
    result=installation.prepare_startup(checkout,control)
    assert result["status"]=="prepared"
    observed=update.read_json(control/"startup.json")
    plan=update.read_json(installation.control/"bundles"/observed["request_id"]/"manifest.json")
    assert snapshot(installation)==applied,"Planning must never alter serving source"
    assert {row["path"] for row in plan["changes"]}=={"contracts/foundation/example.json"},plan["changes"]
    retained={row["path"] for row in plan["retained_differences"]}
    assert {"src/agent_rocko/__init__.py","src/agent_rocko/ui/app.js",
        "src/agent_rocko/new.py","src/agent_rocko/remove.py"}<=retained


@pytest.fixture
def separately_applied_source(installed):
    import shutil
    from tests.packaging.test_application_source_update import startup_fixture
    installation,checkout,control=startup_fixture(installed)
    assert installation.prepare_startup(checkout,control)["status"]=="unchanged"
    reviewed=checkout.parent/"separately-reviewed"
    shutil.copytree(checkout,reviewed)
    change(reviewed)
    bundle=installation.control/"bundles"/"separately-reviewed"
    revision=installation.prepare(reviewed,bundle)
    installation.apply(bundle,revision)
    return installation,checkout,control


def _finish_checkout_request(installation,control,*,rollback=False):
    from tests.packaging.test_application_source_update import write
    observed=update.read_json(control/"startup.json")
    bundle=installation.control/"bundles"/observed["request_id"]
    installation.apply(bundle,observed["manifest_sha256"])
    if rollback:
        installation.rollback(bundle,observed["manifest_sha256"])
    request=(control/"pending.guard").read_bytes()
    (control/"pending.guard").unlink()
    write(control/"results"/(observed["request_id"]+".guard"),request+(b"status\trolled_back\n" if rollback else b"status\tcompleted\n"))


def test_checkout_conflict_refuses_whole_sync_and_keeps_committed_baseline(separately_applied_source):
    from tests.packaging.test_application_source_update import write
    installation,checkout,control=separately_applied_source
    before=snapshot(installation)
    baseline=update.read_json(control/"startup.json")["checkout_files"]
    write(checkout/"src/agent_rocko/ui/app.js",b"const operator = 3;\n")
    write(checkout/"contracts/foundation/example.json",b'{"v":2}\n')
    with pytest.raises(update.CheckoutConflict,match="src/agent_rocko/ui/app.js"):
        installation.prepare_startup(checkout,control)
    assert snapshot(installation)==before
    assert update.read_json(control/"startup.json")["checkout_files"]==baseline
    assert not (control/"pending.guard").exists()
    assert update.read_json(control/"retained-differences.json")["checkout_conflict"] is True


def test_checkout_convergence_retires_divergence_and_later_edit_applies(separately_applied_source):
    from tests.packaging.test_application_source_update import write
    installation,checkout,control=separately_applied_source
    names=("src/agent_rocko/__init__.py","src/agent_rocko/ui/app.js","src/agent_rocko/new.py","src/agent_rocko/remove.py")
    for name in names:
        source=installation.source/name
        if source.exists():
            write(checkout/name,source.read_bytes())
        else:
            (checkout/name).unlink()
    assert installation.prepare_startup(checkout,control)["status"]=="unchanged"
    assert update.read_json(control/"retained-differences.json").get("retained_total",0)==0
    write(checkout/"src/agent_rocko/ui/app.js",b"const operator = 3;\n")
    assert installation.prepare_startup(checkout,control)["status"]=="prepared"
    observed=update.read_json(control/"startup.json")
    plan=update.read_json(installation.control/"bundles"/observed["request_id"]/"manifest.json")
    assert [row["path"] for row in plan["changes"]]==["src/agent_rocko/ui/app.js"]


def test_completed_checkout_promotes_baseline_before_a_new_checkout_edit(separately_applied_source):
    from tests.packaging.test_application_source_update import write
    installation,checkout,control=separately_applied_source
    target="contracts/foundation/example.json"
    write(checkout/target,b'{"v":2}\n')
    assert installation.prepare_startup(checkout,control)["status"]=="prepared"
    expected=update.digest(checkout/target)
    _finish_checkout_request(installation,control)
    write(checkout/target,b'{"v":3}\n')  # change before the next ordinary startup
    assert installation.prepare_startup(checkout,control)["status"]=="prepared"
    observed=update.read_json(control/"startup.json")
    assert observed["checkout_files"][target]==expected
    assert observed["next_checkout_files"][target]==update.digest(checkout/target)
    plan=update.read_json(installation.control/"bundles"/observed["request_id"]/"manifest.json")
    assert [row["path"] for row in plan["changes"]]==[target]


def test_rolled_back_checkout_never_advances_baseline_or_retries_unchanged(separately_applied_source):
    from tests.packaging.test_application_source_update import write
    installation,checkout,control=separately_applied_source
    baseline=update.read_json(control/"startup.json")["checkout_files"]
    write(checkout/"contracts/foundation/example.json",b'{"v":2}\n')
    assert installation.prepare_startup(checkout,control)["status"]=="prepared"
    _finish_checkout_request(installation,control,rollback=True)
    assert installation.prepare_startup(checkout,control)["status"]=="previously_rolled_back"
    assert update.read_json(control/"startup.json")["checkout_files"]==baseline
    assert not (control/"pending.guard").exists()


@pytest.mark.parametrize("migrate_first",[True,False])
def test_legacy_checkout_baseline_is_seeded_only_when_proven(separately_applied_source,migrate_first):
    from tests.packaging.test_application_source_update import write
    installation,checkout,control=separately_applied_source
    observed=update.read_json(control/"startup.json")
    observed.pop("checkout_files");observed.pop("checkout_build_id")
    update.atomic(control/"startup.json",update.encoded(observed))
    if migrate_first:
        assert installation.prepare_startup(checkout,control)["status"]=="unchanged"
        assert update.read_json(control/"startup.json")["checkout_files"]
    write(checkout/"contracts/foundation/example.json",b'{"v":2}\n')
    before=snapshot(installation)
    if migrate_first:
        assert installation.prepare_startup(checkout,control)["status"]=="prepared"
        observed=update.read_json(control/"startup.json")
        plan=update.read_json(installation.control/"bundles"/observed["request_id"]/"manifest.json")
        assert [row["path"] for row in plan["changes"]]==["contracts/foundation/example.json"]
    else:
        with pytest.raises(update.CheckoutConflict):
            installation.prepare_startup(checkout,control)
    assert snapshot(installation)==before


def test_many_retained_files_keep_native_summary_under_64k(separately_applied_source):
    import shutil
    from tests.packaging.test_application_source_update import write
    installation,checkout,control=separately_applied_source
    reviewed=checkout.parent/"many-reviewed"
    shutil.copytree(installation.source,reviewed)
    for index in range(300):
        write(reviewed/("src/agent_rocko/retained_"+str(index)+".py"),b"value=1\n")
    bundle=installation.control/"bundles"/"many-reviewed"
    revision=installation.prepare(reviewed,bundle);installation.apply(bundle,revision)
    assert installation.prepare_startup(checkout,control)["status"]=="unchanged"
    raw=(control/"retained-differences.json").read_bytes()
    assert len(raw)<65536
    summary=update.read_json(control/"retained-differences.json")
    assert len(summary["retained_differences"])<=128
    assert summary["retained_total"]==304 and summary["truncated"] is True
    assert len(update.read_json(control/"retained-details.json")["retained_differences"])==304


def test_unreviewed_or_delegated_candidate_cannot_request_restart(updates):
    owner, context, host, installation, approved = updates
    before = snapshot(installation)
    approved['value'] = False
    with pytest.raises(ValueError, match='independent review'):
        owner.request(context, 'candidate-one', 'checkpoint-one')
    assert not (host / 'pending.guard').exists()
    assert snapshot(installation) == before
    context = ApplicationServiceContext('worker', ApplicationPrincipal.internal('capsule/worker', ('self-build:manage',)))
    with pytest.raises(PermissionError, match='main Rocko'):
        owner.request(context, 'candidate-one', 'checkpoint-one')


@pytest.mark.parametrize('rollback', [False, True])
def test_checked_request_waits_for_jobs_then_delivers_exact_native_outcome(updates, rollback):
    owner, context, host, installation, _ = updates
    before = snapshot(installation)
    result = owner.request(context, 'candidate-one', 'checkpoint-one')
    assert result['state'] == 'queued' and snapshot(installation) == before
    assert owner.request(context, 'candidate-one', 'checkpoint-one') == result
    owner.fabric._active_chat_cancellations['other-chat'] = object()
    owner.scan_page()
    assert not (host / 'pending.guard').exists()
    assert owner.status()['waiting_for']['chat_turns'] == 1  # The wait says why (Source135).
    assert not getattr(owner.fabric._application_services, '_application_maintenance', False)
    owner.fabric._active_chat_cancellations.clear()
    owner.scan_page()
    assert owner.status()['state'] == 'restarting'
    assert 'waiting_for' not in owner.status()
    request = (host / 'pending.guard').read_bytes()
    row = owner._load()
    bundle = installation.control / 'bundles' / row['request_id']
    installation.apply(bundle, row['source_revision'])
    state = 'completed'
    if rollback:
        installation.rollback(bundle, row['source_revision'])
        assert snapshot(installation) == before
        state = 'rolled_back'
    (host / 'results').mkdir()
    (host / 'results' / (row['request_id'] + '.guard')).write_bytes(request + f'status\t{state}\n'.encode())
    owner.scan_page()
    assert owner.status()['state'] == state
    assert owner.status()['request']['source_revision'] == row['source_revision']


def finished(updates, state='completed'):
    owner, context, host, _, _ = updates
    owner.request(context, 'candidate-one', 'checkpoint-one')
    owner.scan_page()
    row = owner._load()
    request = (host / 'pending.guard').read_bytes()
    (host / 'results').mkdir()
    (host / 'results' / (row['request_id'] + '.guard')).write_bytes(request + f'status\t{state}\n'.encode())
    owner.scan_page()
    assert owner.status()['state'] == state
    return owner


@pytest.mark.parametrize('state', ['completed', 'rolled_back'])
def test_a_finished_delivered_update_costs_a_scan_nothing(updates, monkeypatch, state):
    owner = finished(updates, state)
    before = (owner.root / 'request.json').stat().st_mtime_ns
    def forbidden(*args, **kwargs):
        raise AssertionError('a finished update must not reach this')
    monkeypatch.setattr(owner, '_helper', forbidden)
    monkeypatch.setattr(owner.fabric.event_store, 'acquire_execution_lease', forbidden)
    assert owner.scan_page() is False
    assert owner.failure is None
    assert (owner.root / 'request.json').stat().st_mtime_ns == before


def test_a_finished_update_waiting_on_its_notice_is_not_saved_again(updates, monkeypatch):
    owner = finished(updates)
    row = owner._load()
    row['notice_settled'] = False
    owner._save(row)
    before = (owner.root / 'request.json').stat().st_mtime_ns
    started = []
    monkeypatch.setattr(owner, '_start_notice', lambda row: started.append(row['request_id']))
    owner.scan_page()
    owner.scan_page()
    assert started == [row['request_id']] * 2
    assert (owner.root / 'request.json').stat().st_mtime_ns == before


def test_a_cancelled_update_with_no_result_costs_a_scan_nothing(updates, monkeypatch):
    owner, context, host, _, _ = updates
    owner.request(context, 'candidate-one', 'checkpoint-one')
    row = owner._load()
    row['state'] = 'cancelled'
    owner._save(row)
    before = (owner.root / 'request.json').stat().st_mtime_ns
    def forbidden(*args, **kwargs):
        raise AssertionError('a cancelled update must not reach this')
    monkeypatch.setattr(owner, '_helper', forbidden)
    monkeypatch.setattr(owner.fabric.event_store, 'acquire_execution_lease', forbidden)
    assert owner.scan_page() is False
    assert owner.failure is None
    assert (owner.root / 'request.json').stat().st_mtime_ns == before


def test_a_late_result_still_replaces_a_cancelled_update(updates):
    owner = finished(updates)
    row = owner._load()
    row['state'] = 'cancelled'
    owner._save(row)
    owner.scan_page()
    assert owner._load()['state'] == 'completed'


def test_a_completion_waiting_to_be_saved_is_not_skipped(updates):
    owner = finished(updates)
    row = owner._load()
    owner._completion = (row['request_id'], 'failed', 'ValueError')
    owner.scan_page()
    assert owner._load()['continuation_state'] == 'failed'


@pytest.mark.parametrize('damage', [b'not json', b'[]'])
def test_a_damaged_update_file_takes_the_checked_path(updates, damage):
    owner = finished(updates)
    (owner.root / 'request.json').write_bytes(damage)
    assert owner.scan_page() is False
    assert owner.failure


@pytest.mark.parametrize('prior_failure', [None, 'ValueError: retained real failure'])
def test_expected_source_update_lease_contention_is_not_an_update_failure(updates, prior_failure):
    owner, context, host, _, _ = updates
    owner.request(context, 'candidate-one', 'checkpoint-one')
    before = (owner.root / 'request.json').read_bytes()
    owner.failure = prior_failure
    with owner.fabric.event_store.acquire_execution_lease('application-source-update'):
        assert owner.scan_page() is False
        assert owner.status()['failure'] == prior_failure
        assert (owner.root / 'request.json').read_bytes() == before
        assert not (host / 'pending.guard').exists()
    # One ordinary later scan advances the same request, without a busy retry,
    # another model call or a new update identity.
    owner.scan_page()
    assert owner.status()['state'] == 'restarting'
    assert owner.status()['failure'] == prior_failure
    assert (host / 'pending.guard').exists()


@pytest.mark.parametrize('where', ['acquire', 'load'])
def test_source_scan_keeps_system_and_inner_lease_errors_visible(updates, monkeypatch, where):
    import errno
    from agent_rocko.harness_event_store import HarnessExecutionLeaseUnavailable
    owner, context, host, _, _ = updates
    owner.request(context, 'candidate-one', 'checkpoint-one')
    before = (owner.root / 'request.json').read_bytes()
    error = (OSError(errno.ENOLCK, 'lock allocation failed') if where == 'acquire'
             else HarnessExecutionLeaseUnavailable('unexpected inner lease'))
    def fail(*args, **kwargs):
        raise error
    if where == 'acquire':
        monkeypatch.setattr(owner.fabric.event_store, 'acquire_execution_lease', fail)
    else:
        monkeypatch.setattr(owner, '_load', fail)
    assert owner.scan_page() is False
    assert str(error) in owner.failure
    assert (owner.root / 'request.json').read_bytes() == before
    assert not (host / 'pending.guard').exists()


def test_wrong_native_result_is_not_accepted(updates):
    owner, context, host, _, _ = updates
    owner.request(context, 'candidate-one', 'checkpoint-one')
    owner.scan_page()
    row = owner._load()
    raw = (host / 'pending.guard').read_bytes().replace(b'checkpoint-one', b'checkpoint-other')
    (host / 'results').mkdir()
    (host / 'results' / (row['request_id'] + '.guard')).write_bytes(raw + b'status\tcompleted\n')
    owner.scan_page()
    assert owner.status()['state'] == 'restarting'
    assert 'differs from saved request' in owner.failure


def test_maintenance_cannot_latch_while_a_request_is_inflight(updates):
    owner, _, _, _, _ = updates
    registry = owner.fabric._application_services
    registry._active_invocations = 1
    assert not registry.begin_application_maintenance()
    assert not getattr(registry, '_application_maintenance', False)
    registry._active_invocations = 0
    assert registry.begin_application_maintenance()
    ran = []
    context = ApplicationServiceContext('request', ApplicationPrincipal.internal('user', ()))
    result = registry._maintenance_invoke('orchestrators.chat', context, {}, lambda: ran.append(True),
                                          audit_operation='invoke')
    assert result.status == 503 and not ran
    registry.end_application_maintenance()
    registry._maintenance_invoke('orchestrators.chat', context, {}, lambda: ran.append(True), audit_operation='invoke')
    assert ran == [True]


def test_guardian_worker_changed_bytes_are_rejected(tmp_path, monkeypatch):
    host = tmp_path / 'guardian'
    host.mkdir()
    worker = host / 'worker.py'
    worker.write_bytes(b'raise AssertionError("must not execute")')
    monkeypatch.setenv('AGENT_ROCKO_SOURCE_UPDATE_ROOT', str(host))
    monkeypatch.setenv('AGENT_ROCKO_SOURCE_UPDATE_HELPER_SHA256', '0' * 64)
    owner = ApplicationSourceUpdates.__new__(ApplicationSourceUpdates)
    with pytest.raises(ValueError, match='changed'):
        owner._helper()


def test_source_changed_since_candidate_qualification_refuses_before_staging(updates):
    owner, context, host, installation, _ = updates
    before = snapshot(installation)
    owner.authority.assembler.inspect_base = lambda: SimpleNamespace(tree_sha256='new-base')
    with pytest.raises(ValueError, match='baseline changed'):
        owner.request(context, 'stale-candidate', 'checkpoint')
    assert snapshot(installation) == before
    assert not (host / 'pending.guard').exists()
    assert not (installation.control / 'bundles').exists()


KEPT = b"import unittest\n\n\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertTrue(1)\n"
HELPED = (b"import unittest\n\n\nclass T(unittest.TestCase):\n    def invalid(self, value):\n        self.assertFalse(value)\n\n"
          b"    def test_a(self):\n        self.invalid(0)\n")
ADDED = KEPT + b"\n    def check(self, value):\n        self.assertFalse(value)\n\n    def test_b(self):\n        self.check(0)\n"
MARKED = b"import pytest\n" + KEPT


@pytest.mark.parametrize('action,name,before,after,held', [
    ('replace', 'test_kept.py', KEPT, KEPT + b"\n    def test_b(self):\n        assert 2 == 2\n", False),  # keeps test_a, adds one
    ('replace', 'test_kept.py', KEPT, ADDED, False),                                             # a new test and its helper
    ('replace', 'test_kept.py', KEPT, KEPT.replace(b'self.assertTrue(1)', b'self.assertTrue( 1 )  # same'), False),  # layout
    ('replace', 'test_kept.py', KEPT, KEPT + b"\n\nclass U(unittest.TestCase):\n    def setUp(self):\n        self.v = 1\n\n"
     b"    def test_u(self):\n        self.assertEqual(self.v, 1)\n", False),                     # a new class sets itself up
    ('replace', 'test_kept.py', MARKED, MARKED + b"\n\n@pytest.mark.parametrize('v', [1, 2])\ndef test_p(v):\n    assert v\n",
     False),                                                                                     # a new parametrized test
    # Source194 (G1, the user's yes 2026-11-04): an edit to an old test or helper waits, even if it still asserts.
    ('replace', 'test_kept.py', KEPT, KEPT.replace(b'self.assertTrue(1)', b'assert True'), True),   # an old test rewritten
    ('replace', 'test_kept.py', KEPT, HELPED, True),                                             # test_a moved onto a helper
    ('replace', 'test_kept.py', HELPED, HELPED.replace(b'self.assertFalse(value)', b'self.assertFalse(False)'), True),  # helper
    ('replace', 'test_kept.py', KEPT, KEPT + b"\n    def setUp(self):\n        self.skipTest('no')\n"
     b"\n    def test_b(self):\n        assert 2 == 2\n", True),                                 # a setUp on an old class
    ('replace', 'test_kept.py', KEPT, KEPT + b"\n\ndef setup_module():\n    pass\n", True),        # run before every test
    ('replace', 'test_kept.py', KEPT, KEPT + b"\n\nunittest.TestCase.assertTrue = print\n", True),  # new code at import
    ('replace', 'test_kept.py', KEPT, KEPT + b"\n\nsetattr(unittest.TestCase, 'assertTrue', print)\n", True),  # a bare call
    ('replace', 'test_kept.py', KEPT, KEPT + b"\n\ndef test_d(value=print()):\n    assert value is None\n", True),  # at def
    ('replace', 'test_kept.py', KEPT, KEPT + b"\n\ndef unittest():\n    pass\n", True),          # rebinds a name in use
    ('replace', 'test_kept.py', MARKED, MARKED + b"\n\n@pytest.fixture\ndef v():\n    return 1\n", True),  # a new fixture
    ('replace', 'test_kept.py', KEPT, KEPT.replace(b'test_a', b'test_c'), True),                 # dropped a name
    ('replace', 'test_kept.py', KEPT, KEPT.replace(b'self.assertTrue(1)', b'pass'), True),       # emptied the assert
    ('replace', 'test_kept.py', KEPT, b'def broken(:\n', True),                                  # won't parse
    ('delete', 'test_kept.py', KEPT, None, True),
    ('replace', 'helpers.py', KEPT, KEPT, True),                                                 # not a test file
    ('replace', '__init__.py', KEPT, KEPT, True),
])
def test_an_existing_self_build_test_may_change_only_if_it_keeps_its_tests(action, name, before, after, held):
    # Source169 (auditor 005908 item 0): improving a test file must not wait, weakening it must.
    from agent_rocko.application_source_update import SAFETY_TESTS, held_for_user
    row = dict(action=action, path=SAFETY_TESTS + name)
    assert held_for_user([row], lambda _row: (before, after)) == ([row['path']] if held else [])
    assert held_for_user([row]) == [row['path']]  # without the contents, it waits as before


def test_the_gate_reads_the_installed_and_candidate_test_files(updates, monkeypatch):
    # Source169: the request reads both sides by their recorded identity, then lets a kept-tests patch through.
    owner, _context, _host, _installation, _ = updates
    monkeypatch.setattr('agent_rocko.application_source_update.SAFETY_SELF_INSTALL', False)
    path = 'src/agent_rocko/self_build_tests/test_kept.py'
    plan = dict(base_tree_sha256='fixture-base', changes=[dict(action='replace', path=path, before_sha256='b' * 64)])
    owner.authority._read_journal = lambda ident: dict(prepared=dict(candidate_plan=plan))
    reads = []
    monkeypatch.setattr(owner.authority.assembler, 'read_source_file',
                        lambda relative, *, expected_sha256: reads.append(('before', relative, expected_sha256)) or KEPT,
                        raising=False)
    monkeypatch.setattr(owner.authority.assembler, 'read_candidate_file',
                        lambda build, relative: reads.append(('after', relative)) or ADDED, raising=False)
    context = ApplicationServiceContext('workflow-return', ApplicationPrincipal.internal('capsule/rocko', ('self-build:manage',)))
    origin = dict(kind='user_message', stream_id='source-stream', event_id='source-event',
                  event_hash='a' * 64, capsule_id='rocko')
    monkeypatch.setattr('agent_rocko.application_source_update.resolve_workflow_continuation',
                        lambda *args, **kwargs: {'root_id': 'verified-root'})
    owner.workflow.delivery = SimpleNamespace(journal=SimpleNamespace(root=lambda ident: dict(origin=origin)))
    assert owner.request(context, 'reviewed-candidate', 'checkpoint-one')['state'] == 'queued'
    assert reads == [('before', path, 'b' * 64), ('after', path)]


@pytest.mark.parametrize('actor,change,self_install,held', [
    ('capsule/rocko', ('replace', 'src/agent_rocko/production_self_build.py'), False, True),
    ('capsule/rocko', ('delete', 'src/agent_rocko/self_build_tests/test_harness_regressions.py'), False, True),
    ('capsule/rocko', ('add', 'src/agent_rocko/self_build_tests/conftest.py'), False, True),
    ('capsule/rocko', ('add', 'src/agent_rocko/self_build_tests/test_new_check.py'), False, False),
    ('capsule/rocko', ('replace', 'src/agent_rocko/chat_markdown.py'), False, False),
    ('capsule/rocko', ('replace', 'src/agent_rocko/production_self_build.py'), True, False),
    ('capsule/rocko', ('replace', 'src/agent_rocko/harness_settings.py'), True, True),
    ('capsule/rocko', ('replace', 'src/agent_rocko/application_source_update.py'), True, True),
    ('capsule/rocko', ('replace', 'src/agent_rocko/task_connection_setup.py'), True, True),
    ('capsule/rocko', ('replace', 'src/agent_rocko/endpoint_configuration_service.py'), True, True),
    ('capsule/rocko', ('replace', 'src/agent_rocko/staged_self_build.py'), False, True),
    # Source168: the rest of the candidate-to-install chain, and the package the checker imports first.
    ('capsule/rocko', ('replace', 'src/agent_rocko/candidate_qualification_authority.py'), False, True),
    ('capsule/rocko', ('replace', 'src/agent_rocko/reviewer_contract.py'), False, True),
    ('capsule/rocko', ('replace', 'src/agent_rocko/self_build_baseline_checks.py'), False, True),
    ('capsule/rocko', ('replace', 'src/agent_rocko/mediated_self_build.py'), False, True),
    ('capsule/rocko', ('replace', 'src/agent_rocko/orchestration_review.py'), False, True),
    ('capsule/rocko', ('replace', 'src/agent_rocko/__init__.py'), False, True),
    ('user', ('replace', 'src/agent_rocko/application_source_update.py'), False, False)])
def test_a_self_build_of_the_safety_checks_waits_for_the_user(updates, monkeypatch, actor, change, self_install, held):
    # G1 (Source161; the user's default "Wait for me"): main Rocko cannot self-install a change to the checks that
    # qualify it; the user's own Apply can. The gate and its setting wait even when the setting allows the rest.
    owner, context, host, installation, _ = updates
    monkeypatch.setattr('agent_rocko.application_source_update.SAFETY_SELF_INSTALL', self_install)
    plan = dict(base_tree_sha256='fixture-base', changes=[dict(action=change[0], path=change[1])])
    owner.authority._read_journal = lambda ident: dict(prepared=dict(candidate_plan=plan))
    if actor != 'user':
        context = ApplicationServiceContext('workflow-return', ApplicationPrincipal.internal(actor, ('self-build:manage',)))
        origin = dict(kind='user_message', stream_id='source-stream', event_id='source-event',
                      event_hash='a' * 64, capsule_id='rocko')
        monkeypatch.setattr('agent_rocko.application_source_update.resolve_workflow_continuation',
                            lambda *args, **kwargs: {'root_id': 'verified-root'})
        owner.workflow.delivery = SimpleNamespace(journal=SimpleNamespace(root=lambda ident: dict(origin=origin)))
    before = snapshot(installation)
    if not held:
        assert owner.request(context, 'reviewed-candidate', 'checkpoint-one')['state'] == 'queued'
        return
    with pytest.raises(PermissionError) as refused:
        owner.request(context, 'reviewed-candidate', 'checkpoint-one')
    message = str(refused.value)
    assert change[1] in message and 'reviewed-candidate' in message and 'checkpoint-one' in message
    assert 'Do not retry' in message
    assert snapshot(installation) == before and owner._load() is None
    assert not (installation.control / 'bundles').exists()


def test_main_workflow_return_preserves_its_original_user_task(updates, monkeypatch):
    owner, context, host, installation, _ = updates
    context = ApplicationServiceContext('workflow-return', ApplicationPrincipal.internal('capsule/rocko', ('self-build:manage',)))
    origin = dict(kind='user_message', stream_id='source-stream', event_id='source-event',
                  event_hash='a' * 64, capsule_id='rocko')
    monkeypatch.setattr('agent_rocko.application_source_update.resolve_workflow_continuation',
                        lambda *args, **kwargs: {'root_id': 'verified-root'})
    owner.workflow.delivery = SimpleNamespace(journal=SimpleNamespace(root=lambda ident: dict(origin=origin)))
    assert owner.request(context, 'reviewed-candidate', 'checkpoint')['state'] == 'queued'
    assert owner._load()['origin'] == origin
    assert not (host / 'pending.guard').exists()


def test_a_queued_update_cancelled_after_an_hour_tells_its_task(updates, monkeypatch):
    owner, context, host, _, _ = updates
    context = ApplicationServiceContext('workflow-return', ApplicationPrincipal.internal('capsule/rocko', ('self-build:manage',)))
    origin = dict(kind='user_message', stream_id='source-stream', event_id='source-event',
                  event_hash='a' * 64, capsule_id='rocko')
    monkeypatch.setattr('agent_rocko.application_source_update.resolve_workflow_continuation',
                        lambda *args, **kwargs: {'root_id': 'verified-root'})
    owner.workflow.delivery = SimpleNamespace(journal=SimpleNamespace(root=lambda ident: dict(origin=origin)))
    owner.request(context, 'reviewed-candidate', 'checkpoint')
    row = owner._load()
    row['created_at_ns'] -= 3601 * 10**9
    owner._save(row)
    started = []
    monkeypatch.setattr(owner, '_start_notice', lambda row: started.append(row['state']))
    owner.scan_page()
    assert owner._load()['state'] == 'cancelled' and not (host / 'pending.guard').exists()
    assert not owner._settled()  # Not settled until its notice is, so the next scan tries again.
    owner.scan_page()
    assert started == ['cancelled', 'cancelled']
    row = owner._load()
    row['notice_settled'] = True
    owner._save(row)
    assert owner._settled()


def test_ui_session_refresh_replays_the_same_logical_user_update(updates):
    owner, _, _, _, _ = updates
    def context(session):
        return ApplicationServiceContext(session, ApplicationPrincipal.internal(
            'first-party-ui:' + session, ('self-build:manage',)))
    first = owner.request(context('first'), 'candidate', 'checkpoint')
    second = owner.request(context('refreshed'), 'candidate', 'checkpoint')
    assert second == first
    assert owner._load()['requested_by'] == 'user'


@pytest.mark.parametrize('state', ['completed', 'cancelled'])
def test_update_notice_uses_real_harness_notification_and_replays_without_new_inference(tmp_path, state):
    from contextlib import contextmanager
    from agent_rocko.application_source_update import ApplicationUpdateNotice, EVENT
    from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
    from .test_model_harness_runtime import _runtime, _session
    runtime, worker, _ = _runtime(tmp_path, ['The checked source update is complete.'])
    session = _session()
    runtime._ensure_session(session)
    event = runtime.store.append_command(command_id='native-result', command={'result': 'completed'},
        stream_id=session_stream_id(session), stream_kind='session', session=session,
        operation_id=None, correlation_id='source-update-one', events=(HarnessEventSpec(EVENT,
            dict(request_id='source-update-one', owner_capsule_id='rocko', state=state,
                 source_revision='a' * 64, checkpoint_id='checkpoint')),))[0]
    notice = ApplicationUpdateNotice(event=event)
    def validate(actual_session, actual_notice):
        assert actual_session == session and actual_notice == notice
    @contextmanager
    def admission(request, binding, **kwargs):
        def execute(actual, actual_binding, **options):
            assert actual == request and actual_binding == binding
            return worker.execute(actual, **options)
        yield execute
    try:
        first = runtime.notify(session, notice=notice, validate_notice=validate, model_admission=admission)
        again = runtime.notify(session, notice=notice, validate_notice=validate, model_admission=admission)
        assert first.status == 'completed' and again.replayed
        assert len(worker.requests) == 1
        events = runtime.store.read_correlation(event.stream_id, notice.request_id)
        assert sum(e.event_type == 'chat.notification.message' for e in events) == 1
        assert not any(e.event_type == 'chat.user.message' for e in events)
    finally:
        runtime.stop_active()


def test_application_approval_resume_is_bound_to_exact_owner_and_paused_notice(updates, monkeypatch):
    from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
    from .test_model_harness_runtime import _session
    owner, context, _, _, _ = updates
    owner.request(context, 'candidate', 'checkpoint')
    capsule = SimpleNamespace(session=_session(), capsule_id='rocko')
    origin = SimpleNamespace(correlation_id='original', stream_id=session_stream_id(capsule.session))
    monkeypatch.setattr(owner, '_origin', lambda row: (capsule, origin))
    monkeypatch.setattr(owner, 'validate_notice', lambda *args: None)
    row = owner._load()
    row.update(state='completed', notice_settled=False)
    owner._save(row)
    notice = owner._notice(row)
    def append(kind):
        owner.fabric.event_store.append_command(command_id=kind, command={'kind':kind},
            stream_id=origin.stream_id, stream_kind='session', session=capsule.session,
            operation_id=None, correlation_id=notice.request_id, events=(HarnessEventSpec(kind, {}),))
    append('model.execution.started')
    with pytest.raises(ValueError, match='paused'):
        owner.request_resume(row['request_id'], capsule_id='rocko', request_id=notice.request_id)
    append('model.execution.paused')
    with pytest.raises(PermissionError, match='owner'):
        owner.request_resume(row['request_id'], capsule_id='other', request_id=notice.request_id)
    result = owner.request_resume(row['request_id'], capsule_id='rocko', request_id=notice.request_id)
    assert result['status'] == 'resume_requested' and owner._load()['resume_requested']


def test_retained_source_export_has_exact_bytes_and_deletions_then_cleans_on_convergence(separately_applied_source):
    import json
    import zipfile
    from tests.packaging.test_application_source_update import write
    installation,checkout,control=separately_applied_source
    assert installation.prepare_startup(checkout,control)['status']=='unchanged'
    target=control/'retained-installed-source.zip'
    assert target.stat().st_size <= 8*1024*1024
    with zipfile.ZipFile(target) as archive:
        manifest=json.loads(archive.read('RETAINED-SOURCE.json'))
        assert set(manifest['files'])=={'src/agent_rocko/__init__.py','src/agent_rocko/ui/app.js','src/agent_rocko/new.py'}
        assert manifest['deleted_paths']==['src/agent_rocko/remove.py']
        for name,sha in manifest['files'].items():
            raw=archive.read(name)
            assert raw==(installation.source/name).read_bytes()
            assert update.hashlib.sha256(raw).hexdigest()==sha
            write(checkout/name,raw)
    (checkout/'src/agent_rocko/remove.py').unlink()
    assert installation.prepare_startup(checkout,control)['status']=='unchanged'
    assert not target.exists()
    assert update.read_json(control/'retained-details.json')['retained_differences']==[]


def test_runtime_change_requires_convergence_before_seeding_new_checkout_build(separately_applied_source):
    import shutil
    installation,checkout,control=separately_applied_source
    installation.marker.write_text('build-'+'b'*64)
    with pytest.raises(update.CheckoutConflict,match='Checkout conflicts'):
        installation.prepare_startup(checkout,control)
    assert not (control/'pending.guard').exists()
    # Simulate a coherently installed new image: operator explicitly adopts its
    # application source. No old installed-vs-checkout divergence is guessed away.
    for folder in ('src','contracts'):
        shutil.rmtree(checkout/folder)
        shutil.copytree(installation.source/folder,checkout/folder)
    assert installation.prepare_startup(checkout,control)['status']=='unchanged'
    assert update.read_json(control/'startup.json')['checkout_build_id']=='build-'+'b'*64
