"""A tracked arrival during collection cannot grow the retry hint cache."""
import threading
from types import SimpleNamespace

import pytest

from agent_rocko.comfy_completion_delivery import ComfyCompletionDelivery
from agent_rocko.model_http_control import HTTPExecutionStopped


def delivery_with_rows(count):
    rows = {
        f'job-{index:03d}': SimpleNamespace(
            document_id=f'job-{index:03d}',
            document={'donor_provenance': {'chat_delivery_origin': {}}},
        )
        for index in range(count)
    }
    from agent_rocko.job_document_store import JobDocumentRowCheck

    def enumerate_current(*, after_document_id, document_schema, limit):
        return [rows[key] for key in sorted(rows)
                if after_document_id is None or key > after_document_id][:limit]

    def enumerate_current_checked(*, after_document_id=None, document_schema=None, limit=8):
        selected = enumerate_current(after_document_id=after_document_id,
                                     document_schema=document_schema, limit=limit)
        return tuple(
            JobDocumentRowCheck(document_id=row.document_id, snapshot=row, error=None, cursor=row.document_id)
            for row in selected
        )

    workflow = SimpleNamespace(
        controller=SimpleNamespace(fabric=None),
        delivery=SimpleNamespace(_stop=threading.Event(), wake=lambda: None),
    )
    comfy = SimpleNamespace(operation_store=SimpleNamespace(
        load=rows.__getitem__, enumerate_current=enumerate_current,
        enumerate_current_checked=enumerate_current_checked,
    ))
    delivery = ComfyCompletionDelivery(workflow, comfy)
    delivery._pending.update(dict.fromkeys(rows))
    return delivery, rows


@pytest.mark.parametrize('deadline', [False, True])
def test_inflight_retry_after_tracked_arrival_stays_capped_and_durable(deadline):
    delivery, rows = delivery_with_rows(128)
    for page in range(4):
        arrivals = []
        def collect(row, **kwargs):
            if not arrivals:
                identity = f'new-{page}'
                rows[identity] = SimpleNamespace(document_id=identity,
                    document={'donor_provenance': {'chat_delivery_origin': {}}})
                delivery.track(identity)
                arrivals.append(identity)
                assert row.document_id not in delivery._pending
                if deadline:
                    raise HTTPExecutionStopped('timeout')
            return False
        delivery._deliver = collect
        delivery.scan_page()
        assert len(delivery._pending) <= 128
        assert len(rows) == 129 + page
        assert arrivals[0] in delivery._pending
    # Evicting a hint never removes durable work; later bounded scans revisit it.
    visited = set()
    delivery._deliver = lambda row, **kwargs: visited.add(row.document_id) or True
    for _ in range(40):
        delivery.scan_page()
        assert len(delivery._pending) <= 128
    assert visited == set(rows)


@pytest.mark.parametrize('admission', ['track', 'discovery'])
def test_admission_repairs_a_previously_oversized_hint_cache(admission):
    delivery, rows = delivery_with_rows(132)
    if admission == 'track':
        delivery.track('job-131')
    else:
        delivery._deliver = lambda row, **kwargs: False
        delivery.scan_page()
    assert len(delivery._pending) <= 128
    assert len(rows) == 132
