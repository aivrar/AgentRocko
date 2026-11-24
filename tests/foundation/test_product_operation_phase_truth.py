"""Lifecycle evidence regressions using valid graph snapshots at the read boundary."""
from dataclasses import replace

import pytest

from agent_rocko.product_operation_contracts import (
    PRODUCT_OPERATION_SCHEMA_VERSION,
    project_durable_operation_graph,
)
from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor
from tests.foundation.test_product_operation_contracts import _authority
from tests.foundation.test_recursive_operation_supervisor import (
    _authority as _broker_authority,
    _clock,
    _passed,
    _work,
)


def _project(tmp_path, monkeypatch, parent, child_states, *, leased=False):
    authority = _authority(tmp_path)
    original_position = authority.snapshot_with_stream_position()
    base, cursor, retained = original_position
    source_bytes = base.to_json()
    template = base.graph.items[0]
    items = []
    workloads = []
    for index, state in enumerate(child_states, 1):
        workload_id = f'job-{index}'
        items.append(replace(template, request=replace(
            template.request,
            request_id=f'request-job-{index}',
            workload_id=workload_id,
        )))
        has_lease = leased or state in {
            'admitted', 'running', 'verifying', 'reviewing',
            'cancel_requested', 'completed',
        }
        workloads.append(replace(
            base.workloads[0], workload_id=workload_id, state=state,
            attempt=1 if has_lease else 0,
            lease_id=f'lease-{index}' if has_lease else None,
            fencing_token=index if has_lease else None,
            failure_reason='fixture_failure' if state == 'failed' else None,
        ))
    # The fixture declares no acceptance checks. Preserve matching IDs, owners,
    # operation identity and declared checks in every strict dataclass.
    snapshot = replace(
        base, status=parent,
        graph=replace(base.graph, items=tuple(items)),
        workloads=tuple(workloads),
    )
    with monkeypatch.context() as boundary:
        boundary.setattr(authority, 'snapshot_with_stream_position',
                        lambda: (snapshot, cursor, retained))
        first = project_durable_operation_graph(authority)
        second = project_durable_operation_graph(authority)
    assert first == second
    assert first.schema_version == PRODUCT_OPERATION_SCHEMA_VERSION
    assert first.source_authority == 'durable_operation_graph'
    assert first.source_revision == snapshot.revision
    assert first.event_cursor == cursor
    assert authority.snapshot_with_stream_position() == original_position
    assert authority.snapshot().to_json() == source_bytes
    for step in first.lifecycle:
        if step.state == 'unknown':
            assert step.observed_at_ns is None
            assert step.reason_code is not None
    return first, {step.phase: step for step in first.lifecycle}


@pytest.mark.parametrize('leased,admit', [(False, 'unknown'), (True, 'completed')])
def test_cancellation_before_and_after_admission(tmp_path, monkeypatch, leased, admit):
    product, steps = _project(tmp_path, monkeypatch, 'cancelled', ('cancelled',), leased=leased)
    assert steps['admit'].state == admit
    for phase in ('start', 'progress', 'verify', 'review'):
        assert steps[phase].state == 'unknown'
    assert steps['cancel'].state == 'completed'
    assert steps['complete'].state == 'not_applicable'
    assert steps['complete'].reason_code == 'operation_terminated'
    assert steps['complete'].observed_at_ns is None
    assert product.jobs[0].cleanup_truth == 'unknown'


def test_completed_cancelled_mixture_does_not_fabricate_review(tmp_path, monkeypatch):
    product, steps = _project(
        tmp_path, monkeypatch, 'cancelled', ('completed', 'cancelled'), leased=True,
    )
    assert steps['admit'].state == 'completed'
    assert steps['verify'].state == steps['review'].state == 'unknown'
    assert steps['complete'].state == 'not_applicable'
    assert steps['cancel'].state == 'completed'
    assert all(job.cleanup_truth == 'unknown' for job in product.jobs)


@pytest.mark.parametrize('leased', [False, True])
def test_failure_does_not_identify_an_earlier_failed_stage(tmp_path, monkeypatch, leased):
    _, steps = _project(tmp_path, monkeypatch, 'failed', ('failed',), leased=leased)
    assert steps['admit'].state == ('completed' if leased else 'unknown')
    for phase in ('start', 'progress', 'verify', 'review'):
        assert steps[phase].state == 'unknown'
    assert steps['fail'].state == 'completed'
    assert steps['complete'].state == 'not_applicable'


@pytest.mark.parametrize('child', ['pending', 'admitted', 'running', 'verifying', 'reviewing', 'cancel_requested'])
def test_cancelled_parent_does_not_prove_children_settled(tmp_path, monkeypatch, child):
    _, steps = _project(tmp_path, monkeypatch, 'cancelled', (child,))
    assert steps['cancel'].state == 'in_progress'
    assert steps['complete'].state == 'not_applicable'
    if child in {'verifying', 'reviewing'}:
        assert steps['verify' if child == 'verifying' else 'review'].state == 'in_progress'


@pytest.mark.parametrize('parent', ['active', 'failed', 'cancelled'])
@pytest.mark.parametrize('child', ['verifying', 'reviewing'])
def test_mandatory_progress_and_active_stages_remain_known(tmp_path, monkeypatch, parent, child):
    _, steps = _project(tmp_path, monkeypatch, parent, (child,))
    for phase in ('admit', 'start', 'progress'):
        assert steps[phase].state == 'completed'
    assert steps['verify'].state == ('in_progress' if child == 'verifying' else 'completed')
    if child == 'reviewing':
        assert steps['review'].state == 'in_progress'
    elif parent == 'active':
        assert steps['review'].state == 'pending'


@pytest.mark.parametrize('parent,child', [
    ('completed', 'completed'), ('failed', 'failed'), ('cancelled', 'cancelled'),
])
def test_terminal_job_and_final_receipt_cleanup_are_unknown(tmp_path, monkeypatch, parent, child):
    product, steps = _project(tmp_path, monkeypatch, parent, (child,), leased=True)
    assert product.jobs[0].cleanup_truth == 'unknown'
    assert product.final_receipt['cleanup_truth'] == 'unknown'
    assert steps['cleanup'].state == 'unknown'
    assert steps['cleanup'].reason_code == 'cleanup_receipt_unavailable'
    assert steps['cleanup'].observed_at_ns is None


def test_successful_completion_with_real_acceptance_preserves_read_position(tmp_path):
    authority, broker = _broker_authority(tmp_path, (_work('a'),))
    result = RecursiveOperationSupervisor(
        authority, broker, {'a': lambda context: _passed('a')}, clock_ns=_clock(),
    ).run(run_id='phase-truth-success')
    assert result.status == 'completed'
    assert result.snapshot.workloads[0].acceptance_results
    before = authority.snapshot_with_stream_position()
    product = project_durable_operation_graph(authority)
    assert project_durable_operation_graph(authority) == product
    assert authority.snapshot_with_stream_position() == before
    assert product.event_cursor == before[1]
    assert product.source_revision == before[0].revision
    assert product.schema_version == PRODUCT_OPERATION_SCHEMA_VERSION
    steps = {step.phase: step for step in product.lifecycle}
    for phase in ('validate', 'submit', 'admit', 'start', 'progress', 'verify', 'review', 'complete'):
        assert steps[phase].state == 'completed'
        assert steps[phase].reason_code is None
    assert product.jobs[0].cleanup_truth == 'unknown'
    assert product.final_receipt['cleanup_truth'] == 'unknown'
