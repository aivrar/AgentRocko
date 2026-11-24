"""Provider recovery over immutable workflow rounds and existing owners: on unless the plan turns it off.

Only model work with positive terminal evidence and no tool effect outside the task's
own copy may be repeated. Completed workloads are retained; no capsule or route is edited.
"""
import re
from dataclasses import replace

from .harness_event_store import operation_stream_id
from .model_failure_steps import FREE_POLICIES, RETRY as _RETRY, STOP as _STOP, next_step, try_next_route_first
from .model_route_cooling import ceiling as route_ceiling, left as cooling_left, only_unreliable
from .model_route_selection import BACKUP_MINIMUM_CONTEXT_TOKENS, require_agent_tool_support, select_model_route
from .provider_failure_receipts import PROVIDER_FAILURE_CODES, restore_provider_failure, RECOVERABLE_ROUTE_CODES
PICTURE_ROUTE_CODE = 'route_cannot_make_pictures'  # markfix1: cli_job_fabric.PICTURE_ROUTE_CODE (a test pins both).
from .model_provider import ModelRoute, review_identities_conflict
from .recorded_model_identity import recorded_output_route
from .log_failure_note import note_failure

# A user switch, on by default (the user, 2026-11-02): the saved harness setting `paid_reviewer_backups`; only an
# explicit off is exported at start, as "0" (Sources 126 and 127).
PAID_REVIEWER_ENV = 'AR_HARNESS_PAID_REVIEWER_BACKUPS'

_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z')
_ROUTE_REF = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z')
# What an omitted failure_recovery means. "route" keeps each failed workload's own route privacy.
DEFAULT_RECOVERY = {'retry_once': True, 'fallback_capsules': {}, 'minimum_context_tokens': BACKUP_MINIMUM_CONTEXT_TOKENS,
                    'privacy': 'route'}


def normalize_recovery(value):
    fields = {'retry_once', 'fallback_capsules', 'minimum_context_tokens', 'privacy'}
    if type(value) is not dict or set(value) != fields or type(value['retry_once']) is not bool:
        raise ValueError('failure_recovery requires retry_once, fallback_capsules, context and privacy')
    tokens = value['minimum_context_tokens']
    if type(tokens) is not int or not 512 <= tokens <= 2_097_152:
        raise ValueError('Recovery context must be 512..2097152 tokens')
    if value['privacy'] not in ('local_only', 'remote_allowed', 'route'):
        raise ValueError('Recovery privacy must be local_only, remote_allowed or route')
    mapping = value['fallback_capsules']
    if type(mapping) is not dict or len(mapping) > 64:
        raise ValueError('Recovery permits at most 64 workload mappings')
    result = {}
    for wid, candidates in mapping.items():
        if (type(wid) is not str or not _ID.fullmatch(wid) or type(candidates) is not list
                or not 1 <= len(candidates) <= 4
                or any(type(ref) is not str or not _ID.fullmatch(ref) for ref in candidates)
                or len(set(candidates)) != len(candidates)):
            raise ValueError('Recovery needs workload IDs and 1..4 unique ordered backup agent IDs')
        result[wid] = list(candidates)
    return {**value, 'fallback_capsules': result}


def backup_differences(target, source, same_workspace):
    """Say which rule a backup breaks, so the agent choosing it can correct it."""
    return [text for broken, text in (
        (not set(target.capability_ids) <= set(source.capability_ids), 'its capabilities are wider'),
        (not set(target.project_ids) <= set(source.project_ids), 'its projects are wider'),
        (target.capsule_kind != source.capsule_kind, f'its kind is {target.capsule_kind}, not {source.capsule_kind}'),
        (target.isolation_level != source.isolation_level,
         f'its isolation is {target.isolation_level}, not {source.isolation_level}'),
        (target.max_descendant_depth > source.max_descendant_depth, 'its child depth is greater'),
        (target.can_create_children and not source.can_create_children, 'it can create children'),
        (not same_workspace, 'it is bound to a different project copy'),
    ) if broken]


def reviewed_authors(depends_on, by_id):
    """The model work a review covers. A host test stage runs no model, so look through it to what it tests."""
    found, seen, pending = [], set(), list(depends_on)
    while pending:
        wid = pending.pop(0)
        if wid in seen or wid not in by_id:
            continue
        seen.add(wid)
        if 'test_command' in by_id[wid]:
            pending.extend(by_id[wid]['depends_on'])
        else:
            found.append(wid)
    return found


def require_independent_reviews(effective, identity_of):
    """Distinct labels or agents must not disguise the same worker or reviewer model. A host test stage runs no
    model; a reviewer behind one is compared with the model work the stage tests."""
    identities = {spec['workload_id']: identity_of(spec) for spec in effective if 'test_command' not in spec}
    by_id = {spec['workload_id']: spec for spec in effective}
    for spec in effective:
        if spec['role'] == 'reviewer' and spec['workload_id'] in identities and any(
                review_identities_conflict(identities[spec['workload_id']], identities[wid])
                for wid in reviewed_authors(spec['depends_on'], by_id)):
            raise ValueError('recovery_reviewer_not_independent')


def retried_on(prior, spent, own_route):
    """Source326a: the (agent, route) pairs on which a step's ordinary retries were made. `prior` is the step's
    saved recovery rows in order, `spent` those of them that count as ordinary (a free rerun after a restart does
    not), `own_route(agent)` an agent's own route. The rows say where each retry was made: the step starts on its
    first agent's own route, a row with to_route_ref moved the same agent to that route, a fallback to another agent
    put the step on that agent's own route, and a retry stayed where the step was. Rows saved before this build
    hold the same facts, so they read the same way."""
    found, at = [], None
    for row in prior:
        if at is None:
            at = (row['from_capsule_id'], own_route(row['from_capsule_id']))
        if 'to_route_ref' in row:
            at = (row['to_capsule_id'], row['to_route_ref'])
        elif row['action'] == 'fallback':
            at = (row['to_capsule_id'], own_route(row['to_capsule_id']))
        elif any(row is one for one in spent):
            found.append(at)
    return found


def failure_action(facts):
    error = restore_provider_failure(facts)
    if error is not None and facts['category'] == 'route':
        return 'retry' if error.code == 'capacity_exhausted' else 'fallback'
    if error is None or facts['category'] != 'provider':
        return None
    return next_step(error.code, error.status_code)


def validate_receipt(value):
    if (type(value) is not dict or set(value) != {'source_operation_id', 'decisions'}
            or type(value['source_operation_id']) is not str or not _ID.fullmatch(value['source_operation_id'])
            or type(value['decisions']) is not list or not 1 <= len(value['decisions']) <= 64):
        raise ValueError('Invalid workflow recovery receipt')
    seen = set()
    fields = {'workload_id', 'from_capsule_id', 'to_capsule_id', 'code', 'action'}
    for row in value['decisions']:
        # to_route_ref: the same agent moved to another route. Only the host's recovery planner writes it.
        moved = type(row) is dict and 'to_route_ref' in row
        if (type(row) is not dict or set(row) != fields | ({'to_route_ref'} if moved else set())
                or any(type(row[key]) is not str or not _ID.fullmatch(row[key])
                       for key in ('workload_id', 'from_capsule_id', 'to_capsule_id', 'code'))
                or row['action'] not in ('retry', 'fallback') or row['workload_id'] in seen
                or (moved and (type(row['to_route_ref']) is not str or not _ROUTE_REF.fullmatch(row['to_route_ref'])
                               or row['from_capsule_id'] != row['to_capsule_id']))
                or (row['action'] == 'retry') != (row['from_capsule_id'] == row['to_capsule_id'] and not moved)):
            raise ValueError('Invalid workflow recovery decision')
        seen.add(row['workload_id'])
    return value


def _read_only_tool(registry, invocation):
    """Source297: the catalog's own definition says this tool only reads (an unknown tool is not read-only)."""
    from .mediated_tool_contracts import MediatedToolError
    try:
        definition = registry.resolve(invocation.get('tool_id'), invocation.get('tool_version')).definition
    except (MediatedToolError, KeyError, TypeError) as noted:
        note_failure('workflow_recovery.tool_lookup_failed',
                     'A prior tool call could not be looked up in the tool catalog; it was read as not read-only.',
                     component='workflow_failure_recovery', error=noted, code='tool_catalog_lookup_failed',
                     correlation={'operation_id': invocation.get('operation_id'),
                                  'workload_id': invocation.get('workload_id')})
        return False
    return getattr(definition, 'effect', None) == 'read_only'


# Source330a (decision 1): each step's route as a new workflow's fingerprint was made with it, saved in its config
# under this key, one row per agent and role. A workflow made before Source330a has no such record.
SAVED_ROUTES_KEY = 'fingerprint_routes'
_SAVED_ROUTE_FIELDS = frozenset({'capsule_id', 'role', 'model_route_ref', 'provider_id', 'endpoint', 'model',
                                 'privacy', 'model_key', 'context_tokens'})


def saved_route_row(capsule, role, executor):
    """Source330a (decision 1): the row saved for one agent and role, from the executor its fingerprint used."""
    from .model_context_budget import context_limit
    route = executor.route
    return {'capsule_id': capsule.capsule_id, 'role': role, 'model_route_ref': capsule.model_route_ref,
            'provider_id': route.provider_id, 'endpoint': route.endpoint, 'model': route.model,
            'privacy': route.privacy, 'model_key': route.model_key, 'context_tokens': context_limit(executor)}


def saved_route(config, capsule, role):
    """Source330a (decision 2): the route this agent and role were fingerprinted with when the workflow was made,
    with its context size; None for a workflow made before the record existed, or when the agent's route ref is no
    longer the one saved (then it is another route, not the saved one gone). A row that is not in the saved shape
    refuses (never guessed)."""
    rows = config.get(SAVED_ROUTES_KEY)
    if rows is None:
        return None
    if type(rows) is not list:
        raise ValueError('fingerprint_routes_invalid')
    for row in rows:
        if (type(row) is not dict or set(row) != _SAVED_ROUTE_FIELDS
                or any(type(row[key]) is not str for key in ('capsule_id', 'role', 'provider_id', 'endpoint',
                                                              'model', 'privacy'))
                or any(row[key] is not None and type(row[key]) is not str for key in ('model_route_ref', 'model_key'))
                or (row['context_tokens'] is not None and type(row['context_tokens']) is not int)):
            raise ValueError('fingerprint_routes_invalid')
        if (row['capsule_id'], row['role']) != (capsule.capsule_id, role):
            continue
        if row['model_route_ref'] != capsule.model_route_ref:
            return None
        try:
            route = ModelRoute(row['provider_id'], row['endpoint'], row['model'], row['privacy'],
                               model_key=row['model_key'])
        except (TypeError, ValueError) as exc:
            raise ValueError('fingerprint_routes_invalid') from exc
        return route, row['context_tokens']
    return None



def _round_rows(config, entry, moved, order_facts, weighed):
    """Source337a R6 and Source338a (B8): one row for each thinking-off move, then one for the round's decisions, once
    its last check has passed. Typed fields only. Rows only (L2): nothing here can fail the plan."""
    try:
        from .model_call_watch import record_step
        ids = {key: value for key, value in (('workflow_id', config.get('workflow_id')),
                                             ('operation_id', entry.get('operation_id'))) if isinstance(value, str)}
        for row in moved:
            record_step('workflow.recovery.thinking_off', 'A step whose reply ran out of room moved to the same '
                        'model with thinking off', None, row, 'moved', correlation=ids,
                        component='harness.workflow-recovery')
        index = entry.get('round_index')
        record_step('workflow.recovery.round', 'A recovery round was planned', None,
                    {**({'failed_round_index': index, 'next_round_index': index + 1} if type(index) is int else {}),
                     **order_facts, 'steps': weighed}, 'planned', correlation=ids,
                    component='harness.workflow-recovery')
    except Exception:
        pass


def _lookup_failed(what, exc, workload_id):
    """Source338a (B3): a lookup whose failure recovery reads as "not known" leaves one row naming it. Rows only: the
    caller's answer is the same. The error's type and code, never its text. It can't fail a recovery."""
    try:
        from .model_call_watch import record_step
        record_step('workflow.recovery.lookup_failed', 'A recovery lookup failed and was read as not known', None,
                    {'lookup': what, 'error_type': type(exc).__name__,
                     **({'error_code': str(exc.code)[:64]} if isinstance(getattr(exc, 'code', None), str) else {})},
                    'not_known', component='harness.workflow-recovery',
                    correlation={'workload_id': workload_id} if isinstance(workload_id, str) else None)
    except Exception:
        pass

class GoneRouteStandIn:
    """Source330a (decision 3): carries a step whose route went away before the step's first call, built from the
    route saved when its workflow was made. It holds no client, no endpoint connection and no process, and has no way
    to reach a provider or start one: its only end is the refusal below, which the step's recorded call writes in the
    same one append as a reviewer refused at its start (Source329a, fix 1), with the route's own code and not_sent.
    Recovery then moves the step by its usual rules; the gone route is not retried, since its live lookup fails.
    R1 (auditor review): `gone` False is a step admitted for a stand-in whose route is back at its start (see
    admitted_as_gone). It is refused the same way, with generation_changed, but its record does not say the route is
    gone (it is connected now), so no "route is gone" line is written for it."""

    def __init__(self, route, context_tokens, code, *, gone=True):
        if not isinstance(route, ModelRoute) or code not in RECOVERABLE_ROUTE_CODES or type(gone) is not bool:
            raise ValueError('A gone-route stand-in needs the saved route and a recoverable route code')
        self.route = route
        self.context_tokens = context_tokens
        self.code = code
        self.gone = gone

    def refusal(self):
        from .orchestrator_fabric import ModelRouteExecutionUnavailable
        error = ModelRouteExecutionUnavailable(self.code, (
            "This step's route is gone (not connected now), so the step was not sent; it moves to another "
            "connected route." if self.gone else
            "This step's route changed between the round's admission and the step's start, so the step was not "
            "sent."))
        error.not_sent = True
        if self.gone:
            error.route_gone = True
        return error

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        raise self.refusal()


def admitted_as_gone(governor, executor, request, phase):
    """R1 (auditor review): one decision per round. A step admitted for a stand-in (the round's graph found its route
    gone) holds no provider permit and no provider budget (orchestrator_fabric._project_operation_graph). `request` is
    the step's own admitted request (its receipt's). When it holds none while the governor's own rule charges the
    live route one, the admission was not made for that route: the step starts as gone, and no call or job runs under
    it. A route the governor charges nothing gets the same admission either way: it is exactly that route's own."""
    return (not request.requested.provider_slots_by_provider and not request.provider_token_budget_by_provider
            and not request.provider_cost_microunits_budget_by_provider
            and governor.charges_provider(executor, phase=phase))


class NotAModelFailure(ValueError):
    """The failed workload made no failed model call, so recovery does not apply and its own failure stands."""


class NotRecoverable(NotAModelFailure):
    """Source167: a model call failed, but it can't be retried safely; the workload's own failure stands."""


class WorkflowFailureRecovery:
    def __init__(self, controller):
        self.controller = controller
        self.fabric = controller.fabric

    def inspection_route(self, workflow_id, capsule, role, *, dispatch_id, seen=None):
        """Route metadata for historical verification only; never an executor.
        Source330a: `seen`, a dict that gets each live route's saved row (decision 1). A route gone now with a
        recoverable code, for an agent and role with no call ever accepted in this workflow, is the route saved
        when the workflow was made (decision 2); a live route is always the live one, so a changed route still
        changes the fingerprint (authority_changed)."""
        from .orchestrator_fabric import ModelRouteExecutionUnavailable
        try:
            executor = self.fabric._capsule_model_executor(capsule, role=role, dispatch_id=dispatch_id)
        except ModelRouteExecutionUnavailable as exc:
            if workflow_id is None or exc.code not in RECOVERABLE_ROUTE_CODES:
                raise
        else:
            if seen is not None:
                seen[(capsule.capsule_id, role)] = saved_route_row(capsule, role, executor)
            return executor.route
        saved = self.controller._journal(workflow_id).snapshot()
        if saved['config']['policy'].get('failure_recovery') is None:
            raise ValueError('historical_route_requires_explicit_recovery')
        routes = self._accepted_routes(saved, capsule, role)
        if not routes:
            made = saved_route(saved['config'], capsule, role)
            if made is not None:
                return made[0]
        if len(routes) != 1:
            raise ValueError('historical_route_missing_or_ambiguous')
        # The unchanged fingerprint must still match capsule authority, current
        # routing policy and tool manifests. This origin cannot execute a call.
        return ModelRoute(*next(iter(routes)))

    def gone_route(self, workflow_id, capsule, role, error):
        """Source330a (decision 3): the stand-in for a step whose live route lookup failed with `error`, or None,
        which keeps today's path. Only for a route gone with a recoverable route code, in a workflow with recovery on
        that saved this agent and role's route under the agent's current route ref. R2 (auditor review): calls already
        accepted for the agent and role do not turn it off (the stand-in's own refusal is one), so a second step of
        the same agent and role, and an agent that ran before, are refused inside their records too."""
        if workflow_id is None or getattr(error, 'code', None) not in RECOVERABLE_ROUTE_CODES:
            return None
        return self._stand_in(workflow_id, capsule, role, error.code, gone=True)

    def changed_route(self, workflow_id, capsule, role):
        """R1 (auditor review): the stand-in for a step admitted for a stand-in whose route resolves again at its
        start (admitted_as_gone), or None, which keeps today's path. Refused with generation_changed: the route's
        state changed between the step's admission and its start."""
        return self._stand_in(workflow_id, capsule, role, 'generation_changed', gone=False)

    def _stand_in(self, workflow_id, capsule, role, code, *, gone):
        saved = self.controller._journal(workflow_id).snapshot()
        if saved['config']['policy'].get('failure_recovery') is None:
            return None
        made = saved_route(saved['config'], capsule, role)
        return None if made is None else GoneRouteStandIn(made[0], made[1], code, gone=gone)

    def _accepted_routes(self, saved, capsule, role):
        """The routes of every call accepted for this agent and role in this workflow, from their receipts."""
        routes = set()
        for entry in saved['rounds']:
            specs = {spec['workload_id']: spec for spec in entry['workloads']
                     if spec['capsule_id'] == capsule.capsule_id and spec['role'] == role}
            if not specs:
                continue
            stream = operation_stream_id(capsule.session, entry['operation_id'])
            for event in self.fabric.event_store.read_stream(stream):
                if event.event_type != 'recursive.model.accepted':
                    continue
                spec = specs.get(event.payload.get('workload_id'))
                if spec is None:
                    continue
                if event.payload.get('role') != role or event.payload.get('routing_phase') != spec['routing_phase']:
                    raise ValueError('historical_route_scope_differs')
                binding = event.payload.get('routing_receipt')
                receipt = binding.get('route') if isinstance(binding, dict) else None
                if (not isinstance(receipt, dict)
                        or set(receipt) != {'provider_id','endpoint_origin','requested_model','privacy'}
                        or any(type(value) is not str for value in receipt.values())):
                    raise ValueError('historical_route_receipt_invalid')
                restored = ModelRoute(receipt['provider_id'], receipt['endpoint_origin'],
                    receipt['requested_model'], receipt['privacy'], model_key=event.payload.get('model_key'))
                routes.add((restored.provider_id, restored.endpoint, restored.model,
                            restored.privacy, restored.model_key))
        return routes

    def recorded_output_route(self, receipt):
        return recorded_output_route(self.fabric, receipt)

    def authority(self, owner, original, policy):
        """Bind approved backup identities/permissions without resolving models."""
        from .workspace_session_bindings import capsule_workspace_reference
        recovery = policy.get('failure_recovery')
        if recovery is None:
            return []
        capsules = self.fabric._validated_operation_capsules(owner, original)
        specs = {spec['workload_id']: spec for spec in original}
        bindings = []
        # Journals canonicalize object keys. Mapping order is not authority;
        # candidate order within each workload remains meaningful and unchanged.
        for wid, ids in sorted(recovery['fallback_capsules'].items()):
            if wid not in specs:
                raise ValueError('Recovery workload is absent from the plan')
            if 'test_command' in specs[wid]:
                raise ValueError('Host test stages cannot select backup models')
            source = capsules[specs[wid]['capsule_id']]
            if source.capsule_id in ids:
                raise ValueError('Backup agents must differ from the primary; use retry_once for a retry')
            for cid in ids:
                changed = [{**item, 'capsule_id': cid} if item['workload_id'] == wid else item for item in original]
                target = self.fabric._validated_operation_capsules(owner, changed)[cid]
                # Separate private scratch roots are normal. A bound
                # project must retain its exact immutable copy identity.
                broken = backup_differences(target, source, capsule_workspace_reference(self.fabric, cid)
                                            == capsule_workspace_reference(self.fabric, source.capsule_id))
                if broken:
                    raise ValueError('Backup agent must preserve the workspace and not widen task permissions: '
                                     f'{cid}: ' + '; '.join(broken))
                bindings.append({'workload_id': wid, 'capsule': target.as_dict()})
        return bindings

    def _review_identity(self, route):
        return route.review_identity

    def _reviews_with_own_tools(self, capsule, spec, by_id):
        """Source324a: whether this reviewer's step would run with its CLI's own tools on that agent's route, asked
        as the run asks it (own_tools_step with the run's reviews_edit; step_allowances asks the same way). A route
        that can't be read now is not known to: the reviewer then fails and is recovered by itself."""
        from .cli_job_fabric import EDIT_PHASE, own_tools_step
        from .orchestrator_fabric import ModelRouteExecutionUnavailable
        edits = [wid for wid in spec['depends_on'] if wid in by_id
                 and by_id[wid].get('routing_phase') == EDIT_PHASE and 'test_command' not in by_id[wid]]
        try:
            executor = self.fabric._capsule_model_executor(capsule, role='reviewer', dispatch_id='recovery-identity')
            return own_tools_step(
                self.fabric, executor, capsule_id=capsule.capsule_id, role='reviewer', spec=spec,
                reviews_edit=len(edits) == 1
                and getattr(self.fabric, 'task_workspace_authority', None) is not None)[0] == 'own'
        except (ModelRouteExecutionUnavailable, ValueError, LookupError, OSError) as noted:
            if not (isinstance(noted, ModelRouteExecutionUnavailable)
                    and getattr(noted, 'code', None) in ('capacity_exhausted', 'generation_changed')):
                note_failure('workflow_recovery.own_tools_lookup_failed',
                             "The own-tools check for a backup reviewer's route could not be made; the reviewer was treated as not own tools.",
                             component='workflow_failure_recovery', error=noted, code='own_tools_check_failed',
                             correlation={'capsule_id': getattr(capsule, 'capsule_id', None),
                                          'workload_id': spec.get('workload_id')})
            return False

    def _own_tools_pair_refused(self, reviewer_capsule, reviewer_spec, reviewer_identity, author_identity, by_id):
        """Source324a: the run refuses an own-tools reviewer on the provider of work it reviews (Decision 4:
        cli_job_fabric.same_provider, asked where the reviewer's step starts). Recovery and its preview ask the same
        rule, so neither hands out a pairing the run will refuse."""
        from .cli_job_fabric import same_provider
        return (same_provider(reviewer_identity, author_identity)
                and self._reviews_with_own_tools(reviewer_capsule, reviewer_spec, by_id))

    @staticmethod
    def _same_review_identity(left, right):
        return left[0] == right[0] or left[1] == right[1]

    def _preview_backup_independence(self, specs, backups):
        """Compare primary and fallback review pairings, without inference.

        Route availability remains separate. Bound detail size even when a
        many-worker plan shares reviewers; counts still cover every conflict.
        """
        from .orchestrator_fabric import ModelRouteExecutionUnavailable
        capsules = {c.capsule_id: c for c in self.fabric.agent_graph.snapshot().capsules}
        identities, conflicts, unavailable = {}, [], []
        conflict_count = unavailable_count = checked = 0
        def identity(cid, role):
            key = (cid, role)
            if key not in identities:
                try:
                    route = self.inspection_route(None, capsules[cid], role, dispatch_id='recovery-preview')
                    identities[key] = self._review_identity(route)
                except (ModelRouteExecutionUnavailable, ValueError):
                    identities[key] = None
            return identities[key]
        by_spec = {item['workload_id']: item for item in specs}
        def own_tools_refused(spec, cid, candidate, peer, other):
            """Source324a: the run's own-tools rule for backup `cid` of `spec` beside a direct review peer."""
            if spec['role'] == 'reviewer':
                return (peer['workload_id'] in spec['depends_on']
                        and self._own_tools_pair_refused(capsules[cid], spec, candidate, other, by_spec))
            return (spec['workload_id'] in peer['depends_on']
                    and self._own_tools_pair_refused(capsules[peer['capsule_id']], peer, other, candidate, by_spec))
        for spec in specs:
            wid = spec['workload_id']
            peers = ([by_spec[author] for author in reviewed_authors(spec['depends_on'], by_spec)]
                     if spec['role'] == 'reviewer' else
                     [item for item in specs if item['role'] == 'reviewer'
                      and wid in reviewed_authors(item['depends_on'], by_spec)])
            for cid in backups.get(wid, []):
                checked += 1
                candidate = identity(cid, spec['role'])
                for peer in [spec, *peers]:
                    if 'test_command' in peer:
                        continue
                    other = identity(peer['capsule_id'], peer['role'])
                    row = {'workload_id': wid, 'fallback_capsule_id': cid,
                           'other_workload_id': peer['workload_id']}
                    if candidate is None or other is None:
                        unavailable_count += 1
                        if len(unavailable) < 16:
                            unavailable.append(row)
                    elif (review_identities_conflict(candidate, other)
                          or (peer is not spec and own_tools_refused(spec, cid, candidate, peer, other))):
                        conflict_count += 1
                        if len(conflicts) < 16:
                            reason = ('same_model_as_primary' if self._same_review_identity(candidate, other)
                                      else 'model_identity_unresolved') if peer is spec else 'reviewer_not_independent'
                            conflicts.append({**row, 'reason': reason})
        pair_conflicts, pair_unavailable = [], []
        pair_conflict_count = pair_unavailable_count = checked_pairs = 0
        by_id = {spec['workload_id']: spec for spec in specs}
        # A backup can differ from both primaries but still duplicate the other
        # role's backup. Check each dependency pair once, reusing route metadata.
        for reviewer in specs:
            if reviewer['role'] != 'reviewer':
                continue
            for wid in reviewer['depends_on']:
                peer = by_id[wid]
                for cid in backups.get(wid, []):
                    candidate = identity(cid, peer['role'])
                    for reviewer_cid in backups.get(reviewer['workload_id'], []):
                        checked_pairs += 1
                        other = identity(reviewer_cid, reviewer['role'])
                        row = {'workload_id': wid, 'fallback_capsule_id': cid,
                               'reviewer_workload_id': reviewer['workload_id'],
                               'reviewer_fallback_capsule_id': reviewer_cid}
                        if candidate is None or other is None:
                            pair_unavailable_count += 1
                            if len(pair_unavailable) < 16:
                                pair_unavailable.append(row)
                        elif (review_identities_conflict(candidate, other) or self._own_tools_pair_refused(
                                capsules[reviewer_cid], reviewer, other, candidate, by_id)):
                            pair_conflict_count += 1
                            if len(pair_conflicts) < 16:
                                pair_conflicts.append(row)
        combinations = {
            'status': 'conflicts' if pair_conflict_count else 'unavailable' if pair_unavailable_count
                      else 'compatible_pairs' if checked_pairs else 'not_configured',
            'basis': 'dependent_workload_backup_pairs', 'checked_pair_count': checked_pairs,
            'conflict_count': pair_conflict_count, 'conflicts': pair_conflicts,
            'unavailable_pair_count': pair_unavailable_count, 'unavailable_pairs': pair_unavailable,
            'details_truncated': pair_conflict_count > len(pair_conflicts)
                                 or pair_unavailable_count > len(pair_unavailable)}
        return {'status': 'conflicts' if conflict_count else 'unavailable' if unavailable_count
                else 'compatible_with_current_assignments' if checked else 'not_configured',
                'basis': 'current_primary_assignments', 'checked_backup_count': checked,
                'conflict_count': conflict_count, 'conflicts': conflicts,
                'unavailable_pair_count': unavailable_count, 'unavailable_pairs': unavailable,
                'details_truncated': conflict_count > len(conflicts) or unavailable_count > len(unavailable),
                'fallback_combinations': combinations}

    def preview(self, owner, specs, policy=None):
        """Show the explicit recovery choice; never admit, select or run a model."""
        from .orchestration_workflow_plan import normalize_policy
        normalized = normalize_policy({} if policy is None else policy)
        recovery = normalized.get('failure_recovery')
        self.authority(owner, specs, normalized)
        retry = recovery['retry_once'] if recovery else False
        backups = recovery['fallback_capsules'] if recovery else {}
        if recovery == DEFAULT_RECOVERY:
            status = 'default' if normalized['max_repair_rounds'] != 0 else 'no_round_budget'  # Source305: None.
        elif not recovery or not (retry or backups):
            status = 'disabled'
        elif normalized['max_repair_rounds'] == 0:
            status = 'no_round_budget'
        else:
            status = 'planned'
        round_warning = None
        if (normalized['max_repair_rounds'] == 1
                and all(any(spec['role'] == role and (retry or backups.get(spec['workload_id']))
                            for spec in specs) for role in ('worker', 'reviewer'))):
            round_warning = ('One repair/recovery round is shared by the entire workflow. '
                             'Using it for a worker leaves no round for a later reviewer failure or review repair. '
                             'Configured backups do not grant additional rounds.')
        return {
            'status': status, 'policy_supplied': policy is not None,
            'max_repair_rounds': normalized['max_repair_rounds'],
            'deadline_seconds': normalized['deadline_seconds'],
            'retry_once': retry,
            'backup_independence': self._preview_backup_independence(specs, backups),
            'round_budget_warning': round_warning,
            'retryable_provider_codes': sorted(_RETRY),
            'fallback_only_provider_codes': sorted(PROVIDER_FAILURE_CODES - _RETRY - _STOP - {'upstream_status'}),
            'workloads_without_fallback': [spec['workload_id'] for spec in specs
                                           if not backups.get(spec['workload_id'])],
            'privacy': recovery['privacy'] if recovery else None,
            'minimum_context_tokens': recovery['minimum_context_tokens'] if recovery else None,
            'workloads': [{'workload_id': spec['workload_id'],
                           'fallback_capsules': list(backups.get(spec['workload_id'], []))}
                          for spec in specs],
            'guidance': 'Recovery is on when policy.failure_recovery is omitted (status default). '
                'Name backups only to choose them first; otherwise the same agent moves to the next connected route. '
                'Planned means backup task authority is valid, not that a route is ready or recovery is guaranteed. '
                'Check backup_independence: conflicts cannot recover against those current assignments; unavailable is not approval. '
                'Also check backup_independence.fallback_combinations: backups for a worker and its reviewer may conflict '
                'even when both differ from the primaries. Conflicting pairs cannot be used together; other pairs may remain usable. '
                'Compatible pairs do not establish availability or remaining recovery budget. Recovery never jointly switches an unfailed reviewer. '
                'max_repair_rounds 0 leaves no round for recovery; an explicit cap is shared with review repairs. '
                'The original deadline still applies. '
                'retry_once handles transient failures, not output/context exhaustion or malformed responses; '
                'those need an explicitly configured fallback, or a separately authorized revised assignment. '
                'An output allowance includes reasoning: an identical retry does not increase it. '
                'workloads_without_fallback cannot automatically recover fallback-only failures. '
                'The provider-code lists exclude upstream_status: HTTP 408/429/500/502/503/504 may retry; '
                '400/401/402/403/404/410/413 require fallback. Route capacity failures may retry; other supported route failures need fallback. '
                'Only confirmed terminal model failures with no uncertain tool effect, and no effect outside the task\'s own copy, qualify. '
                'Retry and fallback also require an explicit host-only exchange receipt, or the receipt of an '
                'own-tools job (its work stays in the job\'s own copy); '
                'historical receipts without it and unproven native CLI effects do not qualify. '
                'Completed work is retained. Backup route health, context, privacy, independent review and resources '
                'are rechecked at recovery. This preview grants no permissions or admission.'}

    def validate_plan(self, config, entry, rounds=()):
        original = config['original_workloads']
        effective = entry['context']['original_workloads']
        if len(original) != len(effective):
            raise ValueError('Recovery changed task scope')
        allowed = (config['policy'].get('failure_recovery') or {}).get('fallback_capsules', {})
        # A workload's own agent may run on another route only where a recovery receipt in this round or an
        # earlier one moved it there. Without the journal's rounds, no override is accepted.
        moved = {}
        for previous in rounds:
            if previous['round_index'] <= entry['round_index']:
                for row in previous.get('recovery', {}).get('decisions', []):
                    if 'to_route_ref' in row:
                        moved.setdefault(row['workload_id'], set()).add(row['to_route_ref'])
        pictures = [row for row in (entry.get('recovery') or {}).get('decisions', [])
                    if row.get('code') == PICTURE_ROUTE_CODE]
        if pictures:
            # markfix1 fix round (2): the route a picture step was moved to is one marked worker_images now.
            from .cli_job_fabric import picture_routes
            marks, _rows = picture_routes(self.fabric)
            capsules = {c.capsule_id: c for c in self.fabric.agent_graph.snapshot().capsules}
            specs = {item['workload_id']: item for item in effective}
            for row in pictures:
                spec = specs.get(row['workload_id'], {})
                agent = capsules.get(row['to_capsule_id'])
                ref = spec.get('model_route_ref') or (None if agent is None else agent.model_route_ref) or (
                    'model-route:' + str(spec.get('role')))
                if ref not in marks:
                    raise ValueError('recovery_picture_route_not_marked')
        for source, current in zip(original, effective):
            route = current.get('model_route_ref')
            base = {key: value for key, value in current.items() if key != 'model_route_ref'}
            if ({**base, 'capsule_id': source['capsule_id']} != source
                    or current['capsule_id'] not in [source['capsule_id'], *allowed.get(source['workload_id'], [])]
                    or (route is not None and (current['capsule_id'] != source['capsule_id']
                                               or route not in moved.get(source['workload_id'], ())))):
                raise ValueError('Recovery changed assignment or used an unapproved backup')

    def _own_tools_attempt(self, entry, spec, state):
        """Source328a (item i): whether this failed attempt's own record says it was an own-tools job (the saved
        fact _safe_failure reads). False when the record is not there or cannot be read."""
        try:
            capsule = next(c for c in self.fabric.agent_graph.snapshot().capsules
                           if c.capsule_id == spec['capsule_id'])
            events = self.fabric.event_store.read_correlation(
                operation_stream_id(capsule.session, entry['operation_id']),
                f"recursive-model/{spec['workload_id']}/{state['attempt']}")
            failed = [event.payload for event in events if event.event_type == 'recursive.model.failed']
            return len(failed) == 1 and failed[0].get('own_tools_job') is True
        except Exception as exc:
            _lookup_failed('own_tools_attempt', exc, spec.get('workload_id'))  # Source338a (B3): a row; still False.
            return False

    def _job_route_identity(self, capsule, role):
        """Source328a (item i): the identity of the route an own-tools job of this agent runs on, when that is not
        the agent's route itself. A role-default route whose model is a CLI login hands its job to that login's
        published CLI route (cli_job_fabric.own_tools_step, Source301), and that route is what the attempt's
        record holds. Asked with the function the run itself uses. None when the agent's route runs its own job,
        or it cannot be read now: any failure of this lookup means "not known" (as _own_tools_attempt), never the
        end of a recovery that works without it."""
        from .cli_job_fabric import _published_cli_route, cli_route_executor
        try:
            executor = self.fabric._capsule_model_executor(capsule, role=role, dispatch_id='recovery-identity')
            if cli_route_executor(executor) is not None:
                return None
            published = _published_cli_route(self.fabric, executor, capsule.capsule_id)
            return None if published is None else self._review_identity(published.route)
        except Exception as exc:
            _lookup_failed('job_route_identity', exc, None)  # Source338a (B3): a row; still "not known".
            return None

    def _safe_failure(self, entry, spec, state, tool_events):
        capsule = next(c for c in self.fabric.agent_graph.snapshot().capsules if c.capsule_id == spec['capsule_id'])
        events = self.fabric.event_store.read_correlation(
            operation_stream_id(capsule.session, entry['operation_id']),
            f"recursive-model/{spec['workload_id']}/{state['attempt']}")
        failed = [event.payload for event in events if event.event_type == 'recursive.model.failed']
        if not failed:
            raise NotAModelFailure('failure_is_not_a_model_call')  # Source136.
        if len(failed) != 1 or failed[0].get('host_tools_only') is not True:
            raise NotRecoverable('failure_has_no_safe_terminal_receipt')
        # Source319a: an own-tools job's failure says so as its own saved fact. Its work stayed in the job's own
        # copy, so the step may run again whatever the route's exchange is; the routes' own flags are untouched.
        if failed[0].get('exchange_host_only') is not True and failed[0].get('own_tools_job') is not True:
            raise NotRecoverable('failure_has_no_host_only_exchange_receipt')
        facts = failed[0].get('provider_failure')
        action = failure_action(facts)
        if action is None:
            raise NotRecoverable('failure_not_recoverable')
        if action == 'fallback' and failed[0].get('own_tools_job') is True:
            # Source325a: an own-tools job that died with no reason AR names (its CLI's process ended, or reported a
            # failure nobody has a name for) did not show its route to be at fault. The step gets the one ordinary
            # retry on that route first, as the codes in RETRY do, and starts from the job's kept patch. Every named
            # failure, every stop code and every call that is not an own-tools job keep the step they had.
            from .cli_job_fabric import died_unnamed
            context = entry['context']
            if died_unnamed(self.fabric, facts['code'], spec=spec, workflow_context=context,
                            original_by_id={row['workload_id']: row for row in context['original_workloads']},
                            operation_id=entry['operation_id'], attempt=state['attempt']):
                action = 'retry'
        route = self.inspection_route(entry['context']['workflow_id'], capsule, spec['role'], dispatch_id='recovery-inspect')
        binding = self.fabric._recursive_routing_binding(capsule, spec['routing_phase'], spec['role'], route=route,
            review_contract='orchestration.v2' if spec['role'] == 'reviewer' else None)
        registry, _ = self.fabric._recursive_tool_manifest(capsule, binding)
        prepared, terminal, asked = {}, set(), set()
        reader_definitions = None
        for event in tool_events:
            if not event.event_type.startswith('mediated_tool.'):
                continue
            payload = event.payload
            invocation = payload.get('invocation')
            # Prepared/approval events carry the invocation. Terminal receipts
            # instead carry its hash and the exact prepared-event reference.
            scope = invocation if isinstance(invocation, dict) else payload
            if scope.get('workload_id') != spec['workload_id']:
                continue
            if (scope.get('operation_id') != entry['operation_id']
                    or scope.get('workload_attempt') != state['attempt']):
                raise ValueError('prior_tool_outcome_uncertain')
            if event.event_type == 'mediated_tool.prepared':
                from .mediated_context_rollover import READ_TOOL_ID
                from .mediated_context_tools import context_read_definitions
                from .mediated_tool_contracts import MediatedToolError
                if invocation['tool_id'] == READ_TOOL_ID:
                    # This host reader has its own executor, outside the application catalog.
                    # Use the same immutable definitions as execution, never a name-only exemption.
                    if reader_definitions is None:
                        reader_definitions = {item.version: item for item in context_read_definitions().values()}
                    definition = reader_definitions.get(invocation['tool_version'])
                    if definition is None:
                        raise ValueError('prior_tool_definition_unavailable')
                else:
                    try:
                        definition = registry.resolve(invocation['tool_id'], invocation['tool_version']).definition
                    except MediatedToolError as exc:
                        raise ValueError('prior_tool_definition_unavailable') from exc
                from .workspace_task_tools import WORKSPACE_EFFECT_TOOLS
                if ((definition.effect != 'read_only' and invocation['tool_id'] not in WORKSPACE_EFFECT_TOOLS)
                        or payload.get('definition_sha256') != definition.definition_sha256):
                    raise ValueError('prior_tool_effect_prevents_replay')
                prepared[event.event_hash] = payload
                asked.discard(payload.get('invocation_sha256'))
            elif event.event_type in {'mediated_tool.succeeded', 'mediated_tool.failed'}:
                reference = payload.get('prepared_event_hash')
                if reference is None and event.event_type == 'mediated_tool.failed' and (
                        payload.get('error_code'), payload.get('decision'), payload.get('approval_id'),
                        payload.get('result_artifact')) == ('invalid_arguments', 'deny', None, None):
                    continue  # Input rejected before approval, preparation or any handler call.
                started = prepared.get(reference)
                if (started is None or reference in terminal or any(
                        payload.get(key) != started.get(key) for key in
                        ('invocation_sha256', 'definition_sha256', 'catalog_sha256', 'routing_receipt_sha256'))
                        or any(payload.get(key) != started['invocation'].get(key)
                               for key in ('lease_id', 'fencing_token'))):
                    raise ValueError('prior_tool_outcome_uncertain')
                terminal.add(reference)
            elif event.event_type == 'mediated_tool.approval_required':
                # Every write to the task's own copy asks first, and its later receipts settle it. Source297 (auditor
                # 090500 A): so does a read-only tool that asks first (a web read). Either stays in `asked` until its
                # prepared receipt, which checks the definition hash; one never settled stays uncertain.
                from .workspace_task_tools import WORKSPACE_EFFECT_TOOLS
                tool_id = (invocation or {}).get('tool_id')
                if tool_id not in WORKSPACE_EFFECT_TOOLS and not _read_only_tool(registry, invocation or {}):
                    raise ValueError('prior_tool_outcome_uncertain')
                asked.add(payload.get('invocation_sha256'))
            elif event.event_type == 'mediated_tool.indeterminate':
                raise ValueError('prior_tool_outcome_uncertain')
        if asked or not prepared.keys() <= terminal:
            raise ValueError('prior_tool_outcome_uncertain')
        return action, facts['code']

    def plan(self, config, entry, saved, rounds):
        """Return changed full assignments and a receipt, or refuse recovery."""
        policy = config['policy']['failure_recovery']
        effective = [dict(item) for item in entry['context']['original_workloads']]
        states = {row['workload_id']: row for row in saved['operation']['workloads']}
        failures = [spec for spec in entry['workloads'] if states[spec['workload_id']]['state'] == 'failed'
                    and str(states[spec['workload_id']].get('failure_reason', '')).startswith('executor_error:')]
        if any('test_command' in spec for spec in failures):
            raise ValueError('host_test_outcome_requires_inspection_no_model_retry')
        if any(states[spec['workload_id']].get('failure_reason') == 'executor_error:capture_clash' for spec in failures):
            # merge1: not a model failure. The job's work is in the copy with its clash; the round loop sends it to the
            # step's repair round (orchestration_workflow._clash_findings), never to another route.
            raise NotRecoverable('capture_clash_goes_to_repair')
        if any(states[spec['workload_id']].get('failure_reason') == 'executor_error:worker_no_change' for spec in failures):
            # imgfix2 (C3): not a model failure: the step's worker changed nothing twice in a fix round; it blocks.
            raise NotRecoverable('worker_no_change_blocks')
        from .harness_reportable_errors import reportable_reason_code
        if any(reportable_reason_code(states[spec['workload_id']].get('failure_reason')) for spec in failures):
            # Source281: a size limit AR enforces gives the same result on any route, so no route is tried; the
            # workload's own failure stands and the workflow says which limit it was.
            raise NotRecoverable('harness_limit_not_retried_on_another_route')
        if not failures:
            return None
        from .orchestration_workflow_journal import (  # Source305, Source323a
            MAX_ROUND_INDEX, RESTART_RERUN_CODE, free_restart_rounds, restart_rerun_limit, round_limit)
        # Source323a (A6): a step that ended only because AR restarted is rerun on the same route. That rerun counts
        # as no round, uses no retry and holds on free and trial routes too, for the step's first reruns of this kind
        # (as many as the restart-repeat guard allows); after them the ordinary budget applies as before.
        # At the storage guard there is no free rerun: the record has no round left to hold it.
        if entry['round_index'] >= MAX_ROUND_INDEX:
            raise ValueError('recovery_budget_exhausted')
        free_before, reruns = free_restart_rounds(rounds)
        restarted = {spec['workload_id'] for spec in failures
                     if states[spec['workload_id']].get('failure_reason') == 'executor_error:' + RESTART_RERUN_CODE
                     and reruns.get(spec['workload_id'], 0) < restart_rerun_limit()}
        over = entry['round_index'] >= round_limit(config['policy'], rounds)
        if over and len(restarted) != len(failures):
            raise ValueError('recovery_budget_exhausted')
        authority = self.fabric._operation_authority(entry['operation_id'])
        events = authority.event_store.read_stream(authority.stream_id)
        capsules = {c.capsule_id: c for c in self.fabric.agent_graph.snapshot().capsules}
        resolver = self.fabric.model_route_execution_resolver
        if resolver is None:
            raise ValueError('recovery_route_inventory_unavailable')
        from .endpoint_model_pool import route_host  # Second review Q1: an endpoint route's host, by its ref.
        # Recovery now runs by default, so a resolver without a status reader must block cleanly, not crash.
        reader = getattr(resolver, 'route_statuses', None)
        routes, statuses = resolver.configured_model_routes(), (reader() if callable(reader) else [])
        decisions, moved = [], []
        starts = []  # Third round F3: the order's waits this round, begun after its last check.
        identities = {}
        # Only outputs retained in this round identify completed work. A previous
        # version of a currently failed worker must not identify its next attempt.
        scheduled = {spec['workload_id'] for spec in entry['workloads']}
        retained = {wid: receipt for wid, receipt in entry['context']['prior_outputs'].items()
                    if wid not in scheduled}
        retained.update({wid: receipt for wid, receipt in saved['outputs'].items()
                         if receipt['role'] == 'worker' and states[wid]['state'] == 'completed'})
        for spec in effective:
            if 'test_command' in spec and spec['workload_id'] in retained:
                from .workflow_test_stage import verified_result
                verified_result(self.fabric, retained[spec['workload_id']])
        def identity(cid, role, historical=True):
            key = (cid, role, historical)
            if key not in identities:
                route = self.inspection_route(config['workflow_id'] if historical else None,
                    capsules[cid], role, dispatch_id='recovery-identity')
                identities[key] = self._review_identity(route)
            return identities[key]
        attempt_streams = {}
        def attempted_identities(wid, cid, role):
            key = ('attempted', wid, cid, role)
            if key not in identities:
                observed = []
                for previous in rounds:
                    prior_spec = next((item for item in previous['workloads']
                        if item['workload_id'] == wid and item['capsule_id'] == cid), None)
                    if prior_spec is None:
                        continue
                    stream = operation_stream_id(capsules[cid].session, previous['operation_id'])
                    if stream not in attempt_streams:
                        attempt_streams[stream] = self.fabric.event_store.read_stream(stream)
                    scoped = [event for event in attempt_streams[stream] if event.payload.get('workload_id') == wid]
                    accepted = [event.payload for event in scoped if event.event_type == 'recursive.model.accepted']
                    if not accepted and any(event.event_type in {'recursive.model.started', 'recursive.model.completed'}
                                            for event in scoped):
                        raise ValueError('recorded_attempt_route_missing')
                    for binding in accepted:
                        routed = binding.get('routing_receipt')
                        route = routed.get('route') if isinstance(routed, dict) else None
                        fields = ('provider_id', 'endpoint_origin', 'requested_model', 'privacy')
                        if (binding.get('role') != role or prior_spec['role'] != role
                                or binding.get('routing_phase') != prior_spec['routing_phase']
                                or type(binding.get('attempt')) is not int or binding['attempt'] < 1
                                or not isinstance(route, dict) or set(route) != set(fields)
                                or any(type(route[field]) is not str or not route[field] for field in fields)):
                            raise ValueError('recorded_attempt_route_invalid')
                        observed.append(self._review_identity(ModelRoute(
                            *(route[field] for field in fields), model_key=binding.get('model_key'))))
                # A failure before model admission has no attempted route; keep
                # its existing configured-route check, never invent history.
                identities[key] = tuple(observed) if observed else (identity(cid, role),)
            return identities[key]
        def route_identity(cid, role, ref):
            """The identity of an agent on a given route: its own, or one a recovery moved it to."""
            if ref == (capsules[cid].model_route_ref or 'model-route:' + role):
                return identity(cid, role)
            key = ('route', cid, role, ref)
            if key not in identities:
                route = self.inspection_route(None, replace(capsules[cid], model_route_ref=ref), role,
                                              dispatch_id='recovery-identity')
                identities[key] = self._review_identity(route)
            return identities[key]
        from . import backup_order
        order_facts = {}  # Source338a (C): the order used and the settings revision it was read at, for the round row.
        entries = backup_order.saved(self.fabric, facts=order_facts)  # Source333a: one order; None: as today.
        wait_refs = {}  # Source333a: the route the order's wait entry chose, by step (second review B5).
        skipped = {}  # Source338a (B8): by step, each route the round passed over and why (labels only).
        def passed_over(step, ref, reason):
            """Source338a (L2): a label only. `ref` and `reason` may be callables, made here, so a label that can't be
            made reads 'unknown' and nothing it does can fail, block or change the plan."""
            try:
                rows = skipped.setdefault(step, [])
                if len(rows) >= 24:
                    return
                try:
                    ref = ref() if callable(ref) else ref
                except Exception:
                    ref = 'unknown'
                try:
                    reason = reason() if callable(reason) else reason
                except Exception:
                    reason = 'unknown'
                rows.append({'route_ref': str(ref)[:240], 'reason': str(reason)[:96]})
            except Exception:
                pass
        def pool_refs(capsule, role, failed_ref, tried_refs, privacy, step, takes, thinking_off=frozenset()):
            """Connected routes for the same agent, in the chat backup's order: other CLI logins, free hosted,
            unlabelled hosted, paid only when the failed route was paid, then local. Skips the failed provider,
            routes already tried, held providers, cooling logins, routes the agent's tools can't use, and routes the
            recovery's own route check would refuse for this role, context or privacy, so the pool never changes why
            a named choice failed. Source333a: a saved backup order replaces this order, its money rule and paid
            reviewer backups; its wait entry may add a held CLI login due back in time (N1: the failed one too, once
            per step). Source335a X1: the wait entry is judged on the routes `takes` says the step can really take
            (the checks the candidates get after the pool), and the decision leaves one wait row."""
            from .chat_model_backup import held_providers
            held = held_providers()
            failed = next((row for row in routes if row['route_ref'] == failed_ref), None)
            provider = None if failed is None else failed.get('provider_id')
            money = failed is not None and failed.get('usage_policy') == 'metered'
            # Switched on, a reviewer takes paid routes right after the CLI logins: quality before price.
            from .harness_settings_live import live_env  # The saved setting now.
            paid_first = role == 'reviewer' and live_env(PAID_REVIEWER_ENV, 'paid_reviewer_backups') != '0'
            def tier(row):
                if entries is not None:
                    return backup_order.rank(entries, row)
                if row.get('privacy') != 'remote_allowed':
                    return 4
                if not row['route_ref'].startswith('endpoint:'):
                    return 0
                if paid_first:
                    return 1 if row.get('usage_policy') == 'metered' else 2
                return {'free_tier': 1, 'trial': 1, 'metered': 3}.get(row.get('usage_policy'), 2)
            def why_left_out(row):
                """Source338a (B8): the first of the loop's checks below that refused this row, as a reason code.
                Called only after the row was refused, through passed_over (L2: an error reads 'unknown'); it reads
                what the checks read, in their order, so the host is looked up only where the cooling check did."""
                if row['route_ref'] in tried_refs:
                    return 'tried'
                if row.get('provider_id') in held:
                    return 'provider_held'
                if row.get('provider_id') == provider and row['route_ref'] not in thinking_off:
                    return 'failed_provider'
                if entries is None and tier(row) == 3 and not money:
                    return 'paid_not_allowed'
                if privacy == 'local_only' and row.get('privacy') == 'remote_allowed':
                    return 'privacy'
                if cooling_left(row.get('provider_id'), row.get('model'), route_host(resolver, row['route_ref'])) > 0:
                    return 'cooling'
                return 'context_too_small'
            found = []
            for row in sorted((row for row in routes if tier(row) is not None), key=tier):
                if (row['route_ref'] in tried_refs  # Source337a R6: a thinking-off route passes its provider's skip.
                        or row.get('provider_id') in (
                            {*held} if row['route_ref'] in thinking_off else {provider, *held})
                        or (entries is None and tier(row) == 3 and not money)
                        or (privacy == 'local_only' and row.get('privacy') == 'remote_allowed')
                        # Source332a F2: its model too; second review Q1: on its own host.
                        or cooling_left(row.get('provider_id'), row.get('model'),
                                        route_host(resolver, row['route_ref'])) > 0
                        or (route_ceiling(row.get('provider_id'), row.get('model'), route_host(resolver, row['route_ref']))
                            or policy['minimum_context_tokens'])
                        < policy['minimum_context_tokens']):
                    passed_over(step, row['route_ref'], lambda: why_left_out(row))
                    continue
                try:
                    require_agent_tool_support(row, capsule.capability_ids)
                except ValueError:
                    passed_over(step, row['route_ref'], 'tools_unsupported')
                    continue
                alone = select_model_route({'candidate_route_refs': [row['route_ref']], 'role': role,
                        'minimum_context_tokens': policy['minimum_context_tokens'], 'privacy': privacy},
                        routes=routes, statuses=statuses)
                if alone['selected_route_ref'] != row['route_ref'] and not (  # S3: busy alone, thinking off waits.
                        row['route_ref'] in thinking_off and set(alone['candidates'][0]['reasons']) <= {'busy'}):
                    passed_over(step, row['route_ref'], lambda: 'selection:' + ','.join(
                        sorted(str(reason) for reason in (alone['candidates'][0]['reasons'] if alone['candidates']
                                                          else ['no_candidate']))[:4]))
                    continue
                found.append(row['route_ref'])
            first = [ref for ref in found if ref in thinking_off][:1]  # Source337a R6: taken first; S4: one at most.
            for ref in [ref for ref in found if ref not in thinking_off][8:]:
                passed_over(step, ref, 'past_the_eight')
            found = [ref for ref in found if ref not in thinking_off][:8]  # Z1: the wait is judged on the eight.
            waits = None if entries is None or privacy == 'local_only' else backup_order.wait_entry(entries)
            by_ref = {row['route_ref']: row for row in routes}
            if entries is not None and privacy == 'local_only':
                backup_order.not_waited(entries, 'local_only', for_what='workflow')  # X1: still one row.
            elif waits is not None and (any(takes(ref) for ref in first)  # Source337a S4: thinking off is ahead.
                                        or any(tier(by_ref[ref]) < waits[0] and takes(ref) for ref in found)):
                backup_order.not_waited(entries, 'usable_route_ahead', for_what='workflow')
            elif waits is not None:
                def fits(row):
                    # The loop's own checks, but for a held login: its only refusal may be its rate limit.
                    if (route_ceiling(row.get('provider_id'), row.get('model')) or policy['minimum_context_tokens']
                            ) < policy['minimum_context_tokens']:
                        return False
                    try:
                        require_agent_tool_support(row, capsule.capability_ids)
                    except ValueError:
                        return False
                    picked = select_model_route({'candidate_route_refs': [row['route_ref']], 'role': role,
                        'minimum_context_tokens': policy['minimum_context_tokens'], 'privacy': privacy},
                        routes=routes, statuses=statuses)['candidates']
                    return (bool(picked) and set(picked[0]['reasons']) <= {'rate_limited'}
                            and takes(row['route_ref'], used=row is not failed))  # X1: a login it can take.
                # Third round F3: a login another step waits for this round is not waited for twice.
                waiting = {taken[0].get('provider_id') for taken, *_ in starts}
                choice = backup_order.wait_choice(
                    entries, [row for row in routes if row.get('provider_id') not in held and (row is failed or (
                              row['route_ref'] not in tried_refs and row.get('provider_id') != provider))
                              and row.get('provider_id') not in waiting],
                    usable=fits, for_what='workflow',
                    once=[[config['workflow_id'], capsule.session.session_id, step]])  # Third round F2.
                if choice is not None:
                    wait_refs[step] = choice
                    place = next((at for at, ref in enumerate(found) if tier(by_ref[ref]) > waits[0]), len(found))
                    found.insert(place, choice[0]['route_ref'])
            return first + found  # Z1: the eight, and a chosen wait kept (at most nine); R6: after its own.
        def assignment_identity(spec):
            receipt = retained.get(spec['workload_id']) if spec['role'] == 'worker' else None
            if receipt is None:
                if spec.get('model_route_ref'):
                    return route_identity(spec['capsule_id'], spec['role'], spec['model_route_ref'])
                return identity(spec['capsule_id'], spec['role'])
            if any(receipt[key] != spec[key] for key in ('workload_id', 'capsule_id', 'role', 'routing_phase')):
                raise ValueError('recorded_output_assignment_differs')
            key = ('output', receipt['operation_id'], receipt['workload_id'], receipt['attempt'])
            if key not in identities:
                identities[key] = self._review_identity(self.recorded_output_route(receipt))
            return identities[key]
        def on_route(cid, role, ref):
            """The agent as it would run on that route: its own, or one a recovery moved it to."""
            configured = capsules[cid].model_route_ref or 'model-route:' + role
            return capsules[cid] if ref in (None, configured) else replace(capsules[cid], model_route_ref=ref)
        def own_tools_refused(wid, role, cid, ref, peers, depends_on, by_wid):
            """Source324a: would the run refuse this step on (cid, ref) beside a review peer? Asked of the pairs the
            run itself compares: a reviewer and the model work it depends on directly."""
            mine = route_identity(cid, role, ref)
            if role == 'reviewer':
                return any(self._own_tools_pair_refused(on_route(cid, role, ref), by_wid[wid], mine,
                                                        assignment_identity(peer), by_wid)
                           for peer in peers if peer['workload_id'] in depends_on)
            return any(self._own_tools_pair_refused(
                           on_route(peer['capsule_id'], 'reviewer', peer.get('model_route_ref')), peer,
                           assignment_identity(peer), mine, by_wid)
                       for peer in peers if wid in peer['depends_on'])
        same = self._same_review_identity
        taken = []  # Pool routes already given to an agent in this pass.
        weighed = []  # Source338a (B8): each step's decision with what it weighed, for the round row.
        def label_of(ref):
            """Each route's usage label, as weighed (L2: None when it can't be read)."""
            try:
                return next((row.get('usage_policy') for row in routes if row.get('route_ref') == ref), None)
            except Exception:
                return None
        for spec in failures:
            wid, current, role = spec['workload_id'], spec['capsule_id'], spec['role']
            action, code = self._safe_failure(entry, spec, states[wid], events)
            prior = [decision for previous in rounds for decision in previous.get('recovery', {}).get('decisions', [])
                     if decision['workload_id'] == wid]
            # Source323a (A6): the step's first reruns after a restart are not the ordinary one retry, in either
            # direction: this one needs none, and those before it have spent none.
            rerun = wid in restarted and code == RESTART_RERUN_CODE
            free_left, spent = restart_rerun_limit(), []
            for row in prior:
                if (row['code'] == RESTART_RERUN_CODE and row['action'] == 'retry' and 'to_route_ref' not in row
                        and free_left > 0):
                    free_left -= 1
                else:
                    spent.append(row)
            current_identity = attempted_identities(wid, current, role)[-1]
            configured = capsules[current].model_route_ref or 'model-route:' + role
            # The route this attempt ran on: an earlier recovery may have moved this agent to another one.
            current_ref = spec.get('model_route_ref') or configured
            current_row = next((row for row in routes if row.get('route_ref') == current_ref), {})
            current_policy = current_row.get('usage_policy')
            # "route": the work keeps the privacy of the route it failed on.
            privacy = policy['privacy'] if policy['privacy'] != 'route' else (
                'remote_allowed' if current_row.get('privacy') == 'remote_allowed' else 'local_only')
            # Source337a R6: a reply that ran out of room goes first to the same model on a connection with thinking
            # off ("none"), if the failed one's is not. Only the skips for its provider and for a model this step ran
            # on let it through; once tried it is skipped like any tried route. Reviewer independence stands.
            thinking_off = frozenset(row['route_ref'] for row in routes if code == 'output_budget_exhausted'
                                     and current_row and current_row.get('reasoning_effort') != 'none'
                                     and row.get('reasoning_effort') == 'none' and row['route_ref'] != current_ref
                                     and (row.get('provider_id'), row.get('model'))
                                     == (current_row.get('provider_id'), current_row.get('model'))
                                     and route_host(resolver, row['route_ref']) == current_identity[0][0])  # S3: host.
            candidates = []
            from .orchestrator_fabric import ModelRouteExecutionUnavailable
            try:
                live_identity = (identity(current, role, historical=False) if current_ref == configured
                                 else route_identity(current, role, current_ref))
                current_available = True
            except ModelRouteExecutionUnavailable as noted:
                if getattr(noted, 'code', None) not in ('capacity_exhausted', 'generation_changed'):
                    note_failure('workflow_recovery.current_route_unavailable',
                                 "The failed step's own route could not be resolved; it was not retried there.",
                                 component='workflow_failure_recovery', error=noted, code='current_route_unavailable',
                                 correlation={'workflow_id': config.get('workflow_id'), 'workload_id': wid},
                                 route_ref=current_ref)
                current_available = False
            # Source326a: a retry counts against the route it was made on, not against every route its agent ran
            # this step on since.
            retried = retried_on(prior, spent, lambda cid: capsules[cid].model_route_ref or 'model-route:' + role)
            # Source328a (item i): "is the route still the one this attempt ran on?" Before, the question was put
            # with the agent's route alone. An own-tools job on a role-default route whose model is a CLI login
            # runs on that login's published CLI route, which names its own model: the two never matched, so a
            # job that died there got no retry (Run 6A, kill 3: moved to model-route:reviewer, the Grok login).
            # Now such an attempt is also compared with the route its job runs on.
            still_same = current_available and same(live_identity, current_identity)
            if current_available and not still_same and self._own_tools_attempt(entry, spec, states[wid]):
                job_identity = self._job_route_identity(on_route(current, role, current_ref), role)
                still_same = job_identity is not None and same(job_identity, current_identity)
            # The user's rule: a free or trial route gets a backup, never a retry. Source337a R4: a step that left its
            # route as unreliable keeps it as the last choice, taken only when no other route can take the step;
            # S1: never a free or trial route.
            if still_same and (rerun or (code == 'route_unreliable' and current_policy not in FREE_POLICIES) or (
                    current_policy not in FREE_POLICIES
                    and action == 'retry' and policy['retry_once'] and (current, current_ref) not in retried)):
                candidates.append((current, current_ref))
            used = {current} | {row['from_capsule_id'] for row in prior} | {row['to_capsule_id'] for row in prior}
            used_identities = [known for cid in used for known in attempted_identities(wid, cid, role)]
            for cid in policy['fallback_capsules'].get(wid, []):
                if cid in used:
                    continue
                try:
                    candidate_identity = identity(cid, role, historical=False)
                except ModelRouteExecutionUnavailable as exc:
                    passed_over(wid, lambda: capsules[cid].model_route_ref or 'model-route:' + role,
                                lambda: 'named_backup_unavailable:' + str(getattr(exc, 'code', 'unavailable'))[:64])
                    continue
                if not any(review_identities_conflict(candidate_identity, known) for known in used_identities):
                    candidates.append((cid, capsules[cid].model_route_ref or 'model-route:' + role))
                else:
                    passed_over(wid, lambda: capsules[cid].model_route_ref or 'model-route:' + role,
                                'named_backup_same_identity')
            # C: after the backups the planner named, the same agent on the next connected route.
            named = list(candidates)
            tried_refs = {current_ref, configured} | {row['to_route_ref'] for row in prior if 'to_route_ref' in row}
            # A recovery round's own spec keeps only dependencies still pending, so a reviewer of finished work would
            # have no authors to compare with. The original plan names them all.
            depends_on = next(item for item in effective if item['workload_id'] == wid)['depends_on']
            by_wid = {item['workload_id']: item for item in effective}
            peers = ([by_wid[author] for author in reviewed_authors(depends_on, by_wid)] if role == 'reviewer' else
                     [item for item in effective if item['role'] == 'reviewer'
                      and wid in reviewed_authors(item['depends_on'], by_wid)])
            def independent(cid, ref):
                return (not any(review_identities_conflict(route_identity(cid, role, ref), assignment_identity(peer))
                                for peer in peers if 'test_command' not in peer)
                        and not own_tools_refused(wid, role, cid, ref, peers, depends_on, by_wid))
            def takes(ref, used=True):
                """Source335a X1: can this step really take the pool route: the checks below, asked first."""
                try:
                    mine = route_identity(current, role, ref)
                except ModelRouteExecutionUnavailable:
                    return False
                return (not (used and ref not in thinking_off
                             and any(review_identities_conflict(mine, known) for known in used_identities))
                        and independent(current, ref))
            pool = pool_refs(capsules[current], role, current_ref, tried_refs, privacy, wid, takes, thinking_off)
            # Agents recovering together spread over the pool: a route already given to one goes last for the next.
            for ref in [*(ref for ref in pool if ref not in taken), *(ref for ref in pool if ref in taken)]:
                try:
                    candidate_identity = route_identity(current, role, ref)
                except ModelRouteExecutionUnavailable as exc:
                    passed_over(wid, ref, lambda: 'route_unavailable:' + str(getattr(exc, 'code', 'unavailable'))[:64])
                    continue
                if ref in thinking_off or not any(review_identities_conflict(candidate_identity, known)
                                                  for known in used_identities):
                    candidates.append((current, ref))
                else:
                    passed_over(wid, ref, 'same_identity_as_tried')
            if (wid in wait_refs and wait_refs[wid][0]['route_ref'] == current_ref
                    and (current, current_ref) not in candidates):
                candidates.append((current, current_ref))  # N1: the login that just failed, waited for once.
            if len(candidates) > 1 and candidates[0] == (current, current_ref) and not rerun:
                if try_next_route_first(code, current_policy):
                    candidates = [*candidates[1:], (current, current_ref)]
            if code == PICTURE_ROUTE_CODE:
                # markfix1 fix round (2): a picture step goes only to a route marked worker_images now, named backups
                # and pooled alike; none: its refusal stands (its words are on its step's row), no further tries.
                from .cli_job_fabric import picture_routes
                marks, _rows = picture_routes(self.fabric)
                for cid, ref in candidates:
                    if ref not in marks:
                        passed_over(wid, ref, 'not_marked_worker_images')
                candidates = [(cid, ref) for cid, ref in candidates if ref in marks]
                if not candidates:
                    raise NotRecoverable('no_route_can_make_pictures')
            independent_pairs = [(cid, ref) for cid, ref in candidates if independent(cid, ref)]
            for cid, ref in candidates:
                if (cid, ref) not in independent_pairs:
                    passed_over(wid, ref, 'not_independent')
            # A pool route that isn't independent is skipped quietly; only a named choice blocks as not independent.
            if named and not independent_pairs:
                raise ValueError('recovery_reviewer_not_independent')
            candidates = independent_pairs[:16]
            refs = []
            for _, ref in candidates:
                if ref not in refs:
                    refs.append(ref)
            if not refs:
                raise ValueError('recovery_candidates_exhausted:' + wid)
            selection = select_model_route({'candidate_route_refs': refs, 'role': role,
                'minimum_context_tokens':policy['minimum_context_tokens'], 'privacy':privacy},
                routes=routes, statuses=statuses)
            chosen = selection['selected_route_ref']
            # Source333a: the held login is due back before any later entry is tried. B5: this step's own choice,
            # on its own agent, and that pair is the one taken.
            # N1: the failed login may be a candidate (its retry, or added above); its wait keeps the order's place.
            waited = None if wid not in wait_refs else (current, wait_refs[wid][0]['route_ref'])
            if waited not in candidates or waited[1] not in pool:
                waited = None
            elif chosen is None or (chosen in pool and pool.index(chosen) > pool.index(waited[1])):
                chosen = waited[1]
            off = [row['route_ref'] for row in selection['candidates']
                   if row['route_ref'] in thinking_off and set(row['reasons']) <= {'busy'}]
            if off:  # Source337a S3: the same model with thinking off is taken even when busy; it waits in its line.
                chosen = off[0]
            # Source337a R4: rerun on its own route, held, where the judge stays quiet. S1: only when selection refused
            # it for its hold alone, and that hold is the "unreliable" one and nothing else.
            if (chosen is None and code == 'route_unreliable' and (current, current_ref) in candidates
                    and [row['reasons'] for row in selection['candidates'] if row['route_ref'] == current_ref]
                    == [['rate_limited']] and only_unreliable(current_row.get('provider_id'),
                                                              current_row.get('model'), route_host(resolver, current_ref))):
                chosen = current_ref
            if chosen is None:
                raise ValueError('recovery_no_eligible_route:' + wid)
            cid, ref = waited if waited is not None and chosen == waited[1] else next(
                pair for pair in candidates if pair[1] == chosen)
            if ref in thinking_off:
                moved.append({'workload_id': wid, 'from_route_ref': current_ref, 'to_route_ref': ref,
                              'from_reasoning': current_row.get('reasoning_effort'), 'to_reasoning': 'none'})
            if wid in wait_refs and (cid, ref) != waited:  # X1: the wait's choice was not taken; still one row.
                backup_order.not_waited(entries, 'earlier_choice_taken', for_what='workflow')
            item = next(item for item in effective if item['workload_id'] == wid)
            item['capsule_id'] = cid
            decision = {'workload_id':wid, 'from_capsule_id':current, 'to_capsule_id':cid, 'code':code,
                        'action':'retry' if (cid, ref) == (current, current_ref) else 'fallback'}
            if cid == current and ref != configured:
                item['model_route_ref'] = ref
                taken.append(ref)
                if ref != current_ref:
                    decision['to_route_ref'] = ref
            else:
                item.pop('model_route_ref', None)
            if (cid, ref) == waited:  # Source333a: logged, kept on its mark for this step's own call (B4).
                owner = (capsules[current].session.session_id, wid)
                starts.append((wait_refs[wid], owner, [config['workflow_id'], *owner]))
            decisions.append(decision)
            try:  # Source338a (L2): the round row's entry for this step; it can't fail the plan.
                weighed.append({'workload_id': wid, 'role': role, 'code': code, 'action': decision['action'],
                                'from_route_ref': current_ref, 'to_route_ref': ref, 'from_capsule_id': current,
                                'to_capsule_id': cid, 'from_usage_policy': current_policy,
                                'candidates': [{'route_ref': row['route_ref'],
                                                'usage_policy': label_of(row['route_ref']),
                                                'reasons': [str(reason)[:64] for reason in row['reasons']][:8]}
                                               for row in selection['candidates']][:16],
                                'passed_over': skipped.get(wid, []),
                                **({'waited_for': waited[1]} if waited is not None else {}),
                                **({'thinking_off': True} if ref in thinking_off else {}),
                                **({'restart_rerun': True} if rerun else {})})
            except Exception:
                weighed.append({'workload_id': str(wid)[:128], 'weighed': 'unknown'})
        require_independent_reviews(effective, assignment_identity)
        receipt = validate_receipt({'source_operation_id':entry['operation_id'], 'decisions':decisions})
        if over and free_restart_rounds([*rounds, {'recovery': receipt}])[0] == free_before:
            # Source323a (A6): past the budget only a round made of restart reruns alone is planned. One that had to
            # move a step to another route is an ordinary round, and there is none left.
            raise ValueError('recovery_budget_exhausted')
        for choice, owner, once in starts:  # Third round F3: only once the round's last check has passed.
            backup_order.begin(*choice, for_what='workflow', owner=owner, once=once)
        _round_rows(config, entry, moved, order_facts, weighed)
        return effective, receipt
