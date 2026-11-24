"""Carry exact public receipts through a bounded, same-workflow repair chain."""
from .orchestration_workflow_plan import canonical_bytes, make_context
from .workflow_public_source_evidence import EVIDENCE_LIMIT, _canonical, _require


def _within_bound(result):
    """Source281: over the bound is a reportable limit, its sources counted across every round."""
    size = len(_canonical(result))
    if size > EVIDENCE_LIMIT:
        from .harness_reportable_errors import HarnessReportableError
        sources = len(result.get('sources', ())) + sum(len(item['evidence'].get('sources', ()))
                                                       for item in result.get('prior_evidence', ()))
        raise HarnessReportableError('public_evidence_rounds_over_bound', bytes=size, sources=sources,
                                     limit=EVIDENCE_LIMIT)


def _context(value):
    _require(isinstance(value, dict) and value.get('schema_version') in (9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20))
    rebuilt = make_context(value['workflow_id'], value['round_index'], value['original_workloads'],
        value['prior_outputs'], value['blocking_findings'], original_request=value.get('original_request'),
        inbox_input=value.get('inbox_input'), project_evidence=value.get('project_evidence'),
        context_version=value['schema_version'])
    _require(canonical_bytes(rebuilt) == canonical_bytes(value))
    return rebuilt


def _prepared_round(fabric, context, owner, snapshots):
    from .orchestration_workflow_journal import WorkflowJournal
    workflow_id = context['workflow_id']
    if workflow_id not in snapshots:
        journal = WorkflowJournal(fabric.event_store, fabric.artifact_store,
            session=fabric._operation_authority('workflow-controller').session, workflow_id=workflow_id)
        snapshots[workflow_id] = journal.snapshot()
    state = snapshots[workflow_id]
    _require(state is not None and state['config']['owner_capsule_id'] == owner)
    index = context['round_index']
    _require(index < len(state['rounds']))
    entry = state['rounds'][index]
    _require(canonical_bytes(entry['context']) == canonical_bytes(context))
    return entry


def _source_context(fabric, receipt, owner, snapshots):
    plan = fabric._operation_plan(receipt['operation_id'])
    _require(plan['owner_capsule_id'] == owner)
    context = plan.get('workflow_context')
    if isinstance(context, dict) and context.get('schema_version') in (9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20):
        entry = _prepared_round(fabric, _context(context), owner, snapshots)
        expected = dict(operation_id=entry['operation_id'], created_at_ns=entry['created_at_ns'],
                        workloads=entry['workloads'], workflow_context=entry['context'])
        _require(receipt['operation_id'] == entry['operation_id'] and all(
            key in plan and canonical_bytes(plan[key]) == canonical_bytes(value)
            for key, value in expected.items()))
    return context


def _same_task(left, right):
    return (isinstance(left, dict) and left.get('schema_version') in (9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20)
        and left.get('workflow_id') == right['workflow_id']
        and left.get('original_request') == right.get('original_request'))


def eligible_saved_repair(fabric, context, receipt, owner, evidence):
    """Only an actual earlier result of this task can waive a remaining-fetch check."""
    if (context.get('schema_version') not in (9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20) or context['round_index'] == 0
            or context.get('original_request') is None
            or context['prior_outputs'].get(receipt['workload_id']) != receipt):
        return False
    snapshots = {}
    _prepared_round(fabric, _context(context), owner, snapshots)
    source = _source_context(fabric, receipt, owner, snapshots)
    if not _same_task(source, context) or source['round_index'] >= context['round_index']:
        return False
    # The caller has just verified the full bundle. Never trust model text for this.
    bundles = [evidence] + [row['evidence'] for row in evidence.get('prior_evidence', [])
                            if row.get('provenance') != 'referenced_output']
    return any(row['status'] == 'succeeded' for bundle in bundles for row in bundle['sources'])


def worker_source_view(digest, evidence):
    """Exact distinct result bodies; navigation and redundant receipt envelopes omitted."""
    sources, seen, count = [], set(), 0
    bundles = [evidence] + [row['evidence'] for row in evidence.get('prior_evidence', [])]
    for bundle in bundles:
        for source in bundle['sources']:
            count += 1
            row = {key: source[key] for key in ('tool_id', 'tool_version', 'status', 'error_code', 'failure_detail')
                   if key in source}
            if 'result' in source:
                row['result'] = {key:value for key,value in source['result'].items() if key != 'section_index'}
            identity = _canonical(row)
            if identity not in seen:
                sources.append(row)
                seen.add(identity)
    return dict(schema_version=1, instruction_authority=False, source_bundle_sha256=digest,
                coverage='distinct_saved_result_bodies_without_navigation_index',
                source_receipt_count=count, sources=sources)


def repair_source_evidence(fabric, receipt, context, owner):
    from .workflow_public_source_evidence import public_source_evidence
    context = _context(context)
    snapshots = {}
    _prepared_round(fabric, context, owner, snapshots)
    source = _source_context(fabric, receipt, owner, snapshots)
    if not _same_task(source, context):
        # Existing explicitly reused outputs remain reviewable, but a separate
        # workflow does not import a repair lineage or acquire a new fetch grant.
        _require(context['prior_outputs'].get(receipt['workload_id']) == receipt)
        return public_source_evidence(fabric, receipt, include_failure_details=True)
    from .orchestration_workflow_journal import MAX_ROUND_INDEX  # Source305: rounds go up to the storage guard.
    current, expected, result, previous, ceiling = receipt, context, None, [], MAX_ROUND_INDEX + 1
    while current is not None:
        source = _source_context(fabric, current, owner, snapshots)
        if not _same_task(source, context):
            # A campaign can repair a frozen output. Keep that authorized direct
            # receipt as a labelled leaf, never traverse the foreign workflow.
            _require(context['schema_version'] in (10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20) and result is not None
                and expected['prior_outputs'].get(current['workload_id']) == current)
            digest, bundle = public_source_evidence(fabric, current, include_failure_details=True)
            previous.append(dict(provenance='referenced_output', evidence_sha256=digest, evidence=bundle))
            result.update(schema_version=4, prior_evidence=previous)
            _within_bound(result)
            break
        source = _context(source)
        _require(_same_task(source, context) and source['round_index'] < ceiling)
        if source['round_index'] == expected['round_index']:
            _require(canonical_bytes(source) == canonical_bytes(expected))
        else:
            _require(source['round_index'] < expected['round_index']
                and expected['prior_outputs'].get(current['workload_id']) == current)
        digest, bundle = public_source_evidence(fabric, current, include_failure_details=True)
        if result is None:
            result = bundle
        else:
            previous.append(dict(round_index=source['round_index'], context_sha256=source['plan_sha256'],
                                 evidence_sha256=digest, evidence=bundle))
            result.update(schema_version=3, prior_evidence=previous)
        _within_bound(result)
        expected, ceiling = source, source['round_index']
        current = source['prior_outputs'].get(current['workload_id'])
    artifact = fabric.artifact_store.put_bytes(_canonical(result), media_type='application/json')
    return artifact.sha256, result
