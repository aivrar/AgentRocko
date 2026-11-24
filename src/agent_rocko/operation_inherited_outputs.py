"""Bounded previews of exact prior worker receipts used by a repair operation."""
import json

from .workflow_review_history import prior_output_reference, verify_prior_outputs


def inherited_output_previews(fabric, operation_id, snapshot, events, remaining_bytes):
    # The caller checks current read_content before this helper and again before
    # returning. Every source must have the exact same owner; no new authority.
    if not any(e.event_type == 'orchestrator.operation.plan_bound' for e in events):
        return {}
    plan, _ = fabric._operation_plan_from_events(operation_id, snapshot, events)
    context = plan.get('workflow_context') or {}
    prior = context.get('prior_outputs') or {}
    if not prior:
        return {}
    current = {spec['workload_id'] for spec in plan['workloads']}
    # Never resurrect an old output for a replaced, failed or pending assignment.
    inherited = sorted(set(prior) - current)
    if not inherited:
        return {}
    selected = {key: prior[key] for key in inherited[:8]}
    verify_prior_outputs(fabric, {'prior_outputs': selected}, snapshot.owner_capsule_id)
    pages, reads = {}, {}
    for key, receipt in selected.items():
        ref = prior_output_reference(key, receipt)
        source = ref['source_operation_id']
        reads[key] = {'source_operation_id': source, 'artifact_sha256': ref['artifact_sha256'],
            'capability_id': 'orchestrators.read', 'request': {
                'action': 'output', 'operation_id': source, 'workload_id': key, 'offset': 0,
            }}
        if remaining_bytes <= 0:
            continue
        # A byte of page text costs at least one encoded byte. The existing page
        # reader verifies the immutable artifact and keeps source identity intact.
        full = fabric._operation_output_page(source, key, selected, offset=0,
                                            limit=min(16000, remaining_bytes))
        low, high = 0, len(full['content'])
        best = None
        while low <= high:
            count = (low + high) // 2
            complete = full['complete'] and count == len(full['content'])
            page = {**full, 'content': full['content'][:count], 'complete': complete,
                'next_offset': None if complete else count,
                'next_read': None if complete else {'capability_id': 'orchestrators.read',
                    'request': {'action': 'output', 'operation_id': source,
                                'workload_id': key, 'offset': count, 'limit': 2000}}}
            size = len(json.dumps(page, ensure_ascii=False).encode('utf-8'))
            if size <= remaining_bytes:
                best, low = (page, size), count + 1
            else:
                high = count - 1
        # Completing a page removes continuation metadata, so evaluate that
        # non-monotonic endpoint separately from the partial-page binary search.
        size = len(json.dumps(full, ensure_ascii=False).encode('utf-8'))
        if size <= remaining_bytes:
            best = full, size
        if best is not None and best[0]['content']:
            pages[key], size = best
            remaining_bytes -= size
    return {'inherited_output_pages': pages, 'inherited_output_reads': reads,
            'inherited_output_pages_omitted': len(inherited) - len(pages),
            'inherited_output_reads_omitted': max(0, len(inherited) - len(reads))}
