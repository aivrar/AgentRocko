"""Source330a (baby step 5): a step whose route is gone before its first call is moved, not blocked.

Before, a worker whose route could not be resolved, with a backup connected, blocked the workflow before round 0
(authority_unavailable:historical_route_missing_or_ambiguous): with no call accepted for that agent, the workflow's
check of its own authority had no route to check, and the step's start had no executor. Now a new workflow saves the
routes its fingerprint was made with (decision 1); the check uses the saved route only when the live lookup says the
route is gone with a recoverable route code and no call was ever accepted for that agent and role (decision 2); the
step is carried by a stand-in built from the saved route that can never send: its call ends inside its record with the
route's own code and not_sent, in one append, by fix 1's path (decision 3); recovery then moves it by its usual rules.
With no other route, the workflow ends with recovery's own reason, and the person is told in plain words (decision 4).

Real durable workflows (journal, controller, supervisor, lease broker, AR's real recovery) on stand-in routes; no
model call. In the "real_child" test the moved step's job is a script run as a real child by AR's real job runner in
the real sandbox. Login files are stand-in files the stand-in CLI writes itself; nothing here opens a real login.

The auditor's review of the first build (R1 to R5), tested below:
R1, one decision per round: a step admitted for a stand-in starts as one even when its route is back at its start, on
every path (plain, mediated, own tools); its record says generation_changed and not that the route is gone. A route
the governor charges nothing runs under its own admission. R2: an agent's earlier calls (and the stand-in's own
refusal) do not turn the stand-in off. R3 (fixed by Source331a): AR killed right after the refusal's append, the step
is the refused step after the restart and is moved, nothing sent. R4: a gone line that can't be read costs the report
nothing else. R5: the routes are saved only with recovery on, and never make a create refused.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.orchestrator_fabric import ModelRouteExecutionUnavailable
from .test_job_stop_keeps_work import project_area, stand_in  # noqa: F401  (fixtures, used by name)
from .test_job_vouched_limit import SANDBOX
from .test_orchestration_workflow import _Adapter
from .test_job_stop_keeps_work import _until
from .test_restart_reruns_step import WORKFLOW, _create, _job_seam, _open, _own_tools, _rows
from .test_workflow_failure_recovery import _policy, _scenario

SAVED_ROUTES_KEY = 'fingerprint_routes'  # workflow_failure_recovery.SAVED_ROUTES_KEY (checked below)
GONE_LINE = ("The worker step wa did not start: its route model-route:worker is gone (not connected now), and no "
             "other route is connected that this step may use, so the workflow stopped. Nothing was sent to a model.")


# --- The note test (letter 040618Z): a worker whose route is gone at its start, its backup connected ------------------

def _gone_at_start(tmp_path, **policy):
    scenario = _scenario(tmp_path, backup=True)
    # Source330a: steps wa and ra only (as vanished_scenario in test_workflow_missing_route). As first written, wb
    # shared wa's route, so it was gone too, and with its backup named for wa only it had no route left
    # (recovery_candidates_exhausted:wb). The assertions below are the note's own, unchanged.
    scenario.workloads = [spec for spec in scenario.workloads if spec['workload_id'] in {'wa', 'ra'}]
    worker_id = next(spec['capsule_id'] for spec in scenario.workloads if spec['workload_id'] == 'wa')
    primary = next(c for c in scenario.fabric.agent_graph.snapshot().capsules
                   if c.capsule_id == worker_id).model_route_ref
    scenario.create(failure_recovery=_policy(**policy))
    resolve, asked = scenario.resolver.resolve, []

    def resolution(ref, **kwargs):
        asked.append((ref, kwargs.get('dispatch_id', '')[:40]))
        if ref == primary:
            raise ModelRouteExecutionUnavailable('route_missing', 'Gone before the step started')
        return resolve(ref, **kwargs)
    scenario.resolver.resolve = resolution
    return scenario, primary, asked


def test_a_worker_whose_route_is_gone_at_its_start_is_moved_to_the_connected_backup(tmp_path):
    scenario, primary, asked = _gone_at_start(tmp_path, fallback_capsules={'wa': ['backup']})
    result = scenario.run()
    print('RESULT', result['status'], result['reason'], [r.get('recovery', {}).get('decisions') for r in result['rounds']])
    print('ASKED', [a for a in asked if a[0] == primary][:6])
    assert not scenario.worker.payloads
    assert result['status'] == 'accepted', result['reason']
    assert len(scenario.backup.payloads) == 1


# --- Helpers ----------------------------------------------------------------------------------------------------------

def _gone(scenario, ref, code='route_missing'):
    """From the moment `state['on']` is set, the route `ref` is gone: its lookup is refused with `code`."""
    resolve, state = scenario.resolver.resolve, {'on': True}

    def resolution(route_ref, **kwargs):
        if route_ref == ref and state['on']:
            raise ModelRouteExecutionUnavailable(code, 'Gone before the step started')
        return resolve(route_ref, **kwargs)
    scenario.resolver.resolve = resolution
    return state


def _decisions(result, step):
    return [(row['code'], row['action'], row.get('to_route_ref')) for entry in result['rounds']
            for row in entry.get('recovery', {}).get('decisions', []) if row['workload_id'] == step]


def _attempts(scenario, result, step, capsule_id):
    """Each recorded call of `step` by agent `capsule_id`, over every round: (round, attempt, route model, the event
    types in its record, its failed record or None)."""
    from agent_rocko.model_harness_runtime import operation_stream_id
    capsule = next(row for row in scenario.fabric.agent_graph.snapshot().capsules if row.capsule_id == capsule_id)
    found = []
    for index, entry in enumerate(result['rounds']):
        events = [event for event in scenario.fabric.harness.runtime.store.read_stream(
                      operation_stream_id(capsule.session, entry['operation_id']))
                  if event.payload.get('workload_id') == step and event.event_type.startswith('recursive.model.')]
        for attempt in sorted({event.payload['attempt'] for event in events}):
            mine = [event for event in events if event.payload['attempt'] == attempt]
            accepted = next(event.payload for event in mine if event.event_type == 'recursive.model.accepted')
            failed = next((event.payload for event in mine if event.event_type == 'recursive.model.failed'), None)
            found.append((index, attempt, accepted['routing_receipt']['route']['requested_model'],
                          [event.event_type for event in mine], failed))
    return found


def _other_reviewer(scenario):
    """One more connected route, at another provider, that no step names."""
    def review(document):
        return json.dumps({'schema_version': 2, 'plan_sha256': document['plan_sha256'], 'verdict': 'approved',
                           'summary': 'Verified saved outputs',
                           'evidence_sha256': list(dict.fromkeys(row['artifact_sha256']
                                                                 for row in document['dependencies'])),
                           'blocking_findings': [], 'suggested_tasks': []})
    other = _Adapter('reviewer', review)
    other.route = replace(other.route, provider_id='resolved.other-reviewer', model='other-model')
    other.native_tool_owner, other.context_tokens, other.host_only_exchange = False, 32768, True
    scenario.resolver.executors['model-route:other'] = other
    return other


REFUSED = {'version': 2, 'category': 'route', 'code': 'route_missing', 'status_code': None, 'process_returncode': None,
           'primary_failure': None}


# --- Decision 1: what a new workflow saves ----------------------------------------------------------------------------

def test_a_new_workflow_saves_the_routes_its_fingerprint_was_made_with_and_a_replay_keeps_them(tmp_path):
    from agent_rocko import workflow_failure_recovery
    assert getattr(workflow_failure_recovery, 'SAVED_ROUTES_KEY', None) == SAVED_ROUTES_KEY
    scenario = _scenario(tmp_path, backup=True)
    scenario.create(failure_recovery=_policy(fallback_capsules={'wa': ['backup']}))
    rows = scenario.controller._journal(scenario.workflow_id).snapshot()['config'][SAVED_ROUTES_KEY]
    assert [(row['capsule_id'], row['role'], row['model_route_ref']) for row in rows] == [
        ('workflow-ra', 'reviewer', 'model-route:reviewer'), ('workflow-rb', 'reviewer', 'model-route:reviewer'),
        ('workflow-wa', 'worker', 'model-route:worker'), ('workflow-wb', 'worker', 'model-route:worker')]
    wa = rows[2]
    assert (wa['provider_id'], wa['endpoint'], wa['model'], wa['privacy'], wa['model_key'], wa['context_tokens']) == (
        scenario.worker.route.provider_id, scenario.worker.route.endpoint, scenario.worker.route.model,
        scenario.worker.route.privacy, scenario.worker.route.model_key, 32768)
    scenario.create(failure_recovery=_policy(fallback_capsules={'wa': ['backup']}))  # An exact replay.
    assert scenario.controller._journal(scenario.workflow_id).snapshot()['config'][SAVED_ROUTES_KEY] == rows


def test_an_old_workflow_without_saved_routes_blocks_as_before(tmp_path, monkeypatch):
    """A workflow made before Source330a has no saved routes: the old rule stands for it unchanged."""
    from agent_rocko.orchestration_workflow_journal import WorkflowJournal
    create = WorkflowJournal.create
    monkeypatch.setattr(WorkflowJournal, 'create', lambda self, config, **values: create(
        self, {key: value for key, value in config.items() if key != SAVED_ROUTES_KEY}, **values))
    scenario = _scenario(tmp_path, backup=True)
    scenario.create(failure_recovery=_policy(fallback_capsules={'wa': ['backup']}))
    assert SAVED_ROUTES_KEY not in scenario.controller._journal(scenario.workflow_id).snapshot()['config']
    _gone(scenario, 'model-route:worker')
    result = scenario.run()
    assert (result['status'], result['reason']) == (
        'blocked', 'authority_unavailable:historical_route_missing_or_ambiguous')
    assert not scenario.worker.payloads and not scenario.backup.payloads


# --- Decision 2: the saved route only for a route that is gone ---------------------------------------------------------

def test_a_live_route_that_resolves_to_another_model_is_still_authority_changed(tmp_path):
    scenario = _scenario(tmp_path, backup=True)
    scenario.create(failure_recovery=_policy(fallback_capsules={'wa': ['backup']}))
    scenario.worker.route = replace(scenario.worker.route, model='unapproved-replacement')
    result = scenario.run()
    assert (result['status'], result['reason']) == ('blocked', 'authority_changed')
    assert not scenario.worker.payloads and not scenario.backup.payloads


# --- Decision 3: the stand-in's one recorded call, then a move ----------------------------------------------------------

def test_the_gone_step_s_call_ends_in_one_append_with_its_route_code_nothing_sent_and_is_never_retried_there(
        tmp_path, monkeypatch):
    scenario = _scenario(tmp_path, backup=True)
    scenario.workloads = [spec for spec in scenario.workloads if spec['workload_id'] in {'wa', 'ra'}]
    scenario.create(failure_recovery=_policy(fallback_capsules={'wa': ['backup']}))
    _gone(scenario, 'model-route:worker')
    store = scenario.fabric.harness.runtime.store
    append, appends = store.append_command, []

    def append_command(**values):
        if values['correlation_id'].startswith('recursive-model/wa/'):
            appends.append((values['correlation_id'], [spec.event_type for spec in values['events']]))
        return append(**values)
    monkeypatch.setattr(store, 'append_command', append_command)
    result = scenario.run()
    assert result['status'] == 'accepted', result['reason']
    assert _decisions(result, 'wa') == [('route_missing', 'fallback', None)]
    assert result['outputs']['wa']['capsule_id'] == 'backup'
    # The gone route's one call: accepted, started and ended in one append, nothing sent, the route's own code.
    assert appends[0] == ('recursive-model/wa/1', ['recursive.model.accepted', 'recursive.model.started',
                                                   'recursive.model.failed']), appends
    (index, attempt, model, types, failed), = _attempts(scenario, result, 'wa', 'workflow-wa')
    assert (index, attempt, model) == (0, 1, scenario.worker.route.model)
    assert (failed['error_code'], failed['host_tools_only'], failed['exchange_host_only'], failed['route_gone'],
            failed['provider_failure']) == ('route_missing', True, True, True, REFUSED)
    assert 'own_tools_job' not in failed
    # Never retried on the gone route: the agent made that one call only, and the route got no request.
    assert not scenario.worker.requests and len(scenario.backup.payloads) == 1


def test_a_reviewer_whose_route_is_gone_before_round_0_is_moved_to_another_connected_route(tmp_path):
    scenario = _scenario(tmp_path)
    scenario.worker.reply = lambda document: json.dumps({'worker': document['assignment']['workload_id'], 'ok': True})
    other = _other_reviewer(scenario)
    scenario.create(failure_recovery=_policy())
    _gone(scenario, 'model-route:reviewer')
    result = scenario.run()
    assert result['status'] == 'accepted', result['reason']
    assert _decisions(result, 'ra') == [('route_missing', 'fallback', 'model-route:other')]
    assert _decisions(result, 'rb') == [('route_missing', 'fallback', 'model-route:other')]
    assert not scenario.reviewer.requests and len(other.requests) == 2
    (index, attempt, model, types, failed), = _attempts(scenario, result, 'ra', 'workflow-ra')[:1]
    assert (index, model, failed['error_code'], failed['route_gone']) == (0, scenario.reviewer.route.model,
                                                                           'route_missing', True)


def test_a_reviewer_whose_route_goes_before_a_later_round_and_that_has_not_run_yet_is_moved(tmp_path, monkeypatch):
    """wa fails once in round 0, so its reviewer ra does not run there; rb does, on the reviewer route. Then that route
    goes away, before round 1, where ra runs for the first time: ra is moved; rb's finished review stands."""
    scenario = _scenario(tmp_path)  # wa fails once with transport_error and is retried in round 1.
    other = _other_reviewer(scenario)
    scenario.create(failure_recovery=_policy())
    state = _gone(scenario, 'model-route:reviewer')
    state['on'] = False
    prepare = scenario.controller._prepare

    def prepare_round(*args, **kwargs):
        if kwargs.get('recovery'):
            state['on'] = True  # The route goes away between round 0 and round 1.
        return prepare(*args, **kwargs)
    monkeypatch.setattr(scenario.controller, '_prepare', prepare_round)
    result = scenario.run()
    assert result['status'] == 'accepted', result['reason']
    assert _decisions(result, 'wa') == [('transport_error', 'retry', None)]
    assert _decisions(result, 'ra') == [('route_missing', 'fallback', 'model-route:other')]
    assert [payload['assignment']['workload_id'] for payload in scenario.reviewer.payloads] == ['rb']
    assert [payload['assignment']['workload_id'] for payload in other.payloads] == ['ra']
    (index, attempt, model, types, failed), = _attempts(scenario, result, 'ra', 'workflow-ra')[:1]
    assert (index, model, failed['error_code'], failed['route_gone']) == (1, scenario.reviewer.route.model,
                                                                           'route_missing', True)


# --- Decision 4: no other route ----------------------------------------------------------------------------------------

def test_with_no_other_route_connected_the_workflow_ends_with_recovery_s_reason_and_the_person_is_told(tmp_path):
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    scenario = _scenario(tmp_path)
    runtime = BoundedWorkflowRuntime(scenario.controller)
    scenario.controller.create(
        workflow_id=scenario.workflow_id, owner_capsule_id='rocko', workloads=scenario.workloads,
        policy={'max_workers': 2, 'failure_recovery': _policy()}, command_id='create-workflow',
        _continuation={'origin': {'kind': 'manual_workflow', 'command_id': 'user-task'}})

    def absent(*args, **kwargs):
        raise ModelRouteExecutionUnavailable('route_missing', 'Nothing is connected')
    scenario.resolver.resolve = absent
    result = scenario.run()
    assert (result['status'], result['reason']) == (
        'blocked', 'model_recovery_blocked:recovery_candidates_exhausted:wa'), result['reason']
    assert not scenario.worker.requests and not scenario.reviewer.requests
    view = scenario.controller.page_view(scenario.controller.read(scenario.workflow_id))
    assert view['job_report']['route_gone'] == {'line': GONE_LINE}
    journal, ends = scenario.controller._journal(scenario.workflow_id), time.monotonic() + 60
    while runtime.completion(scenario.workflow_id) is None:
        runtime._complete(journal)
        assert time.monotonic() < ends, "the workflow's completion was never written"
        time.sleep(0.05)
    notice = json.loads(runtime.completion_notice(scenario.workflow_id).content)
    assert notice['completion']['reason'] == 'model_recovery_blocked:recovery_candidates_exhausted:wa'
    assert notice['job_report']['route_gone'] == {'line': GONE_LINE}


def test_a_blocked_workflow_whose_step_was_not_refused_for_a_gone_route_gets_no_such_line(tmp_path):
    """The same reason with no gone route behind it (a failure no other route may take): no line about a gone route."""
    from agent_rocko.model_provider import ModelProviderError
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    scenario = _scenario(tmp_path)
    BoundedWorkflowRuntime(scenario.controller)

    def fails(document):
        raise ModelProviderError('unsupported_tool_calls', 'test failure')
    scenario.worker.reply = fails
    scenario.controller.create(
        workflow_id=scenario.workflow_id, owner_capsule_id='rocko', workloads=scenario.workloads,
        policy={'max_workers': 2, 'failure_recovery': _policy(retry_once=False)}, command_id='create-workflow',
        _continuation={'origin': {'kind': 'manual_workflow', 'command_id': 'user-task'}})
    result = scenario.run()
    assert (result['status'], result['reason']) == (
        'blocked', 'model_recovery_blocked:recovery_candidates_exhausted:wa'), result['reason']
    view = scenario.controller.page_view(scenario.controller.read(scenario.workflow_id))
    assert 'route_gone' not in (view.get('job_report') or {})


# --- The moved step's job as a real child ------------------------------------------------------------------------------

@SANDBOX
def test_real_child_a_worker_whose_route_is_gone_runs_its_job_as_a_real_child_on_the_backup_route(
        tmp_path, stand_in, monkeypatch):
    """wa's route is gone before round 0. Its stand-in is refused (no process starts for it), recovery moves it to the
    connected route at another provider, and there its step runs as an own-tools job: AR's real job runner, the real
    sandbox, the stand-in CLI as a real child."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    run, seen = _job_seam(stand_in.root, stand_in.fake, monkeypatch.setattr, host_only=False)
    scenario = _open(tmp_path, create=True, host_only=False, backup=True)
    BoundedWorkflowRuntime(scenario.controller)  # Composes the completion delivery; never started.
    calls = _own_tools(scenario, lambda request: run(request, "report"), monkeypatch.setattr)
    scenario.controller.create(
        workflow_id=WORKFLOW, owner_capsule_id="rocko", workloads=scenario.workloads,
        policy={"max_workers": 1, "failure_recovery": {"retry_once": True, "fallback_capsules": {},
                                                       "minimum_context_tokens": 16384, "privacy": "local_only"}},
        command_id="create-workflow", _continuation={"origin": {"kind": "manual_workflow", "command_id": "user-task"}})
    _gone(scenario, 'model-route:worker')
    result = scenario.controller.run(workflow_id=WORKFLOW, run_id="test-run")
    status = (result["status"], result["reason"], _decisions(result, "wa"))
    assert _decisions(result, "wa") == [("route_missing", "fallback", "model-route:backup")], status
    assert result["status"] == "accepted", status
    # One real job ran, for wa on the backup route, and it ended well; nothing ran on the gone route.
    row, = _rows(stand_in)
    assert (row["ok"], row["ended"]) == (True, True) and len(seen) == 1 and len(calls) == 1
    assert not scenario.worker.requests
    assert sorted(payload["assignment"]["workload_id"] for payload in scenario.backup.payloads) == ["wa", "wb"]
    (index, attempt, model, types, failed), = _attempts(scenario, result, "wa", "workflow-wa")[:1]
    assert (index, model, failed["error_code"], failed["route_gone"]) == (0, scenario.worker.route.model,
                                                                           "route_missing", True)


# --- R1: one decision per round -----------------------------------------------------------------------------------------

def _charged(monkeypatch, providers=('resolved.worker',)):
    """The broker's budget holds a provider permit for these providers, so the governor charges their routes one, as
    it charges every remote route (resource_governed_execution.resource_request). Called before the scenario is made."""
    from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
    from . import test_orchestration_workflow as base
    real = base._route_execution_fabric

    def charged(tmp_path, resolver, **values):
        values.setdefault('budget', ResourceBudget(
            ResourceVector(2_000, 2_000_000_000, 16, 0, 0, {},
                           provider_slots_by_provider={provider: 4 for provider in providers}),
            ResourceVector(500, 500_000_000, 4, 0, 0, {}), ResourceVector(0, 0, 0, 0, 0, {})))
        return real(tmp_path, resolver, **values)
    monkeypatch.setattr(base, '_route_execution_fabric', charged)


def _gone_at_graph(scenario, ref='model-route:worker'):
    """`ref` is gone while a round's graph is made (the round's admission of its steps) and connected at every other
    lookup, the step's own start among them."""
    resolve = scenario.resolver.resolve

    def resolution(route_ref, **kwargs):
        if route_ref == ref and str(kwargs.get('dispatch_id', '')).startswith('recursive-plan-'):
            raise ModelRouteExecutionUnavailable('route_missing', 'Gone while the round was admitted')
        return resolve(route_ref, **kwargs)
    scenario.resolver.resolve = resolution


def _mediated(scenario, monkeypatch):
    """Every step takes the fabric's mediated path (AR's tools): the fabric decides `mediated` and hands the harness
    its mediated call. The mediated runner itself is a stand-in that records the call and asks the step's provider,
    as the runner's own model turn does. Returns the calls that reached it: (workload, provider model)."""
    calls = []
    monkeypatch.setattr(scenario.fabric, '_recursive_has_executable_tools', lambda manifest: True)

    def mediated(context, capsule, request, binding, provider, **values):
        calls.append((context.workload.request.workload_id, provider.route.model))
        return provider.execute(request, cancellation=values.get('cancellation'))
    monkeypatch.setattr(scenario.fabric, '_execute_mediated_recursive', mediated)
    return calls


CHANGED = {'version': 2, 'category': 'route', 'code': 'generation_changed', 'status_code': None,
           'process_returncode': None, 'primary_failure': None}


def _appends_of(scenario, monkeypatch, step):
    store = scenario.fabric.harness.runtime.store
    append, appends = store.append_command, []

    def append_command(**values):
        if values['correlation_id'].startswith(f'recursive-model/{step}/'):
            appends.append((values['correlation_id'], [spec.event_type for spec in values['events']]))
        return append(**values)
    monkeypatch.setattr(store, 'append_command', append_command)
    return appends


def _refused_as_changed(scenario, result, step, capsule_id, appends):
    """The step's round-0 call: one append, generation_changed, nothing sent, and no word of a gone route."""
    assert appends[0] == (f'recursive-model/{step}/1', ['recursive.model.accepted', 'recursive.model.started',
                                                        'recursive.model.failed']), appends
    (index, attempt, model, types, failed), = _attempts(scenario, result, step, capsule_id)[:1]
    assert (index, attempt, model) == (0, 1, scenario.worker.route.model)
    assert (failed['error_code'], failed['host_tools_only'], failed['exchange_host_only'],
            failed['provider_failure']) == ('generation_changed', True, True, CHANGED)
    assert 'route_gone' not in failed and 'own_tools_job' not in failed


def test_r1_a_mediated_step_admitted_as_gone_whose_route_is_back_at_its_start_starts_as_gone(tmp_path, monkeypatch):
    _charged(monkeypatch)
    scenario = _scenario(tmp_path, backup=True)
    scenario.workloads = [spec for spec in scenario.workloads if spec['workload_id'] in {'wa', 'ra'}]
    scenario.create(failure_recovery=_policy(fallback_capsules={'wa': ['backup']}))
    _gone_at_graph(scenario)
    calls = _mediated(scenario, monkeypatch)
    appends = _appends_of(scenario, monkeypatch, 'wa')
    graphs = []
    real = scenario.fabric._project_operation_graph

    def graph(**values):
        made = real(**values)
        graphs.append({item.request.workload_id: dict(item.request.requested.provider_slots_by_provider)
                       for item in made.items})
        return made
    monkeypatch.setattr(scenario.fabric, '_project_operation_graph', graph)
    result = scenario.run()
    assert result['status'] == 'accepted', result['reason']
    # Round 0 admitted wa for its stand-in: no provider permit, where the live route is charged one.
    assert graphs[0]['wa'] == {} and graphs[1]['wa'] == {'resolved.worker': 1}, graphs
    assert scenario.fabric.harness.runtime.resource_governor.charges_provider(scenario.worker, phase='worker')
    _refused_as_changed(scenario, result, 'wa', 'workflow-wa', appends)
    assert _decisions(result, 'wa') == [('generation_changed', 'fallback', None)]
    assert result['outputs']['wa']['capsule_id'] == 'backup'
    # Nothing ran under the stand-in's admission: wa's one mediated call is the backup's.
    assert ('wa', scenario.worker.route.model) not in calls and ('wa', scenario.backup.route.model) in calls
    assert not scenario.worker.requests and len(scenario.backup.requests) == 1


@SANDBOX
def test_real_child_r1_an_own_tools_step_admitted_as_gone_whose_route_is_back_starts_no_job_and_is_moved(
        tmp_path, stand_in, monkeypatch):
    """wa's route is charged a provider permit. It is gone while round 0 is admitted and back at wa's start: no job
    folder, no process, one append; recovery moves wa to the connected route at another provider, where its job runs
    as a real child (AR's real job runner, the real sandbox, the stand-in CLI)."""
    from agent_rocko.model_harness_runtime import recursive_request_id
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    _charged(monkeypatch)
    run, seen = _job_seam(stand_in.root, stand_in.fake, monkeypatch.setattr, host_only=False)
    scenario = _open(tmp_path, create=True, host_only=False, backup=True)
    BoundedWorkflowRuntime(scenario.controller)  # Composes the completion delivery; never started.
    calls = _own_tools(scenario, lambda request: run(request, "report"), monkeypatch.setattr)
    scenario.workloads = [spec for spec in scenario.workloads if spec['workload_id'] in {'wa', 'ra'}]
    scenario.controller.create(
        workflow_id=WORKFLOW, owner_capsule_id="rocko", workloads=scenario.workloads,
        policy={"max_workers": 1, "failure_recovery": {"retry_once": True, "fallback_capsules": {},
                                                       "minimum_context_tokens": 16384, "privacy": "local_only"}},
        command_id="create-workflow", _continuation={"origin": {"kind": "manual_workflow", "command_id": "user-task"}})
    _gone_at_graph(scenario)
    appends = _appends_of(scenario, monkeypatch, 'wa')
    result = scenario.controller.run(workflow_id=WORKFLOW, run_id="test-run")
    assert result["status"] == "accepted", result["reason"]
    assert _decisions(result, "wa") == [("generation_changed", "fallback", "model-route:backup")]
    _refused_as_changed(scenario, result, 'wa', 'workflow-wa', appends)
    # One job only, for round 1 on the backup route; none, and no job folder, for round 0's admission.
    row, = _rows(stand_in)
    assert row["request_id"] == recursive_request_id(result["rounds"][1]["operation_id"], "wa", 1)
    assert (row["ok"], row["ended"]) == (True, True) and len(seen) == 1 and calls == [row["request_id"]]
    assert not scenario.worker.requests


def test_r1_a_route_charged_nothing_runs_under_its_own_admission_when_it_is_back_at_its_start(tmp_path):
    """The stand-in's admission and the route's own are the same here: the step runs as admitted."""
    scenario = _scenario(tmp_path, backup=True)
    scenario.worker.reply = lambda document: json.dumps({'worker': document['assignment']['workload_id'], 'ok': True})
    scenario.workloads = [spec for spec in scenario.workloads if spec['workload_id'] in {'wa', 'ra'}]
    scenario.create(failure_recovery=_policy(fallback_capsules={'wa': ['backup']}))
    _gone_at_graph(scenario)
    assert not scenario.fabric.harness.runtime.resource_governor.charges_provider(scenario.worker, phase='worker')
    result = scenario.run()
    assert result['status'] == 'accepted', result['reason']
    assert len(result['rounds']) == 1 and _decisions(result, 'wa') == []
    assert [payload['assignment']['workload_id'] for payload in scenario.worker.payloads] == ['wa']
    assert not scenario.backup.requests
    assert all(failed is None for *_, failed in _attempts(scenario, result, 'wa', 'workflow-wa'))


def test_r1_with_no_other_route_a_step_admitted_as_gone_ends_with_recovery_s_reason_and_no_gone_line(
        tmp_path, monkeypatch):
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    _charged(monkeypatch)
    scenario = _scenario(tmp_path)
    BoundedWorkflowRuntime(scenario.controller)
    scenario.workloads = [spec for spec in scenario.workloads if spec['workload_id'] in {'wa', 'ra'}]
    scenario.controller.create(
        workflow_id=scenario.workflow_id, owner_capsule_id='rocko', workloads=scenario.workloads,
        policy={'max_workers': 1, 'failure_recovery': _policy()}, command_id='create-workflow',
        _continuation={'origin': {'kind': 'manual_workflow', 'command_id': 'user-task'}})
    _gone_at_graph(scenario)
    result = scenario.run()
    assert (result['status'], result['reason']) == (
        'blocked', 'model_recovery_blocked:recovery_candidates_exhausted:wa'), result['reason']
    assert not scenario.worker.requests
    (index, attempt, model, types, failed), = _attempts(scenario, result, 'wa', 'workflow-wa')
    assert failed['error_code'] == 'generation_changed' and 'route_gone' not in failed
    view = scenario.controller.page_view(scenario.controller.read(scenario.workflow_id))
    assert 'route_gone' not in (view.get('job_report') or {})


# --- R2: earlier calls do not turn the stand-in off ---------------------------------------------------------------------

def _other_worker(scenario):
    """One more connected route, at another provider, that no step names."""
    other = _Adapter('worker', lambda document: json.dumps({'worker': document['assignment']['workload_id'],
                                                            'ok': True}))
    other.route = replace(other.route, provider_id='resolved.other-worker', model='other-worker-model')
    other.native_tool_owner, other.context_tokens, other.host_only_exchange = False, 32768, True
    scenario.resolver.executors['model-route:other-worker'] = other
    return other


def test_r2_two_steps_of_one_agent_and_role_whose_route_is_gone_both_end_inside_their_records_and_are_moved(
        tmp_path):
    scenario = _scenario(tmp_path)
    scenario.worker.reply = lambda document: json.dumps({'worker': document['assignment']['workload_id'], 'ok': True})
    for spec in scenario.workloads:
        if spec['workload_id'] == 'wb':
            spec['capsule_id'] = 'workflow-wa'  # wa and wb: one agent, one role.
    other = _other_worker(scenario)
    scenario.create(max_workers=1, failure_recovery=_policy())
    _gone(scenario, 'model-route:worker')
    result = scenario.run()
    assert result['status'] == 'accepted', result['reason']
    for step in ('wa', 'wb'):
        assert _decisions(result, step) == [('route_missing', 'fallback', 'model-route:other-worker')], step
        (index, attempt, model, types, failed), = _attempts(scenario, result, step, 'workflow-wa')[:1]
        assert (index, types) == (0, ['recursive.model.accepted', 'recursive.model.started',
                                      'recursive.model.failed']), step
        assert (failed['error_code'], failed['route_gone'], failed['host_tools_only']) == ('route_missing', True, True)
    assert not scenario.worker.requests
    assert sorted(payload['assignment']['workload_id'] for payload in other.payloads) == ['wa', 'wb']


def test_r2_an_agent_that_ran_in_round_0_and_whose_route_is_gone_before_round_1_is_moved_and_accepted(tmp_path):
    """wa's work is rejected in round 0 and repaired in round 1, after its route went away (while its review ran)."""
    from .test_orchestration_workflow import _decode
    scenario = _scenario(tmp_path, backup=True)
    scenario.workloads = [spec for spec in scenario.workloads if spec['workload_id'] in {'wa', 'ra'}]
    scenario.worker.reply = lambda document: json.dumps({'worker': 'wa', 'ok': False})
    scenario.backup.reply = lambda document: json.dumps({'worker': 'wa', 'ok': True})
    state = _gone(scenario, 'model-route:worker')
    state['on'] = False

    def review(document):
        rejected = [row['workload_id'] for row in document['dependencies'] if not _decode(row['output'])['ok']]
        if rejected:
            state['on'] = True  # The worker's route goes away before round 1.
        return json.dumps({'schema_version': 2, 'plan_sha256': document['plan_sha256'],
                           'verdict': 'rejected' if rejected else 'approved', 'summary': 'Checked',
                           'evidence_sha256': list(dict.fromkeys(row['artifact_sha256']
                                                                 for row in document['dependencies'])),
                           'blocking_findings': [{'workload_id': wid, 'kind': 'repairable', 'detail': 'Repair it.'}
                                                 for wid in rejected],
                           'suggested_tasks': []})
    scenario.reviewer.reply = review
    scenario.create(failure_recovery=_policy(fallback_capsules={'wa': ['backup']}))
    result = scenario.run()
    print('R2B', result['status'], result['reason'], _decisions(result, 'wa'))
    assert result['status'] == 'accepted', result['reason']
    assert [payload['assignment']['workload_id'] for payload in scenario.worker.payloads] == ['wa']
    assert _decisions(result, 'wa') == [('route_missing', 'fallback', None)]
    attempts = _attempts(scenario, result, 'wa', 'workflow-wa')
    assert attempts[0][4] is None, 'round 0: completed on its route'
    assert (attempts[1][0], attempts[1][4]['error_code'], attempts[1][4]['route_gone']) == (1, 'route_missing', True)
    assert result['outputs']['wa']['capsule_id'] == 'backup' and len(scenario.backup.payloads) == 1


# --- R3: AR restarted right after the refusal's one append -------------------------------------------------------------

def refusal_child_main(tmp, backup='backup'):
    """The AR process of the R3 test: wa's route is gone; its stand-in's refusal is written in its one append, and then
    this process holds before the step's failure is recorded anywhere else. The test ends it with SIGKILL. `backup`:
    'backup' (a second connected route, at another provider) or 'none' (Source331a review T1: no other route)."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    scenario = _open(tmp, create=True, backup=backup == 'backup')
    scenario.workloads = [spec for spec in scenario.workloads if spec['workload_id'] in {'wa', 'ra'}]
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1)
    harness = scenario.fabric.harness.runtime
    real = harness.execute_borrowed_role

    def execute(*args, **values):
        try:
            return real(*args, **values)
        except ModelRouteExecutionUnavailable as exc:
            if getattr(exc, 'route_gone', None) is True:
                (Path(tmp) / 'refused').write_text(values['workload_id'])
                time.sleep(3600)
            raise
    harness.execute_borrowed_role = execute
    _create(scenario)
    _gone(scenario, 'model-route:worker')
    runtime.start()
    runtime.submit(WORKFLOW, 'run-one')
    time.sleep(3600)


def _killed_after_the_refusal(tmp, backup):
    """A real AR process (refusal_child_main) over the stores under `tmp`, ended with SIGKILL right after wa's refusal
    is written in its one append."""
    import agent_rocko
    here = Path(__file__).resolve()
    code = ("import sys; sys.path[:0] = [%r, %r]; "
            "from tests.foundation.test_route_gone_at_step_start import refusal_child_main; "
            "refusal_child_main(*sys.argv[1:])"
            % (str(here.parents[2]), str(Path(agent_rocko.__file__).resolve().parents[1])))
    ar = subprocess.Popen([sys.executable, '-c', code, str(tmp), backup], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)
    try:
        def refused():
            if ar.poll() is not None:
                raise AssertionError('the AR process ended early: ' + ar.stderr.read().decode()[-3000:])
            return (Path(tmp) / 'refused').exists()
        _until(refused, 120, "the refusal's append")
        os.kill(ar.pid, signal.SIGKILL)  # AR dies. No clean-up of its own runs.
        ar.wait()
    finally:
        if ar.poll() is None:
            ar.kill()


def _ended(scenario, runtime):
    """The workflow's own runtime runs it until it ends by itself: its record, page view and completion notice."""
    _until(lambda: scenario.controller.read(WORKFLOW)['status'] in ('accepted', 'blocked', 'cancelled'), 240,
           'the workflow to end by itself')
    result = scenario.controller.read(WORKFLOW)
    _until(lambda: runtime.completion_notice(WORKFLOW) is not None, 30, 'the completion notice')
    return result, scenario.controller.page_view(result), json.loads(runtime.completion_notice(WORKFLOW).content)


@pytest.mark.parametrize('still_gone', [True, False], ids=['route_still_gone', 'route_back'])
def test_ar_killed_right_after_a_gone_route_s_refusal_moves_the_step_after_the_restart_and_nothing_is_sent(
        tmp_path, still_gone):
    """The auditor's R3, fixed by Source331a. After the restart, the supervisor's question about wa (held running with
    nobody running it) is answered with the refusal its record proves (the one command that wrote the attempt's accept,
    start and end is the refusal's): wa is failed with the reason the ordinary path gives a refused step, and recovery
    moves it to the connected backup by its usual rule, as it does with no restart. Before Source331a the workflow
    stopped with "AR restarted" and the result was called unknown. Nothing is sent for the refused attempt, it is
    never run again (no IndeterminateModelAttempt), and the refusal's one append stands as written. The same holds with
    the route back by the restart: the record, not the route's state now, says what the step was."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    _killed_after_the_refusal(tmp_path, 'backup')
    scenario = _open(tmp_path, create=False, backup=True)
    if still_gone:
        _gone(scenario, 'model-route:worker')
    executed, real = [], scenario.fabric.harness.runtime.execute_borrowed_role

    def execute(*args, **values):
        executed.append((values['operation_id'], values['workload_id'], values['attempt']))
        return real(*args, **values)
    scenario.fabric.harness.runtime.execute_borrowed_role = execute
    lines = []
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1,
                                     operation_log=SimpleNamespace(emit=lambda **line: lines.append(line)))
    runtime.start()
    try:
        _until(lambda: scenario.controller.read(WORKFLOW)['status'] in ('accepted', 'blocked', 'cancelled'), 240,
               'the workflow to end by itself')
        result = scenario.controller.read(WORKFLOW)
        _until(lambda: runtime.completion_notice(WORKFLOW) is not None, 30, 'the completion notice')
        notice = json.loads(runtime.completion_notice(WORKFLOW).content)
    finally:
        runtime.stop(timeout_seconds=30)
    seen = (result['status'], result['reason'], _decisions(result, 'wa'))
    # Before Source331a: ('blocked', 'ar_restarted', []).
    assert seen == ('accepted', 'reviews_accepted_untested', [('route_missing', 'fallback', 'model-route:backup')]), seen
    # Nothing sent on the gone route, and the refused attempt was never run again (so no IndeterminateModelAttempt
    # could be raised): the one call made for wa is the moved one, on the backup.
    refused_operation = result['rounds'][0]['operation_id']
    assert not [row for row in executed if row[0] == refused_operation and row[1] == 'wa']
    assert not scenario.worker.requests and len(scenario.backup.requests) == 1
    assert not any('Indeterminate' in json.dumps(line, default=str) for line in lines)
    # The step is the refused step: failed with the ordinary path's reason; its record is the refusal's one append.
    state = {item['workload_id']: item
             for item in scenario.controller._saved(refused_operation)['operation']['workloads']}
    assert (state['wa']['state'], state['wa'].get('failure_reason')) == (
        'failed', 'executor_error:ModelRouteExecutionUnavailable')
    (index, attempt, model, types, failed), = _attempts(scenario, result, 'wa', 'workflow-wa')[:1]
    assert (index, attempt) == (0, 1)
    assert types == ['recursive.model.accepted', 'recursive.model.started', 'recursive.model.failed']
    assert (failed['error_code'], failed['route_gone'], failed['host_tools_only']) == ('route_missing', True, True)
    assert notice['completion']['reason'] == 'reviews_accepted_untested'


def test_ar_killed_right_after_a_gone_route_s_refusal_with_no_other_route_ends_as_it_does_with_no_restart(tmp_path):
    """Source331a review T1. wa's route is gone at its start and no other route is connected. With no restart the
    workflow stops with recovery's own reason and the person reads the gone-route line. AR killed right after the
    refusal's one append and started again: the same end, the same line, nothing sent, the refused attempt never run
    again."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    # The same workflow with no kill, in one process.
    (tmp_path / 'no-kill').mkdir()
    plain = _open(tmp_path / 'no-kill', create=True, backup=False)
    plain.workloads = [spec for spec in plain.workloads if spec['workload_id'] in {'wa', 'ra'}]
    runtime = BoundedWorkflowRuntime(plain.controller, max_active=1)
    _create(plain)
    _gone(plain, 'model-route:worker')
    runtime.start()
    try:
        runtime.submit(WORKFLOW, 'run-one')
        result, view, notice = _ended(plain, runtime)
    finally:
        runtime.stop(timeout_seconds=30)
    ordinary = (result['status'], result['reason'], _decisions(result, 'wa'),
                (view.get('job_report') or {}).get('route_gone'), notice['completion']['reason'],
                (notice.get('job_report') or {}).get('route_gone'))
    exhausted = 'model_recovery_blocked:recovery_candidates_exhausted:wa'
    assert (ordinary[:2], ordinary[3:]) == (('blocked', exhausted), ({'line': GONE_LINE}, exhausted,
                                                                     {'line': GONE_LINE})), ordinary
    assert not plain.worker.requests

    (tmp_path / 'killed').mkdir()
    _killed_after_the_refusal(tmp_path / 'killed', 'none')
    scenario = _open(tmp_path / 'killed', create=False, backup=False)
    _gone(scenario, 'model-route:worker')
    executed, real = [], scenario.fabric.harness.runtime.execute_borrowed_role

    def execute(*args, **values):
        executed.append((values['operation_id'], values['workload_id'], values['attempt']))
        return real(*args, **values)
    scenario.fabric.harness.runtime.execute_borrowed_role = execute
    lines = []
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1,
                                     operation_log=SimpleNamespace(emit=lambda **line: lines.append(line)))
    runtime.start()
    try:
        result, view, notice = _ended(scenario, runtime)
    finally:
        runtime.stop(timeout_seconds=30)
    seen = (result['status'], result['reason'], _decisions(result, 'wa'),
            (view.get('job_report') or {}).get('route_gone'), notice['completion']['reason'],
            (notice.get('job_report') or {}).get('route_gone'))
    # Before Source331a: ('blocked', 'ar_restarted', ...): the result was called unknown, with no gone line.
    assert seen == ordinary, seen
    refused_operation = result['rounds'][0]['operation_id']
    assert not [row for row in executed if row[0] == refused_operation and row[1] == 'wa']
    assert not scenario.worker.requests
    assert not any('Indeterminate' in json.dumps(line, default=str) for line in lines)
    state = {item['workload_id']: item
             for item in scenario.controller._saved(refused_operation)['operation']['workloads']}
    assert (state['wa']['state'], state['wa'].get('failure_reason')) == (
        'failed', 'executor_error:ModelRouteExecutionUnavailable')


# --- R4: the gone line costs the report nothing else ---------------------------------------------------------------------

def test_r4_a_gone_line_that_cannot_be_read_is_left_out_and_the_rest_of_the_report_is_saved(tmp_path, monkeypatch):
    from agent_rocko.model_harness_runtime import operation_stream_id
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    scenario = _scenario(tmp_path)
    BoundedWorkflowRuntime(scenario.controller)
    scenario.controller.create(
        workflow_id=scenario.workflow_id, owner_capsule_id='rocko', workloads=scenario.workloads,
        policy={'max_workers': 2, 'failure_recovery': _policy()}, command_id='create-workflow',
        _continuation={'origin': {'kind': 'manual_workflow', 'command_id': 'user-task'}})

    def absent(*args, **kwargs):
        raise ModelRouteExecutionUnavailable('route_missing', 'Nothing is connected')
    scenario.resolver.resolve = absent
    lines = []
    monkeypatch.setattr(scenario.fabric, '_emit', lambda **line: lines.append(line))
    store, read = scenario.fabric.event_store, scenario.fabric.event_store.read_stream
    capsule = next(row for row in scenario.fabric.agent_graph.snapshot().capsules if row.capsule_id == 'workflow-wa')
    broken, save = set(), scenario.controller._save_job_report

    def read_stream(stream_id, *args, **values):
        if stream_id in broken:
            raise OSError("the gone step's record could not be read")
        return read(stream_id, *args, **values)

    def saving(snapshot, *args, **values):
        # While the report is made, wa's own call records (what the gone line reads) can't be read.
        broken.update(operation_stream_id(capsule.session, entry['operation_id']) for entry in snapshot['rounds'])
        try:
            return save(snapshot, *args, **values)
        finally:
            broken.clear()
    monkeypatch.setattr(store, 'read_stream', read_stream)
    monkeypatch.setattr(scenario.controller, '_save_job_report', saving)
    result = scenario.run()
    assert result['reason'] == 'model_recovery_blocked:recovery_candidates_exhausted:wa'
    assert scenario.controller.job_report(scenario.workflow_id) is None, 'nothing else to say at the finish'
    # The same look with another line to say (here a restart's): that line is saved, and only the gone line is out.
    restart = {'restarted_at_ms': 1, 'steps': [{'workload_id': 'wb', 'role': 'worker', 'host_test': False}],
               'line': 'AR restarted while step wb (a worker) was running.'}
    scenario.controller._save_job_report(scenario.controller._journal(scenario.workflow_id).snapshot(), restart,
                                         settled=True)
    report = scenario.controller.job_report(scenario.workflow_id)
    assert report['restart'] == restart and 'route_gone' not in report and 'unavailable' not in report
    said = {line['event_type'] for line in lines if 'route_gone' in line['event_type'] or 'job_report' in
            line['event_type']}
    assert said == {'orchestrator.workflow.route_gone_line_not_read'}, said


# --- R5: the saved routes and the config's size limit -------------------------------------------------------------------

def test_r5_without_failure_recovery_no_routes_are_saved(tmp_path):
    scenario = _scenario(tmp_path)
    scenario.create(failure_recovery=None)
    assert SAVED_ROUTES_KEY not in scenario.controller._journal(scenario.workflow_id).snapshot()['config']


def test_r5_the_saved_routes_are_never_the_reason_a_create_is_refused(tmp_path, monkeypatch):
    """At the limit to the byte the routes are kept; one byte under it they are left out and the create goes through; a
    config too large without them is refused as before. The journal's limit is lowered here to sizes measured from a
    real create (a plan alone is held to 64 KiB, so a test config does not reach the real 256 KiB); the journal and
    the fit read the one constant. Each workflow is made as the lead makes one (with completion delivery)."""
    from agent_rocko import orchestration_workflow_journal as journal
    from agent_rocko.orchestration_workflow_journal import _json
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    assert journal.MAX_WORKFLOW_CONFIG_BYTES == 256 * 1024
    scenario = _scenario(tmp_path)
    BoundedWorkflowRuntime(scenario.controller)
    made = []

    def create():
        number = len(made)
        workflow_id = f'workflow-size-{number:03d}'
        made.append(workflow_id)
        scenario.controller.create(
            workflow_id=workflow_id, owner_capsule_id='rocko', workloads=scenario.workloads,
            policy={'max_workers': 2, 'failure_recovery': _policy()}, command_id='create-workflow',
            _continuation={'origin': {'kind': 'manual_workflow', 'command_id': f'user-task-{number:03d}'}})
        config = scenario.controller._journal(workflow_id).snapshot()['config']
        return len(_json(config)), SAVED_ROUTES_KEY in config
    size, kept = create()
    assert kept
    config = scenario.controller._journal(made[0]).snapshot()['config']
    rows = size - len(_json({key: value for key, value in config.items() if key != SAVED_ROUTES_KEY}))
    assert rows > 0
    monkeypatch.setattr(journal, 'MAX_WORKFLOW_CONFIG_BYTES', size)
    assert create() == (size, True), 'at the limit: kept'
    monkeypatch.setattr(journal, 'MAX_WORKFLOW_CONFIG_BYTES', size - 1)
    assert create() == (size - rows, False), 'over it with the routes only: saved without them'
    monkeypatch.setattr(journal, 'MAX_WORKFLOW_CONFIG_BYTES', size - rows - 1)
    with pytest.raises(Exception, match='artifact too large'):
        create()
