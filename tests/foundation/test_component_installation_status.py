"""Lost install responses are reconciled against the original atomic journal."""
import hashlib

import pytest

from agent_rocko.component_application_services import build_component_application_service_bindings
from agent_rocko.component_transaction import ComponentPlanRejectedError, ComponentTransactionJournalStore
from .test_component_packs import _runtime
from .test_component_application_services import _context


def test_status_while_preparing_and_after_completion_has_no_effects(tmp_path, monkeypatch):
    manager, authority, _, _lock, _payload, _sbom = _runtime(tmp_path)
    review = manager.review(['cli.codex'], confirm_expensive=True)
    plan_digest = review['component_plan']['plan_digest']
    bindings = {item.capability_id: item for item in build_component_application_service_bindings(authority, pack_manager=manager)}
    read = bindings['components.read'].handler
    query = {'action': 'pack_installation_status', 'operation_id': 'lost-response', 'plan_digest': plan_digest}
    assert read(_context('components:read'), query)['phase'] == 'unknown'
    assert not (authority.state_root / 'components' / 'transactions').exists()
    driver = manager._drivers()['component:cli.codex']
    prepare = driver.prepare
    observations = []

    def during_prepare(receipt):
        observations.append(read(_context('components:read'), query))
        return prepare(receipt)

    monkeypatch.setattr(driver, 'prepare', during_prepare)
    monkeypatch.setattr(manager, '_drivers', lambda *, cancellation_requested=None: {'component:cli.codex': driver})
    installed = manager.install(review, accepted_license_sha256=review['required_license_acceptances'], confirmed=True, operation_id='lost-response')
    status = read(_context('components:read'), query)
    assert observations[0]['phase'] == 'preparing'
    assert status['phase'] == 'completed'
    assert status['transaction_id'] == installed['transaction_id']
    assert status['steps_completed'] == status['steps_total'] == 1
    assert set(status) == {'operation_id', 'plan_digest', 'phase', 'transaction_id', 'steps_completed', 'steps_total'}
    store = ComponentTransactionJournalStore(authority.state_root)
    path = store._path(status['transaction_id'])
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    # A new manager isn't needed: the projection always reads the durable record,
    # and returns no driver receipts, paths, artifacts or license authority.
    assert manager.installation_status('lost-response', plan_digest) == status
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    with pytest.raises(ComponentPlanRejectedError, match='identity differs'):
        manager.installation_status('lost-response', 'sha256:' + '0' * 64)
    for phase in ('recovery_required', 'rolling_back', 'rolled_back'):
        journal = store.load(status['transaction_id'])
        journal['phase'] = phase
        store.write(journal)
        assert manager.installation_status('lost-response', plan_digest)['phase'] == phase


@pytest.mark.parametrize(('operation', 'digest'), [('../escape', 'sha256:' + 'a' * 64), ('valid', 'bad'), ('x' * 129, 'sha256:' + 'a' * 64)])
def test_status_rejects_invalid_identity_without_creating_journal(tmp_path, operation, digest):
    manager, authority, *_ = _runtime(tmp_path)
    with pytest.raises(ComponentPlanRejectedError):
        manager.installation_status(operation, digest)
    assert not (authority.state_root / 'components' / 'transactions').exists()
