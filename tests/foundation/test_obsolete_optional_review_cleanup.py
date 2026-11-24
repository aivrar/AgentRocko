"""A recipe update must not make terminal job history impossible to retire."""
from types import SimpleNamespace
import pytest
from agent_rocko import optional_native_build_tools
from agent_rocko.contract_spine.json_value import thaw_json_value
from agent_rocko.runtime_update_jobs import RuntimeUpdateJobs
from agent_rocko.native_component_usage import NativeComponentInUse
from .test_optional_native_releases import service
from .test_optional_release_scopes import install_scope
from .test_runtime_update_controls import finish


@pytest.mark.parametrize('state', ['unprepared', 'cached', 'installed', 'pending', 'selected-without-record'])
def test_terminal_cleanup_after_recipe_change_preserves_installed_scope(tmp_path, monkeypatch, state):
    releases, _, values = service(tmp_path)
    review = releases.review(owner_id='worker', operation_id='old-recipe', component_id=values[0]['component_id'])
    reference = review['review_reference']; bundle = releases.bundle(review)
    scope = None
    if state != 'unprepared':
        scope = releases.scopes.prepare(values[0], values[1])
        archive = tmp_path/'original.tar.gz'; archive.write_bytes(values[2])
        releases.scopes.retain_native_artifact(scope, archive)
        if state != 'selected-without-record':
            releases.retain_prepared(reference, scope, owner_id='worker')
    if state in {'installed', 'selected-without-record'}:
        assert install_scope(tmp_path/'installation', releases.scopes, *values) == scope
        releases.scopes.activate(scope, expected_revision=0)
    jobs = RuntimeUpdateJobs(tmp_path/'runtime-jobs', inventory=None, cli_updates=None,
        native_manager=SimpleNamespace(install_root=tmp_path/'base'),
        native_runner=lambda *args: {'components': [{'component_id': values[0]['component_id'], 'update_phase': 'failed'}]},
        latest_releases=releases)
    try:
        job = jobs.submit('native_install', owner_id='worker', operation_id='failed-install',
            component_id=values[0]['component_id'], reviewed_bundle=bundle, confirmed=True)
        terminal = finish(jobs, job['job_id']); assert terminal['state'] == 'failed'
        monkeypatch.setattr(optional_native_build_tools, 'identity', lambda: 'f'*64)
        for call in (lambda: releases.read(reference, owner_id='worker'),
                lambda: releases.prepared(reference, owner_id='worker'),
                lambda: releases.validate_bundle(bundle, values[0]['component_id'], owner_id='worker')):
            with pytest.raises(ValueError, match='source tools differ'): call()
        with pytest.raises(PermissionError):
            releases.prepared_for_cleanup(reference, owner_id='another-worker')
        assert releases.prepared_for_cleanup(reference, owner_id='worker') == (None if state == 'selected-without-record' else scope)
        staging=jobs.root/(job['job_id']+'.preparing'); staging.mkdir(); (staging/'partial').write_text('partial')
        if state == 'pending':
            pending=releases.scopes.read(scope)[1]/'runtime/.component-transactions/unfinished/components'/values[0]['component_id']
            pending.mkdir(parents=True)
            with pytest.raises(NativeComponentInUse,match='maintenance is incomplete'):
                jobs.remove(job['job_id'],owner_id='user',revision=terminal['revision'])
            assert staging.exists() and jobs.status(job['job_id'])['state']=='failed'
            assert releases.prepared_for_cleanup(reference,owner_id='worker')==scope
            return
        result=jobs.remove(job['job_id'], owner_id='user', revision=terminal['revision'])
        assert result['removed'] and result['installed_packages_preserved'] and not staging.exists()
        with pytest.raises(KeyError): releases.read(reference, owner_id='user')
        if state in {'installed', 'selected-without-record'}:
            assert releases.scopes.selected(values[0]['component_id'])['scope_id'] == scope
            assert releases.scopes.authority(scope).observe()['components'][values[0]['component_id']]['status'] == 'installed'
    finally:
        jobs.stop()


@pytest.mark.parametrize('changed', ['envelope', 'scope'])
def test_cleanup_still_refuses_changed_immutable_review_or_preparation(tmp_path, monkeypatch, changed):
    releases, _, values = service(tmp_path)
    review = releases.review(owner_id='worker', operation_id='old-recipe', component_id=values[0]['component_id'])
    reference = review['review_reference']; suffix=reference.rsplit('-',1)[1]
    scope=releases.scopes.prepare(values[0],values[1])
    archive=tmp_path/'original.tar.gz'; archive.write_bytes(values[2])
    releases.scopes.retain_native_artifact(scope,archive)
    releases.retain_prepared(reference,scope,owner_id='worker')
    if changed == 'envelope':
        key='optional-review-'+suffix
        row=releases.store.load(key)
        releases.store.save(key,thaw_json_value(row.document),expected_revision=row.revision,command_id='changed')
    else:
        (releases.scopes.read(scope)[1]/'prepared.json').write_text('{}')
    monkeypatch.setattr(optional_native_build_tools,'identity',lambda:'f'*64)
    with pytest.raises(ValueError): releases.prepared_for_cleanup(reference,owner_id='worker')
