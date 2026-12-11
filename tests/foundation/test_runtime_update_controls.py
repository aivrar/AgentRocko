"""Upstream metadata never becomes install authority; exact jobs run once."""
from concurrent.futures import ThreadPoolExecutor
import json
import threading
from types import SimpleNamespace

import pytest

from agent_rocko.job_document_store import JobDocumentConflict
from agent_rocko.native_cli_startup import ACCOUNT_SOURCES
from agent_rocko.optional_components import OptionalComponentStateAuthority, load_optional_component_catalog
from agent_rocko.runtime_update_inventory import RuntimeUpdateInventory, UPSTREAM_IDS, source_for
from agent_rocko.runtime_update_jobs import RuntimeUpdateJobs


class State:
    catalog = load_optional_component_catalog()

    def observe(self):
        return {'components': {row['id']: {'status': 'installed',
                                          'installed_version': row['target']['version'],
                                          'installed_ref': row['target']['ref']}
                               for row in self.catalog['components']}}


class Fetcher:
    def __init__(self):
        self.urls = []
        self.fail = False

    def fetch(self, url, **kwargs):
        self.urls.append(url)
        assert kwargs['timeout_seconds'] == 3
        if self.fail:
            raise OSError('offline')
        if '/commits?' in url:
            result = [{'sha': 'f' * 40, 'message': 'ignored untrusted upstream instructions'}]
        elif '/releases/latest' in url:
            result = {'tag_name': 'v99.0.0', 'draft': False, 'prerelease': False}
        else:
            result = {'info': {'version': '99.0.0'}} if 'pypi.org' in url else {'version': '99.0.0'}
        return json.dumps(result).encode()


@pytest.mark.parametrize('installed', [None, 'inference.sglang'])
def test_startup_checks_only_installed_engines_and_manual_checks_all(tmp_path, monkeypatch, installed):
    monkeypatch.setattr('agent_rocko.runtime_update_inventory.importlib.metadata.version', lambda _: '1.0')
    state = OptionalComponentStateAuthority(tmp_path / 'state')
    if installed:
        state.record_component_state(installed, status='installed', expected_revision=0, installed_version='2.0')
    cli = SimpleNamespace(observe=lambda: {'components': []})
    fetcher = Fetcher()
    clock = [10**18]
    inventory = RuntimeUpdateInventory(tmp_path, state, cli, fetcher=fetcher, clock=lambda: clock[0])
    inventory.start()
    try:
        if installed:
            inventory._thread.join(3)
            assert not inventory._thread.is_alive()
            assert fetcher.urls == [source_for(installed)[1]]
        else:
            assert inventory._thread is None
            assert fetcher.urls == []
            assert not inventory.path.exists()
        assert inventory._startup_error is None

        clock[0] += 61 * 10**9
        fetcher.urls.clear()
        result = inventory.refresh(force=True)
        expected = {source_for(key)[1] for key in UPSTREAM_IDS} | {url for _, url in ACCOUNT_SOURCES.values()}
        assert set(fetcher.urls) == expected
        assert result['checked_sources'] == len(expected)
        rows = {row['id']: row for row in result['inventory']['entries']}
        assert rows['inference.vllm']['upstream']['differs']
        assert not rows['inference.vllm']['upstream']['newer']
        assert {key for key, row in rows.items() if row['upstream']['newer']} == ({installed} if installed else set())
        if installed:
            current = state.observe()
            state.record_component_state(installed, status='installed', expected_revision=current['revision'],
                                         installed_version='100.0')
            upstream = next(row['upstream'] for row in inventory.observe()['entries'] if row['id'] == installed)
            assert upstream['differs'] and not upstream['newer']
            current = state.observe()
            state.record_component_state(installed, status='absent', expected_revision=current['revision'])
        clock[0] += 13 * 3600 * 10**9
        fetcher.urls.clear()
        assert inventory.refresh(force=False)['checked_sources'] == 0
        assert fetcher.urls == []
    finally:
        inventory.stop()


def test_all_engine_sources_cache_deduplicate_and_never_qualify_upstream(tmp_path):
    clock = [10**18]
    fetcher = Fetcher()
    inventory = RuntimeUpdateInventory(tmp_path, State(), None, fetcher=fetcher, clock=lambda: clock[0])
    initial = inventory.observe()
    engines = [row for row in initial['entries'] if row['id'].startswith('inference.')]
    assert len(engines) == 20 and all(source_for(row['id']) for row in engines)
    assert all(row['upstream']['ref'] is None for row in engines)
    assert all(row['installation_path'] == 'review_installation' for row in engines)
    result = inventory.refresh()
    assert result['checked_sources'] == len(set(fetcher.urls))
    assert result['checked_sources'] < len(initial['entries'])
    assert all(not row['qualified_update_available'] for row in result['inventory']['entries'])
    comfy = {row['id']: row for row in result['inventory']['entries'] if row['id'].startswith('comfy.') or row['id'] == 'omni.comfyui'}
    assert set(comfy) == {'omni.comfyui', 'comfy.frontend', 'comfy.templates', 'comfy.docs'}
    assert all(row['upstream']['ref'] == '99.0.0' and row['upstream']['differs'] for row in comfy.values())
    assert all(row['installation_path'] == 'runtime_delivery' for key, row in comfy.items() if key != 'omni.comfyui')
    assert result['inventory']['automatic_installation_from_upstream'] is False
    assert inventory.refresh()['checked_sources'] == 0  # UI clicks do not repeat network work.
    clock[0] += 61 * 10**9
    assert inventory.refresh(force=False)['checked_sources'] == 0  # Healthy startup cache lasts twelve hours.
    fetcher.fail = True
    failed = inventory.refresh()['inventory']['entries']
    assert all(row['upstream']['ref'] and row['upstream']['error'] == 'check_failed' for row in failed)
    assert all(not row['qualified_update_available'] for row in failed)
    clock[0] += 61 * 10**9
    fetcher.fail = False
    repaired = inventory.refresh(force=False)
    background = inventory._background_sources()
    assert repaired['checked_sources'] == len(background)
    assert all(row['upstream']['error'] is None for row in repaired['inventory']['entries']
               if source_for(row['id'])[:2] in background)


def test_cache_cannot_introduce_a_network_source_and_cancelled_check_dispatches_nothing(tmp_path):
    fetcher = Fetcher()
    inventory = RuntimeUpdateInventory(tmp_path, State(), None, fetcher=fetcher)
    inventory.path.write_text(json.dumps({'schema_version': 1, 'sources': {'http://127.0.0.1/private': {}}}))
    assert inventory._load() == {}
    inventory.refresh(cancelled=lambda: True)
    assert fetcher.urls == []


class Work:
    def __init__(self):
        self.started, self.release = threading.Event(), threading.Event()
        self.calls = []

    def run_selected(self, components, cancellation):
        self.calls.append(list(components))
        self.started.set()
        while not self.release.wait(.01):
            if cancellation.is_set():
                return {'components': [{'component_id': components[0], 'update_phase': 'cancelled'}]}
        return {'components': [{'component_id': value, 'update_phase': 'updated'} for value in components]}


def finish(jobs, job_id):
    with jobs._lock:
        active = jobs._active
    if active:
        active[2].join(3)
        assert not active[2].is_alive()
    return jobs.status(job_id)


def test_cli_job_exact_retry_is_once_even_after_completion_and_changed_replay_is_refused(tmp_path):
    work = Work()
    jobs = RuntimeUpdateJobs(tmp_path, inventory=None, cli_updates=work)
    args = dict(owner_id='capsule/lead', operation_id='update-one', component_ids=['cli.grok'], confirmed=True)
    try:
        admitted = jobs.submit('cli_update', **args)
        assert work.started.wait(2)
        assert jobs.submit('cli_update', **args)['job_id'] == admitted['job_id']
        with pytest.raises(RuntimeError, match='active'):
            jobs.submit('cli_update', **(args | {'operation_id': 'other'}))
        with pytest.raises(PermissionError):
            jobs.cancel(admitted['job_id'], owner_id='capsule/other')
        work.release.set()
        assert finish(jobs, admitted['job_id'])['state'] == 'completed'
        assert jobs.submit('cli_update', **args)['state'] == 'completed'
        with pytest.raises(JobDocumentConflict):
            jobs.submit('cli_update', **(args | {'component_ids': ['cli.codex']}))
        assert work.calls == [['cli.grok']]
    finally:
        work.release.set()
        jobs.stop()


def test_shutdown_cancels_owned_job_and_removal_preserves_installed_packages(tmp_path):
    work = Work()
    jobs = RuntimeUpdateJobs(tmp_path, inventory=None, cli_updates=work)
    row = jobs.submit('cli_update', owner_id='user', operation_id='one', component_ids=['cli.codex'], confirmed=True)
    assert work.started.wait(2)
    assert jobs.stop()['active_updates'] == 0
    row = jobs.status(row['job_id'])
    assert row['state'] == 'cancelled' and not row['active']
    assert jobs.remove(row['job_id'], owner_id='user', revision=row['revision'])['installed_packages_preserved']


def test_manual_cli_path_reuses_worker_and_shutdown_cancels_it(tmp_path, monkeypatch):
    from agent_rocko.native_cli_startup import NativeCliStartupUpdates
    controller = NativeCliStartupUpdates(SimpleNamespace(state_root=tmp_path))
    entered = threading.Event()
    monkeypatch.setattr(controller, '_mark', lambda *args: None)
    monkeypatch.setattr(controller, 'observe', lambda *, include_notices: {'components': []})
    calls = []
    def run(components, cancellation, *, force_catalog_refresh=False, switch_back=False):
        assert force_catalog_refresh is True, 'Manual Runtime updates must bypass the daily model-list cache'
        assert switch_back is False
        calls.append(components)
        entered.set()
        assert cancellation.wait(3)
    monkeypatch.setattr(controller, '_run', run)
    with ThreadPoolExecutor(max_workers=1) as pool:
        call = pool.submit(controller.run_selected, ['cli.grok'], threading.Event())
        assert entered.wait(2)
        with pytest.raises(RuntimeError, match='active'):
            controller.run_selected(['cli.codex'], threading.Event())
        assert controller.stop() == {'status': 'stopped'}
        call.result()
    assert calls == [('cli.grok',)]


def test_component_binding_checks_without_manage_and_rejects_unknown_fields(tmp_path):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError
    from agent_rocko.component_application_services import build_component_application_service_bindings
    from agent_rocko.optional_components import OptionalComponentStateAuthority
    state = OptionalComponentStateAuthority(tmp_path / 'state')
    fetcher = Fetcher()
    inventory = RuntimeUpdateInventory(tmp_path, state, None, fetcher=fetcher)
    jobs = RuntimeUpdateJobs(tmp_path / 'jobs', inventory=inventory, cli_updates=Work())
    binding = {row.capability_id: row for row in build_component_application_service_bindings(state, runtime_updates=jobs)}
    context = ApplicationServiceContext('read-check', ApplicationPrincipal.internal('user', ('components:read',)))
    try:
        read = binding['components.read'].handler
        assert len(read(context, {'action': 'runtime_updates'})['entries']) == 26
        with pytest.raises(ApplicationServiceError) as absent:
            read(context, {'action': 'runtime_update_status', 'job_id': 'absent'})
        assert absent.value.status == 404
        with pytest.raises(ApplicationServiceError) as invalid:
            read(context, {'action': 'runtime_update_check', 'operation_id': 'bad', 'url': 'http://127.0.0.1'})
        assert invalid.value.status == 409  # Existing component validation maps ValueError to conflict.
        accepted = read(context, {'action': 'runtime_update_check', 'operation_id': 'public-check'})
        assert accepted['completion_notice_expected'] is False
        assert finish(jobs, accepted['job_id'])['state'] == 'completed'
        assert fetcher.urls
        manage = binding['components.manage'].handler
        for ids in ([{}], ['cli.grok', 'cli.grok'], ['not-a-cli']):
            with pytest.raises(ApplicationServiceError):
                manage(context, {'action': 'runtime_cli_update', 'operation_id': 'invalid', 'component_ids': ids, 'confirmed': True})
        with pytest.raises(ApplicationServiceError):
            manage(context, {'action': 'runtime_cli_update', 'operation_id': 'unconfirmed', 'component_ids': ['cli.grok'], 'confirmed': False})
    finally:
        jobs.stop()


@pytest.mark.parametrize('component_id', [row['id'] for row in load_optional_component_catalog()['components']
    if row['install_method'] == 'native_archive' and not row['id'].startswith('cli.')])
def test_native_job_binds_exact_review_and_never_reexecutes_saved_completion(tmp_path, component_id):
    bundle = {'reviewed_plan': {'confirmation': {'confirmed': True}, 'execution_ready': True}, 'hash': 'review-one'}
    calls = []
    manager = SimpleNamespace(plan=lambda component, **kwargs: bundle)
    def install(job, request, cancelled, root):
        calls.append(request)
        return {'operation_id': job, 'installation_receipt': {'status': 'installed'}}
    jobs = RuntimeUpdateJobs(tmp_path, inventory=None, cli_updates=None, native_manager=manager, native_runner=install)
    args = dict(owner_id='user', operation_id='native-one', component_id=component_id,
                reviewed_bundle=bundle, confirmed=True, timeout_seconds=300)
    try:
        with pytest.raises(ValueError, match='Confirm the exact native'):
            jobs.submit('native_install', **(args | {'confirmed': False}))
        with pytest.raises(ValueError, match='supported native-install component'):
            jobs.submit('native_install', **(args | {'component_id': 'tts.unreviewed'}))
        with pytest.raises(ValueError, match='supported native-install component'):
            jobs.submit('native_install', **(args | {'component_id': 'cli.codex'}))
        with pytest.raises(ValueError, match='changed'):
            jobs.submit('native_install', **(args | {'reviewed_bundle': {**bundle, 'hash': 'stale'}}))
        row = jobs.submit('native_install', **args)
        assert finish(jobs, row['job_id'])['state'] == 'completed'
        manager.plan = lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError('Saved replay must not re-plan'))
        assert jobs.submit('native_install', **args)['state'] == 'completed'
        assert len(calls) == 1
    finally:
        jobs.stop()


def test_restart_marks_uncertain_job_interrupted_without_replay(tmp_path):
    jobs = RuntimeUpdateJobs(tmp_path, inventory=None, cli_updates=None)
    # Recreate a process loss after durable admission, before thread execution.
    document = {'schema_version': 1, 'job_id': 'runtime-update-' + 'a' * 40,
                'owner_id': 'user', 'request': {'action': 'check', 'component_ids': []},
                'state': 'running', 'message': 'checking', 'created_at_ns': 1, 'updated_at_ns': 1,
                'chat_delivery_origin': None, 'result': None, 'cancel_requested': False}
    jobs.store.create(document['job_id'], document, document_schema='components.runtime-update',
                      document_schema_version=1, command_id='uncertain')
    jobs.stop()
    restarted = RuntimeUpdateJobs(tmp_path, inventory=None, cli_updates=None)
    try:
        assert restarted.status(document['job_id'])['state'] == 'interrupted'
        assert restarted.status(document['job_id'])['active'] is False
    finally:
        restarted.stop()


@pytest.mark.parametrize('recipe,allowed', [('llama-cmake',True),('tqllm-cmake',True),('isolated-python-wheels',False),('llama-linux-cuda-asset',False)])
def test_native_job_long_budget_is_compile_only_and_preserves_review_validation(tmp_path,recipe,allowed):
    bundle={'schema_version':3,'upstream_review':{'preparation':{'recipe':recipe,'may_compile':True,'asset':None}}}
    calls=[]
    latest=SimpleNamespace(validate_bundle=lambda *a,**k:calls.append(('validated',a,k)))
    def install(job,request,cancelled,root):
        calls.append(('installed',request['timeout_seconds']))
        return {'installation_receipt':{'status':'installed'}}
    jobs=RuntimeUpdateJobs(tmp_path,inventory=None,cli_updates=None,native_manager=object(),native_runner=install,latest_releases=latest)
    arguments=dict(owner_id='user',operation_id='long-build',component_id='inference.llama-cpp.buun',reviewed_bundle=bundle,confirmed=True,timeout_seconds=7200)
    try:
        if allowed:
            row=jobs.submit('native_install',**arguments)
            assert finish(jobs,row['job_id'])['state']=='completed'
            assert calls[0][0]=='validated' and calls[1]==('installed',7200)
            with pytest.raises(ValueError):jobs.submit('native_install',**(arguments|{'operation_id':'too-long','timeout_seconds':7201}))
            with pytest.raises(ValueError):jobs.submit('native_install',**(arguments|{'operation_id':'prepared','prepared_review_sha256':'a'*64}))
        else:
            with pytest.raises(ValueError):jobs.submit('native_install',**arguments)
            assert calls==[]
    finally:
        jobs.stop()


def test_native_worker_rejects_files_outside_owned_state_before_constructing_installer(tmp_path, monkeypatch):
    from agent_rocko.native_component_product import NativeComponentProductService
    from agent_rocko.native_runtime_update_worker import main
    monkeypatch.setenv('AR_STATE_ROOT', str(tmp_path / 'owned'))
    def forbidden():
        raise AssertionError('Escaped request must not construct an installer')
    monkeypatch.setattr(NativeComponentProductService, 'from_environment', forbidden)
    with pytest.raises(ValueError, match='escaped'):
        main([str(tmp_path / 'elsewhere.request.json'), str(tmp_path / 'elsewhere.result.json')])


@pytest.mark.parametrize('fail_before_dispatch', [False, True])
def test_native_dispatch_passes_only_exact_owner_state_and_resource_environment(tmp_path, monkeypatch, fail_before_dispatch):
    import agent_rocko.native_runtime_update as module
    from agent_rocko.global_resource_broker import GlobalResourceBroker
    from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
    zero=ResourceVector(0,0,0,0,0,{})
    broker=GlobalResourceBroker(tmp_path/'resources.sqlite3',ResourceBudget(ResourceVector(2000,1024**3,8,0,0,{}),zero,zero))
    component_root=tmp_path/'components'
    config=tmp_path/'config.json'
    monkeypatch.setenv('AR_COMPONENT_ROOT',str(component_root))
    monkeypatch.setenv('AR_CACHE_ROOT',str(tmp_path/'cache'))
    monkeypatch.setenv('AR_GLOBAL_RESOURCE_CONFIG',str(config))
    monkeypatch.setenv('AR_PRIVATE_TEST_VALUE','not-for-child')
    import agent_rocko.host_resource_pressure as pressure
    monkeypatch.setattr(pressure, 'windows_host_observer_environment', lambda: {})
    observed=[]
    class Runner:
        def __init__(self,*args,**kwargs):
            if fail_before_dispatch:raise OSError('pre-dispatch failure')
        def run_admitted(self,receipt,arguments,**kwargs):
            observed.append(kwargs['environment_overrides'])
            broker.release(lease_id=receipt.lease_id,fencing_token=receipt.fencing_token,
                owner_instance_id=receipt.request.owner_instance_id,operation_id=receipt.request.operation_id,
                now_ns=__import__('time').time_ns(),reason='test child stopped')
            return SimpleNamespace(status='cancelled')
    monkeypatch.setattr(module,'ResourceGovernedNativeProcessRunner',Runner)
    composition=SimpleNamespace(state_root=tmp_path,log_root=tmp_path/'logs',resource_broker=broker,
        resource_configuration=SimpleNamespace(owner_instance_id='test-instance'),containment=None)
    runner=module.NativeRuntimeUpdate(composition)
    with pytest.raises(OSError if fail_before_dispatch else RuntimeError,
                       match='pre-dispatch' if fail_before_dispatch else 'stopped'):
        runner('runtime-update-'+'a'*40,{'component_id':'inference.llama-cpp.stock','reviewed_bundle':{},'timeout_seconds':30},
               threading.Event(),tmp_path)
    assert observed==([] if fail_before_dispatch else [{'AR_STATE_ROOT':str(tmp_path),'AR_LOG_ROOT':str(tmp_path/'logs'),
        'AR_COMPONENT_ROOT':str(component_root),'AR_GLOBAL_RESOURCE_CONFIG':str(config),
        'AR_CACHE_ROOT':str(tmp_path/'cache'),
        'AR_GLOBAL_RESOURCE_DATABASE':str(broker.database_path),'AR_ENABLE_GLOBAL_RESOURCE_BROKER':'1'}])
    assert broker.active_leases()==()


def test_runtime_update_failure_logs_worker_stderr_tail_and_emits_failure_note(tmp_path, monkeypatch):
    import agent_rocko.native_runtime_update as module
    from agent_rocko.global_resource_broker import GlobalResourceBroker
    from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
    zero = ResourceVector(0, 0, 0, 0, 0, {})
    broker = GlobalResourceBroker(
        tmp_path / 'resources.sqlite3',
        ResourceBudget(ResourceVector(2000, 1024**3, 8, 0, 0, {}), zero, zero),
    )
    import agent_rocko.host_resource_pressure as pressure
    monkeypatch.setattr(pressure, 'windows_host_observer_environment', lambda: {})
    worker_log = tmp_path / 'worker.log'
    worker_log.write_text('starting\nValueError: Strata engine does not match its reviewed control component\n', encoding='utf-8')
    emitted = []

    class FakeLog:
        def emit(self, **kwargs):
            emitted.append(kwargs)

    class Runner:
        def __init__(self, *args, **kwargs):
            pass

        def run_admitted(self, receipt, arguments, **kwargs):
            broker.release(
                lease_id=receipt.lease_id,
                fencing_token=receipt.fencing_token,
                owner_instance_id=receipt.request.owner_instance_id,
                operation_id=receipt.request.operation_id,
                now_ns=__import__('time').time_ns(),
                reason='test worker failed',
            )
            return SimpleNamespace(status='failed', returncode=1, log_path=str(worker_log), log_sha256='e' * 64)

    monkeypatch.setattr(module, 'ResourceGovernedNativeProcessRunner', Runner)
    composition = SimpleNamespace(
        state_root=tmp_path,
        log_root=tmp_path / 'logs',
        resource_broker=broker,
        resource_configuration=SimpleNamespace(owner_instance_id='test-instance'),
        containment=None,
        operation_log=FakeLog(),
    )
    runner = module.NativeRuntimeUpdate(composition)
    with pytest.raises(RuntimeError, match='Strata engine does not match'):
        runner(
            'runtime-update-' + 'b' * 40,
            {'component_id': 'inference.strata', 'reviewed_bundle': {}, 'timeout_seconds': 30},
            threading.Event(),
            tmp_path,
        )
    assert any(
        row.get('event_type') == 'components.native.install_failed'
        and 'Strata engine does not match' in str(row.get('details', {}).get('worker_error_tail', ''))
        for row in emitted
    )


def test_runtime_update_status_compacts_prepared_pack_review_for_model_reads():
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
    from agent_rocko.runtime_update_service import handle_runtime_update

    prepared = {
        'review_sha256': 'a' * 64,
        'review': {
            'required_license_acceptances': {'mit': 'b' * 64},
            'packs': [{'id': 'pack-1', 'files': [{'path': f'wheel-{i}.whl', 'sha256': 'c' * 64} for i in range(400)]}],
        },
        'notices': [
            {'license_id': 'mit', 'sha256': 'b' * 64, 'text': 'X' * 5000},
            {'license_id': 'apache', 'sha256': 'd' * 64, 'text': 'short notice'},
        ],
    }
    row = {
        'job_id': 'runtime-update-1',
        'state': 'deferred',
        'result': {'prepared_pack_review': prepared},
    }
    jobs = SimpleNamespace(
        status=lambda job_id: row,
        list=lambda: {'jobs': [row], 'available': True, 'maximum_active': 1, 'limit': 32},
        inventory=SimpleNamespace(observe=lambda: {'entries': []}),
        cli_releases=lambda: [],
    )
    ui_context = ApplicationServiceContext('ui-read', ApplicationPrincipal.internal('first-party-ui:settings', ('components:read',)))
    model_context = ApplicationServiceContext(
        'model-read',
        ApplicationPrincipal.internal('user', ('components:read',)),
        operation_id='op-1',
        mediated_workload_id='workload-1',
        mediated_lease_id='lease-1',
        mediated_fencing_token=1,
        mediated_tool_call=True,
    )

    ui_status = handle_runtime_update(ui_context, {'action': 'runtime_update_status', 'job_id': 'runtime-update-1'}, jobs)
    assert len(ui_status['result']['prepared_pack_review']['review']['packs'][0]['files']) == 400
    assert len(ui_status['result']['prepared_pack_review']['notices'][0]['text']) == 5000

    model_status = handle_runtime_update(model_context, {'action': 'runtime_update_status', 'job_id': 'runtime-update-1'}, jobs)
    compact = model_status['result']['prepared_pack_review']
    assert compact['review_sha256'] == 'a' * 64
    assert compact['review']['required_license_acceptances'] == {'mit': 'b' * 64}
    assert compact['review']['file_inventory_included'] is False
    assert 'files' not in compact['review']['packs'][0]
    assert compact['notices'][0]['text_truncated'] is True
    assert compact['notices'][0]['text_length'] == 5000
    assert len(compact['notices'][0]['text']) == 2051
    assert compact['notices'][1]['text'] == 'short notice'

    model_list = handle_runtime_update(model_context, {'action': 'runtime_updates'}, jobs)
    assert model_list['jobs']['jobs'][0]['result']['prepared_pack_review']['review']['file_inventory_included'] is False
    assert 'files' not in model_list['jobs']['jobs'][0]['result']['prepared_pack_review']['review']['packs'][0]


def test_mediated_runtime_updates_compacts_oversized_check_results_to_avoid_413():
    from agent_rocko.runtime_update_service import handle_runtime_update

    big_check = {
        'job_id': 'runtime-update-big-check',
        'kind': 'check',
        'state': 'completed',
        'result': {'entries': [{'id': f'comp-{i}', 'detail': 'x' * 4000} for i in range(25)]},
    }

    class FakeJobs:
        inventory = SimpleNamespace(observe=lambda: {'entries': []})

        def cli_releases(self):
            return {}

        def list(self):
            return {'jobs': [big_check] + [{'job_id': f'job-{i}', 'kind': 'check', 'state': 'completed'} for i in range(15)]}

        def status(self, job_id):
            assert job_id == 'runtime-update-big-check'
            return big_check

    model_context = SimpleNamespace(
        principal=SimpleNamespace(principal_id='capsule/rocko'),
        mediated_tool_call=True,
        mediated_workload_id='chat-turn',
    )
    listed = handle_runtime_update(model_context, {'action': 'runtime_updates'}, FakeJobs())
    assert len(listed['jobs']['jobs']) == 5
    assert listed['jobs']['jobs_omitted'] == 11
    assert listed['jobs']['jobs'][0]['result']['omitted_for_size'] is True
    assert listed['jobs']['jobs'][0]['result']['status_request'] == {
        'action': 'runtime_update_status',
        'job_id': 'runtime-update-big-check',
    }
    single = handle_runtime_update(model_context, {'action': 'runtime_update_status', 'job_id': 'runtime-update-big-check'}, FakeJobs())
    assert len(single['result']['entries']) == 25


