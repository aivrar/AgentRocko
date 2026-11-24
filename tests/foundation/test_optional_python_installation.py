from pathlib import Path
from types import SimpleNamespace
import hashlib

import pytest

from agent_rocko.job_document_store import DurableJobDocumentStore, JobDocumentConflict
from agent_rocko.native_component_usage import claim_native_runtime_use, release_native_runtime_use
from agent_rocko.optional_components import load_optional_component_catalog
from agent_rocko.optional_native_releases import OptionalNativeReleases
from agent_rocko.optional_pack_releases import ScopedPackReleaseFactory
from agent_rocko.optional_release_scopes import OptionalReleaseScopes
from agent_rocko.optional_python_installation import install_current_python, validate_current_python_result
from agent_rocko.python_release_preparation import python_source_identity
from agent_rocko.upstream_component_releases import _digest
from .test_isolated_python_runtime import runtime_fixture


def test_python_preparation_license_install_busy_activation_recovery_and_repair(tmp_path, monkeypatch):
    base, base_authority, lock, _ = runtime_fixture(tmp_path)
    source = {'schema_version': 1, 'component_id': 'inference.vllm', 'version': '0.28.0', 'revision': 'a' * 40,
        'channel': 'stable', 'upstream_ref': 'v0.28.0',
        'source_url': 'https://github.com/vllm-project/vllm/archive/' + 'a' * 40 + '.tar.gz',
        'checked_at_ns': 1, 'metadata_sha256': 'b' * 64}
    source['resolution_sha256'] = _digest(source)
    scopes = OptionalReleaseScopes(tmp_path / 'optional', tmp_path / 'native', catalog=load_optional_component_catalog(),
        pack_manager_factory=ScopedPackReleaseFactory(base))
    releases = OptionalNativeReleases(store=DurableJobDocumentStore(tmp_path / 'reviews.sqlite3'), scopes=scopes,
        resolver=SimpleNamespace(resolve=lambda *a, **k: source), architecture='x86_64')
    review = releases.review(owner_id='user', operation_id='source-review', component_id=source['component_id'])
    reference = review['review_reference']
    lock['ref'] = source['revision']
    payload = python_source_identity(review['preparation'])
    proof = tmp_path / 'source-proof.json'
    proof.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    lock['files'].append({**lock['files'][0], 'relative_path': 'preparation/source-release.json',
        'sha256': digest, 'size_bytes': len(payload)})
    scope = scopes.prepare(source, lock)
    scopes.retain_pack_artifacts(scope, dict(base.artifact_provider.paths) | {digest: proof})
    releases.retain_prepared(reference, scope, owner_id='user')
    monkeypatch.setattr('agent_rocko.optional_python_installation.current_python_services', lambda *a: (releases, 'x86_64'))
    manager = SimpleNamespace(log_root=tmp_path / 'logs')
    jobs = tmp_path / 'jobs'
    jobs.mkdir()
    before = base_authority.observe()
    request = {'component_id': source['component_id'], 'reviewed_bundle': releases.bundle(review),
        'operation_id': 'prepare-license', 'timeout_seconds': 60}
    def run(value):
        result = install_current_python(value, manager=manager, resource=None, parent_receipt=None, jobs_root=jobs)
        return validate_current_python_result(result, releases=releases,
            reviewed=releases.read(reference, owner_id='user'), reference=reference,
            operation_id=value['operation_id'], request=value)
    prepared = run(request)
    assert prepared['components'][0]['update_phase'] == 'review_required'
    assert prepared['installation_receipt'] is None
    assert scopes.authority(scope).observe()['components'] == {}
    prepared_review = prepared['prepared_pack_review']
    approved = dict(request, operation_id='install-exact', prepared_review_sha256=prepared_review['review_sha256'],
        accepted_license_sha256=prepared_review['review']['required_license_acceptances'])
    with pytest.raises(JobDocumentConflict):
        run(dict(approved, prepared_review_sha256='f' * 64))
    claim = {'claim_id': 'use-' + 'c' * 32, 'component_id': source['component_id'], 'install_root': str(scopes.root),
        'configuration_sha256': 'd' * 64, 'runtime_identity_sha256': 'e' * 64}
    claim_native_runtime_use(claim, lambda: claim['runtime_identity_sha256'])
    try:
        deferred = run(approved)
        assert deferred['components'][0]['update_phase'] == 'deferred'
        assert deferred['installation_receipt']['status'] == 'installed'
        assert scopes.selected(source['component_id']) is None
    finally:
        release_native_runtime_use(claim)
    activated = run(dict(request, operation_id='activate-prepared'))
    assert activated['selected_release']['activated']
    assert activated['installation_receipt'] is None
    assert activated['components'][0]['update_phase'] == 'updated'
    current = run(dict(request, operation_id='verify-current'))
    assert current['components'][0]['update_phase'] == 'current'
    _, directory = scopes.read(scope)
    (directory / 'runtime/components/inference.vllm/runtime/sample.py').write_bytes(b'tampered')
    repair = run(dict(request, operation_id='review-repair'))
    assert repair['components'][0]['update_phase'] == 'review_required'
    assert repair['prepared_pack_review']['review']['component_plan']['repair_components'] == [source['component_id']]
    assert base_authority.observe() == before
