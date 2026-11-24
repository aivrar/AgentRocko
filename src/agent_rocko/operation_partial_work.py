"""Bounded receipt summaries for an operation owner's unfinished workers.

Call only after checking read_content on the operation owner. This exposes
receipt metadata and selected host-produced build identities, never a worker's
raw tool arguments, result body, or unrelated private history.
"""
from __future__ import annotations

import json
import re

from .execution_archive_sources import (
    ExecutionArchiveBudgetExhausted, ExecutionArchiveIntegrityError,
    ExecutionSourceReader,
)
from .mediated_tool_contracts import MediatedToolInvocation

_BUILD_TOOLS = frozenset('application.self_build.' + action for action in (
    'propose', 'prepare', 'prepare_saved', 'qualify', 'review',
))


def _unapproved_tools(reader, operation, events, unfinished):
    """Report host-recorded permission waits without disclosing tool arguments."""
    resolved = {event.payload.get('invocation_sha256') for event in events
                if event.event_type in {'mediated_tool.approved', 'mediated_tool.succeeded',
                                        'mediated_tool.failed', 'mediated_tool.indeterminate'}}
    attempts = {row['workload_id']: row['attempt'] for row in operation['workloads']}
    names = []
    for event in reversed(events):
        if event.event_type != 'mediated_tool.approval_required' or event.payload.get('invocation_sha256') in resolved:
            continue
        try:
            invocation = MediatedToolInvocation.from_dict(event.payload['invocation'])
            if (invocation.operation_id != operation['operation_id']
                    or event.operation_id != operation['operation_id']
                    or invocation.workload_id not in unfinished
                    or invocation.workload_attempt != attempts[invocation.workload_id]
                    or invocation.invocation_sha256 != event.payload['invocation_sha256']):
                continue
            creation, graph = reader.operation_graph(event.stream_id)
            owners = {item.request.workload_id: item.request.owner_instance_id for item in graph.items}
            if (creation.payload['owner_capsule_id'] != operation['owner_capsule_id']
                    or creation.sequence >= event.sequence
                    or owners.get(invocation.workload_id) != unfinished[invocation.workload_id]):
                continue
            name = invocation.workload_id + ': ' + invocation.tool_id
            if name not in names:
                names.append(name)
            if len(names) == 8:
                break
        except ExecutionArchiveBudgetExhausted:
            break
        except (ExecutionArchiveIntegrityError, KeyError, TypeError, ValueError):
            continue
    return names


def _exhausted_task_allowances(operation, unapproved):
    """Match canonical failed state to already-verified current approval waits."""
    exhausted = [row['workload_id'] for row in operation['workloads']
        if row['state'] == 'failed'
        and row.get('failure_reason') == 'executor_error:WorkspaceTaskAttemptLimitReached'
        and any(name.startswith(row['workload_id'] + ': application.workspaces.')
                for name in unapproved)]
    return (' Workspace task attempt allowance exhausted for: ' + '; '.join(exhausted[:8])
        + '. New effects require a fresh explicit user grant.' if exhausted else '')


def partial_work_summary(event_store, artifact_store, operation, events, outputs):
    unfinished = {row['workload_id']: row['owner_capsule_id']
                  for row in operation['workloads']
                  if row['state'] in {'running', 'failed', 'cancelled'} and row['workload_id'] not in outputs}
    if not unfinished:
        return None
    candidates = [event for event in reversed(events)
                  if event.event_type in {'mediated_tool.succeeded', 'mediated_tool.failed', 'mediated_tool.indeterminate'}
                  and event.payload.get('workload_id') in unfinished]
    reader = ExecutionSourceReader(event_store, artifact_store)
    unapproved = _unapproved_tools(reader, operation, events, unfinished)
    exhausted = _exhausted_task_allowances(operation, unapproved)
    records, unavailable = [], 0
    for event in candidates[:8]:
        try:
            record = reader.resolve(event.stream_id, event.sequence)
            metadata = record.metadata
            creation, _ = reader.operation_graph(event.stream_id)
            if (metadata['operation_id'] != operation['operation_id']
                    or creation.payload['owner_capsule_id'] != operation['owner_capsule_id']
                    or metadata['capsule_id'] != unfinished.get(metadata['workload_id'])):
                raise ExecutionArchiveIntegrityError('Partial work ownership differs from the operation')
            row = {key: metadata[key] for key in (
                'workload_id', 'attempt', 'tool_id', 'status', 'event_hash',
                'receipt_sha256', 'content_sha256',
            )}
            # Host-produced identities help a coordinator locate an already
            # prepared candidate. Arbitrary worker/tool text is not published.
            if metadata['tool_id'] in _BUILD_TOOLS and metadata['status'] == 'succeeded':
                value = json.loads(reader.artifact_bytes(record.artifact))
                if (isinstance(value, dict) and value.get('capability_id') == 'self_build.manage'
                        and value.get('ok') is True and isinstance(value.get('result'), dict)):
                    result, summary = value['result'], {}
                    for key in ('candidate_id', 'proposal_ref'):
                        item = result.get(key)
                        if isinstance(item, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}', item):
                            summary[key] = item
                    for key in ('qualification_execution_performed', 'review_performed', 'promotion_performed'):
                        if type(result.get(key)) is bool:
                            summary[key] = result[key]
                    if summary:
                        row['observed_build_result'] = summary
            records.append(row)
        except ExecutionArchiveBudgetExhausted:
            break
        except (ExecutionArchiveIntegrityError, ValueError):
            unavailable += 1
    running = any(row['state'] == 'running' and row['workload_id'] in unfinished
                  for row in operation['workloads'])
    return dict(
        notice=('Recent completed tool calls from unfinished tasks. This is a saved observation; work may still be running.'
                if running else
                'A worker stopped without final output. Saved actions may already have produced work. Inspect these receipts before starting replacement work.')
               + (' No exact approval was recorded for these tool requests: ' + '; '.join(unapproved)
                  + '. Check the task permissions before starting replacement work.' if unapproved else '') + exhausted,
        tool_receipts=records, omitted_receipts=len(candidates)-len(records),
        unverifiable_receipts=unavailable, raw_worker_content_included=False,
    )
