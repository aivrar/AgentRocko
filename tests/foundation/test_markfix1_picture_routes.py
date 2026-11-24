"""markfix1 (the auditor, 11-19): a step whose grant names a picture runs only on a route marked worker_images.

Try 62's picture step went to the role's default route, which had no mark, so its worker had no image tool. The marks
are the routes list's own (image_worker_routes for CLI routes, mediated_image_routes for the others), read from the
same owners the routes list reads (the resolver's CLI routes and configured rows, the fabric's ComfyUI supervisors).
A: start_change gives a picture worker a marked route: a named route must be marked; with none named, AR's real spread
chooses among the marked routes; none marked: refused before anything is made, in the words of what kept each out.
B: at a worker step's start, a picture grant on an unmarked route is refused inside the step's recorded call, nothing
sent, with a route code recovery moves a step for.

Real start_change (its real mediated executor), real spread (route_for_new_agent, choose, select_model_route), real
marks. Stand-ins: the gateway's two reads and the saved settings (planfix1's _gateway), python3 for the bridge, the
ComfyUI installed answer, the routes' statuses; in B, AR's real durable workflow on the test adapters' routes."""
import json
from types import SimpleNamespace as NS

import pytest

from agent_rocko import cli_job_fabric, cli_route_spread as spread
from agent_rocko.mediated_tool_contracts import MediatedToolExecutionError
from agent_rocko.provider_failure_receipts import RECOVERABLE_ROUTE_CODES
from .test_planfix1_worker_images import PNG, PICTURE, _gateway, _picture_task, python_here  # noqa: F401
from .test_start_change import ARGS, _Authority, _run
from agent_rocko.start_change import START_CHANGE_V15_DISCOVERY as PICTURES  # 126: a picture may be named

CODEX, CLAUDE, GROK = 'openai.codex-cli', 'anthropic.claude-sdk', 'xai.grok-cli'
IDS = {'codex-main': CODEX, 'claude-main': CLAUDE, 'grok-main': GROK, 'codex-ar': CODEX}
REF = 'model-route:cli/'
RUNTIME = NS(worker=NS(route=NS(provider_id=CODEX, model='m')), reviewer=NS(route=NS(provider_id=CODEX, model='m')))
PICTURE_ARGS = {**{k: v for k, v in ARGS.items() if k != 'worker_route'},
                'editable_paths': ['src/wordcount.py', PICTURE]}


def _rows():
    return [{'route_ref': REF + rid, 'provider_id': p, 'model': 'm', 'privacy': 'remote_allowed',
             'transport': 'portable_cli', 'supported_roles': ['worker', 'reviewer', 'orchestrator'], 'capacity': 1,
             'context_tokens': 131072} for rid, p in IDS.items()]


def _statuses():
    return [{'route_ref': REF + rid, 'provider_id': p, 'published': True, 'active_health': None,
             'queueing_enabled': True, 'queued_invocation_count': 0, 'available_capacity': 1,
             'context_tokens': 131072} for rid, p in IDS.items()]


@pytest.fixture(autouse=True)
def _nothing_cooling(monkeypatch):
    monkeypatch.setattr(spread, 'cooling_left', lambda provider, model=None: 0)


def _fabric(tmp_path, monkeypatch, *, comfy=True, modes=None, codex=False, capsules=()):
    gateway = _gateway(tmp_path, monkeypatch, modes=modes)
    if codex:  # The saved setting that gives Codex jobs AR's tools.
        settings = {"cli_worker_tools": "own", "cli_worker_tools_routes": modes or {"codex-ar": "ar"},
                    "cli_job_tools_codex": True}
        from agent_rocko import harness_settings
        monkeypatch.setattr(harness_settings, "HarnessSettingsStore",
                            lambda root: NS(snapshot=lambda: {"settings": settings}))
    resolver = NS(configured_model_routes=_rows, route_statuses=_statuses, cli_routes=gateway)
    return NS(agent_graph=NS(snapshot=lambda: NS(capsules=list(capsules))), harness=NS(runtime=RUNTIME),
              model_route_execution_resolver=resolver, comfy_supervisors=NS(installed=lambda: comfy))


def _start(tmp_path, fabric, arguments, calls=None, **values):
    authority = _Authority()
    authority.fabric = fabric
    calls = [] if calls is None else calls
    return calls, _run(tmp_path, calls, authority=authority, arguments=arguments, discovery=PICTURES, **values)


def _worker_create(calls):
    creates = [c for c in calls if c.get('action') == 'create']
    return creates[1]


def _refused(tmp_path, fabric, arguments):
    calls = []
    with pytest.raises(MediatedToolExecutionError) as refused:
        _start(tmp_path, fabric, arguments, calls)
    assert calls == []  # Nothing made: no capture, no agent.
    return json.dumps(refused.value.failure_detail)


# A ---------------------------------------------------------------------------------------------------------------
def test_a_picture_step_with_the_default_unmarked_goes_to_a_marked_route(tmp_path, monkeypatch, python_here):
    monkeypatch.setenv(spread.SPREAD_ENV, '0')  # The spread off: a new worker would take the role's default.
    fabric = _fabric(tmp_path, monkeypatch)  # Default worker: Codex, not marked (its jobs lack AR's tools).
    assert spread.route_for_new_agent(fabric, {'capsule_id': 'x', 'capsule_kind': 'worker'}) is None
    calls, (_, _, outcome) = _start(tmp_path, fabric, PICTURE_ARGS)
    assert outcome.result['status'] == 'started', outcome.result
    assert _worker_create(calls)['model_route_ref'] == REF + 'claude-main'


def test_the_real_spread_chooses_among_the_marked_and_a_retry_keeps_its_route(tmp_path, monkeypatch, python_here):
    # Codex given AR's tools: two marked routes (codex-ar is on AR's own tools, grok not given them).
    worker = spread.route_for_new_agent
    given = NS(capsule_id='old', capsule_kind='worker', created_at_ns=50, model_route_ref=REF + 'claude-main',
               parent_capsule_id='p')
    fabric = _fabric(tmp_path, monkeypatch, codex=True, capsules=[given])
    marked, _ = cli_job_fabric.picture_routes(fabric)
    assert marked == {REF + 'claude-main', REF + 'codex-main'}
    calls, (_, _, outcome) = _start(tmp_path, fabric, PICTURE_ARGS)
    assert _worker_create(calls)['model_route_ref'] == REF + 'codex-main'  # The one given out least recently.
    made = NS(capsule_id=PICTURE_ARGS['project'] + '-worker', capsule_kind='worker', created_at_ns=60,
              model_route_ref=REF + 'codex-main', parent_capsule_id=PICTURE_ARGS['project'] + '-owner')
    fabric.agent_graph = NS(snapshot=lambda: NS(capsules=[given, made]))
    assert worker(fabric, {'capsule_id': made.capsule_id, 'capsule_kind': 'worker'},
                  among=frozenset(marked)) == REF + 'codex-main'  # A replay keeps its own: the same create again.


@pytest.mark.parametrize('case,words', [
    ('no_comfy', 'No route can make pictures now: ComfyUI is not installed.'),
    ('all_ar_tools', "model-route:cli/claude-main: its worker steps do not use its CLI's own tools (Settings)"),
])
def test_none_marked_is_refused_before_anything_is_made(tmp_path, monkeypatch, python_here, case, words):
    fabric = _fabric(tmp_path, monkeypatch, comfy=case != 'no_comfy',
                     modes={rid: 'ar' for rid in IDS} if case == 'all_ar_tools' else None)
    detail = _refused(tmp_path, fabric, PICTURE_ARGS)
    assert words in detail and 'worker_images' in detail
    if case == 'all_ar_tools':  # Each route's own reason, from the mark's own facts.
        assert "model-route:cli/codex-main: its CLI's jobs do not get AR's tools (Settings)" in detail


def test_a_named_unmarked_route_is_refused_and_a_named_marked_one_kept(tmp_path, monkeypatch, python_here):
    fabric = _fabric(tmp_path, monkeypatch)
    detail = _refused(tmp_path, fabric, {**PICTURE_ARGS, 'worker_route': REF + 'codex-main'})
    assert ("The route model-route:cli/codex-main can't make pictures: its CLI's jobs do not get AR's tools "
            "(Settings). Routes that can: model-route:cli/claude-main.") in detail
    (tmp_path / 'named').mkdir()
    calls, (_, _, outcome) = _start(tmp_path / 'named', fabric, {**PICTURE_ARGS, 'worker_route': REF + 'claude-main'})
    assert outcome.result['status'] == 'started' and _worker_create(calls)['model_route_ref'] == REF + 'claude-main'


def test_a_text_only_change_is_left_as_it_is(tmp_path, monkeypatch, python_here):
    fabric = _fabric(tmp_path, monkeypatch, comfy=False)  # Nothing marked: a text change does not care.
    asked = []
    monkeypatch.setattr(cli_job_fabric, 'picture_routes', lambda *a, **k: asked.append(a) or (frozenset(), ()))
    monkeypatch.setattr(spread, 'route_for_new_agent', lambda *a, **k: asked.append(a))
    text = {k: v for k, v in ARGS.items() if k != 'worker_route'}
    for arguments, route in ((ARGS, ARGS['worker_route']), (text, None)):
        (tmp_path / str(route is None)).mkdir()
        calls, (_, _, outcome) = _start(tmp_path / str(route is None), fabric, arguments)
        assert outcome.result['status'] == 'started'
        assert _worker_create(calls).get('model_route_ref') == route  # As asked; none: the create's spread, as today.
    assert asked == []


def test_the_spread_without_among_is_unchanged(monkeypatch):
    """A text-only agent's choice (among None) is the same answer and the same facts as without the argument."""
    for capsules in ([], [NS(capsule_id='a', capsule_kind='worker', created_at_ns=9, model_route_ref=None,
                             parent_capsule_id='o')]):
        values = dict(role='worker', routes=_rows(), statuses=_statuses(), capsules=capsules, runtime=RUNTIME)
        plain, given = {}, {}
        assert spread.choose(**values, facts=plain) == spread.choose(**values, facts=given, among=None)
        assert plain == given


# B ---------------------------------------------------------------------------------------------------------------
def test_a_picture_step_on_an_unmarked_route_is_refused_at_its_start_nothing_sent(tmp_path, monkeypatch):
    env, result, rows = _picture_task(tmp_path, monkeypatch, PNG, read_picture=True, marked=False)
    assert result['status'] != 'accepted'
    assert env.worker.requests == []  # Nothing was sent to the worker's route.
    from agent_rocko.model_harness_runtime import operation_stream_id
    # planfix1's policy leaves recovery no budget here, so the refusal ends the run; its record is the step's call.
    spec = next(w for w in env.controller._journal('pictured').snapshot()['config']['original_workloads']
                if w['role'] == 'worker')
    worker = next(c for c in env.fabric.agent_graph.snapshot().capsules if c.capsule_id == spec['capsule_id'])
    failed = [event.payload for entry in result["rounds"] for event in env.fabric.harness.runtime.store.read_correlation(
        operation_stream_id(worker.session, entry["operation_id"]), f"recursive-model/{spec['workload_id']}/1")
        if event.event_type == "recursive.model.failed"]
    assert failed and failed[0]["error_code"] == cli_job_fabric.PICTURE_ROUTE_CODE, failed
    words = "The route model-route:worker can't make pictures: it is a local route with no kept tools check saying it takes tool calls."
    row, = [r for r in rows if r["event_type"] == "orchestrator.step.picture_route_refused"]
    assert words in row["message"] and row["details"]["code"] == cli_job_fabric.PICTURE_ROUTE_CODE
    assert (row["details"]["provider_id"], row["details"]["model"]) == ("fixture.worker", "worker-model")
    assert cli_job_fabric.PICTURE_ROUTE_CODE in RECOVERABLE_ROUTE_CODES  # Recovery moves it as any route refusal.


def test_a_picture_step_on_a_marked_route_runs(tmp_path, monkeypatch):
    env, result, rows = _picture_task(tmp_path, monkeypatch, PNG, read_picture=True, marked=True)
    assert result['status'] == 'accepted', result.get('reason', result)
    assert env.worker.requests  # The worker ran.


def test_a_reviewer_s_named_route_is_not_given_to_the_picture_worker(tmp_path, monkeypatch, python_here):
    fabric = _fabric(tmp_path, monkeypatch)  # Only claude-main is marked.
    detail = _refused(tmp_path, fabric, {**PICTURE_ARGS, 'reviewer_routes': [REF + 'claude-main']})
    assert ('each of them is named as a reviewer here (model-route:cli/claude-main). Name another reviewer, or '
            'leave the picture out.') in detail

from .test_planfix1_worker_images import GRANT as GRANT_PICTURE  # noqa: E402
SCOPES = ["pyproject.toml", PICTURE]


# Fix round (Codex, 4 findings) ------------------------------------------------------------------------------------
from dataclasses import replace as _replace  # noqa: E402


def _row(ref, adapter, *, marked):
    """A configured row the real mediated mark judges: remote and a worker (marked), or a DeepSeek row without its
    reasoning setting (the rule cannot judge it: not marked)."""
    route = adapter.route
    return {'route_ref': ref, 'provider_id': route.provider_id if marked else 'deepseek', 'model': route.model,
            'privacy': 'remote_allowed', 'transport': 'portable_cli', 'supported_roles': ['worker', 'reviewer'],
            'capacity': 1, 'context_tokens': 131072}


def _task(tmp_path, monkeypatch, *, options, scopes, rows=None, rounds=0, worker_marked=False, extra=()):
    """planfix1's picture task with the rows, the recovery rounds and extra routes (ref, adapter) chosen here."""
    from . import test_planfix1_worker_images as pf
    from .test_task_workspace_authorization import setup_task
    from .test_workflow_failure_recovery import _policy
    env = setup_task(tmp_path, monkeypatch, options=options)
    (env.root / "images").mkdir()
    (env.root / PICTURE).write_bytes(PNG)
    pf._reviewer(env, env.reviewer, read_picture=PICTURE in scopes)
    pf._mark_worker(env, marked=worker_marked)
    resolver = env.fabric.model_route_execution_resolver
    for ref, adapter in extra:
        resolver.executors[ref] = adapter
    if rows is not None:
        listed = [*resolver.configured_model_routes(), *rows]
        resolver.configured_model_routes = lambda: listed
        resolver.route_statuses = lambda: [
            {'route_ref': row['route_ref'], 'provider_id': row['provider_id'], 'published': True,
             'active_health': None, 'queueing_enabled': True, 'queued_invocation_count': 0,
             'available_capacity': 1, 'context_tokens': 131072} for row in listed]
    rows_seen = []
    emit = env.fabric.operation_log.emit
    monkeypatch.setattr(env.fabric.operation_log, "emit", lambda **row: rows_seen.append(row) or emit(**row))
    original = env.controller._journal("workspace-task").snapshot()["config"]
    env.controller.create(workflow_id="pictured", owner_capsule_id="owner",
        workloads=original["original_workloads"],
        policy={"max_workers": 1, "max_repair_rounds": rounds, "file_scopes": {"edit": list(scopes)},
                "failure_recovery": _policy(privacy="remote_allowed")},
        command_id="create-pictured", _continuation={"origin": original["original_request"]["origin"]})
    return env, env.controller.run(workflow_id="pictured", run_id="run-pictured"), rows_seen


def _other(provider, model):
    from .test_task_workspace_authorization import Adapter
    adapter = Adapter('worker')
    adapter.route = _replace(adapter.route, provider_id=provider, model=model)
    return adapter


def _decisions(result):
    return [row for entry in result["rounds"] for row in entry.get("recovery", {}).get("decisions", [])]


def test_fr1_a_login_sharing_provider_and_model_with_a_marked_one_is_still_refused(tmp_path, monkeypatch):
    """(1) The step's own route reference is matched exactly: a marked twin (same provider and model, another
    route) does not let a picture step through on the unmarked one."""
    from .test_task_workspace_authorization import Adapter
    twin = {**_row('model-route:twin', Adapter('worker'), marked=True), 'supported_roles': ['worker']}
    env, result, rows = _task(tmp_path, monkeypatch, options=GRANT_PICTURE, scopes=SCOPES, rows=[twin])
    assert 'model-route:twin' in cli_job_fabric.picture_routes(env.fabric)[0]
    assert result['status'] != 'accepted' and env.worker.requests == []
    row, = [r for r in rows if r["event_type"] == "orchestrator.step.picture_route_refused"]
    assert row["details"]["route_ref"] == "model-route:worker" and row["durable"] is True


def test_fr2_recovery_moves_a_picture_step_only_to_a_marked_route(tmp_path, monkeypatch):
    unmarked, marked = _other('fixture.fourth', 'fourth-model'), _other('fixture.third', 'third-model')
    env, result, _rows = _task(
        tmp_path, monkeypatch, options=GRANT_PICTURE, scopes=SCOPES, rounds=2,
        rows=[_row('model-route:fourth', unmarked, marked=False), _row('model-route:third', marked, marked=True)],
        extra=[('model-route:fourth', unmarked), ('model-route:third', marked)])
    decisions = _decisions(result)
    assert decisions and decisions[0]['code'] == cli_job_fabric.PICTURE_ROUTE_CODE, (result.get('reason'), decisions)
    assert decisions[0].get('to_route_ref') == 'model-route:third', decisions
    assert unmarked.requests == [] and marked.requests  # The unmarked route was never tried; the marked one ran.


def test_fr2_with_no_route_marked_the_refusal_stands_and_nothing_is_tried(tmp_path, monkeypatch):
    unmarked = _other('fixture.fourth', 'fourth-model')
    env, result, _rows = _task(tmp_path, monkeypatch, options=GRANT_PICTURE, scopes=SCOPES, rounds=2,
                               rows=[_row('model-route:fourth', unmarked, marked=False)],
                               extra=[('model-route:fourth', unmarked)])
    assert result['status'] != 'accepted' and _decisions(result) == []
    assert unmarked.requests == [] and env.worker.requests == []


def test_fr2_validate_plan_refuses_a_picture_move_to_a_route_no_longer_marked(tmp_path, monkeypatch):
    from .test_task_workspace_authorization import setup_task
    from . import test_planfix1_worker_images as pf
    env = setup_task(tmp_path, monkeypatch, options=GRANT_PICTURE)
    pf._mark_worker(env, marked=True)  # model-route:worker marked; model-route:reviewer not configured: not marked.
    spec = next(item for item in env.controller._journal("workspace-task").snapshot()["config"]["original_workloads"]
                if item["role"] == "worker")
    recovery = env.controller.failure_recovery

    def check(ref):
        decision = {'workload_id': spec['workload_id'], 'from_capsule_id': spec['capsule_id'],
                    'to_capsule_id': spec['capsule_id'], 'code': cli_job_fabric.PICTURE_ROUTE_CODE,
                    'action': 'fallback', 'to_route_ref': ref}
        entry = {'round_index': 1, 'context': {'original_workloads': [{**spec, 'model_route_ref': ref}]},
                 'recovery': {'decisions': [decision]}}
        recovery.validate_plan({'original_workloads': [spec], 'policy': {}}, entry, [entry])
    check('model-route:worker')  # Marked now: accepted.
    with pytest.raises(ValueError, match='recovery_picture_route_not_marked'):
        check('model-route:reviewer')


def test_fr3_a_replay_keeps_its_create_even_when_no_route_is_marked_now(tmp_path, monkeypatch, python_here):
    project = PICTURE_ARGS['project']
    for saved, named, expected in ((REF + 'claude-main', None, REF + 'claude-main'), (None, None, None),
                                   (None, REF + 'grok-main', REF + 'grok-main')):
        made = NS(capsule_id=project + '-worker', capsule_kind='worker', created_at_ns=60, model_route_ref=saved,
                  parent_capsule_id=project + '-owner')
        fabric = _fabric(tmp_path, monkeypatch, comfy=False, capsules=[made])  # Nothing is marked now.
        folder = tmp_path / str(len(list(tmp_path.iterdir())))
        folder.mkdir()
        arguments = {**PICTURE_ARGS, **({'worker_route': named} if named else {})}
        calls, (_, _, outcome) = _start(folder, fabric, arguments)
        assert outcome.result['status'] == 'started', outcome.result
        assert _worker_create(calls).get('model_route_ref') == expected


def _tool_names(adapter):
    return {tool.name for tool in adapter.requests[0].tools}


@pytest.mark.parametrize('marked', [True, False])
def test_fr4_an_unmarked_route_is_never_offered_ar_s_picture_tools(tmp_path, monkeypatch, marked):
    """(4) A grant that names no picture (here pyproject.toml only) runs on either route; only a marked route's
    catalog holds the picture tools. Before the fix every write grant was offered them, marked or not."""
    from .test_task_workspace_authorization import OPTIONS
    env, result, _rows = _task(tmp_path, monkeypatch, options=OPTIONS, scopes=['pyproject.toml'],
                               worker_marked=marked)
    names = _tool_names(env.worker)
    assert any('file' in name for name in names), sorted(names)
    assert any('image_generate' in name for name in names) is marked, sorted(names)


def test_choose_among_gives_a_marked_route_that_would_queue_when_none_is_free(monkeypatch):
    """The "would queue" place inside choose(among): both marked routes busy, the first by the same order."""
    statuses = [{**row, 'available_capacity': 0, 'queued_invocation_count': 1} for row in _statuses()]
    among = frozenset({REF + 'claude-main', REF + 'grok-main'})
    facts = {}
    chosen = spread.choose(role='worker', routes=_rows(), statuses=statuses, capsules=[], runtime=RUNTIME,
                           facts=facts, among=among)
    assert chosen in among and facts['rule'] == 'picture_route_would_queue', facts


@pytest.mark.parametrize("comfy", [None, NS(installed=lambda: False), NS(installed=lambda: True)])
def test_fr4_a_cli_job_gets_ar_s_picture_tools_only_with_comfyui(monkeypatch, python_here, comfy):
    """(4) A CLI job's tool server holds only the two picture tools; without ComfyUI the route has no mark, so the
    job is given no server (its run row says no_comfyui). With ComfyUI the next check (the hooks) is reached."""
    monkeypatch.setattr(cli_job_fabric, "job_tool_hooks", lambda *args: None)
    monkeypatch.setattr(cli_job_fabric, "_missing_hook", lambda *args: "binding")
    given = cli_job_fabric.job_tools_given(NS(comfy_supervisors=comfy), "claude-sdk", "w1", object())
    assert given == ((None, "no_hooks:binding") if comfy is not None and comfy.installed() else (None, "no_comfyui"))


@pytest.mark.parametrize('privacy,marked', [('remote_allowed', True), ('local_only', False)])
def test_auditor_the_default_worker_route_is_a_configured_row_with_its_own_mark(privacy, marked):
    """Auditor's default-route point: a worker with no saved route runs on the harness's fixed worker, and the real
    resolver lists that participant as the configured row "model-route:worker" (model_route_execution :244-253), which
    the marks judge as any other row. So the exact ref B and the catalog use for a default worker is a real marked
    (or unmarked) ref, not a gap; a marked default is let through, an unmarked one refused."""
    from agent_rocko.model_provider import ModelRoute
    from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
    route = ModelRoute('fixture.worker', 'http://127.0.0.1:18001/v1', 'worker-model', privacy=privacy)
    harness = NS(runtime=NS(worker=NS(route=route, execute=lambda *a, **k: None), reviewer=None), worker_capacity=1)
    resolver = ProductionModelRouteExecutionResolver(harness, None)
    fabric = NS(model_route_execution_resolver=resolver, comfy_supervisors=NS(installed=lambda: True))
    assert 'model-route:worker' in {row['route_ref'] for row in resolver.configured_model_routes()}
    assert ('model-route:worker' in cli_job_fabric.picture_routes(fabric)[0]) is marked
    task = {'options': {'editable_paths': [PICTURE]}}
    assert (cli_job_fabric.picture_step_refusal(fabric, task, 'model-route:worker') is None) is marked
    left = cli_job_fabric.picture_tools_left_out(fabric, task, 'model-route:worker', frozenset())
    assert (left == frozenset()) is marked


@pytest.mark.parametrize('codex_tools', [False, True])
def test_auditor_a_cli_login_default_worker_is_judged_by_that_login_s_cli_rule(tmp_path, monkeypatch, python_here,
                                                                               codex_tools):
    """Try 62 (auditor): the role default is a Codex CLI login. Its fixed row "model-route:worker" is remote, takes
    worker steps and passes AR's tool rule, so the mediated rule alone would mark it. It is judged as the step runs it
    (_published_cli_route: the first published CLI row of its provider, codex-main): Codex jobs without AR's tools ->
    not marked, with codex-main's reason, B refuses and the catalog leaves the picture tools out; with them and the
    worker's own tools -> marked, as codex-main is. Real resolver, real gateway rows (planfix1's stand-in)."""
    from agent_rocko.model_provider import ModelRoute
    from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
    base = _fabric(tmp_path, monkeypatch, codex=codex_tools)
    route = ModelRoute(CODEX, 'http://127.0.0.1:18001/v1', 'm', privacy='remote_allowed')
    harness = NS(runtime=NS(worker=NS(route=route, execute=lambda *a, **k: None), reviewer=None), worker_capacity=1)
    resolver = ProductionModelRouteExecutionResolver(harness, None)
    gateway = base.model_route_execution_resolver.cli_routes  # Its rows as the real gateway's carry provider_id:
    resolver.cli_routes = NS(root=gateway.root, snapshot=gateway.snapshot, configured_model_routes=_rows)
    fabric = NS(model_route_execution_resolver=resolver, comfy_supervisors=NS(installed=lambda: True))
    assert 'model-route:worker' in {row['route_ref'] for row in resolver.configured_model_routes()}
    assert 'model-route:worker' in cli_job_fabric.mediated_image_routes(resolver.configured_model_routes(),
                                                                        fabric.comfy_supervisors)
    why = {}
    marked, _listed = cli_job_fabric.picture_routes(fabric, why)
    assert (REF + 'codex-main' in marked) is codex_tools
    assert ('model-route:worker' in marked) is codex_tools, why
    task = {'options': {'editable_paths': [PICTURE]}}
    words = cli_job_fabric.picture_step_refusal(fabric, task, 'model-route:worker')
    left = cli_job_fabric.picture_tools_left_out(fabric, task, 'model-route:worker', frozenset())
    if codex_tools:
        assert words is None and left == frozenset()
    else:
        assert why['routes']['model-route:worker'] == why['routes'][REF + 'codex-main']
        assert cli_job_fabric.PICTURE_REASONS[why['routes'][REF + 'codex-main']] in words
        assert 'application.workspaces.image_generate' in left


@pytest.mark.parametrize('codex_tools', [False, True])
def test_auditor_the_routes_list_judges_a_cli_login_default_as_a_and_b_do(tmp_path, monkeypatch, python_here,
                                                                          codex_tools):
    """The routes list the lead reads (application.models.fleet routes), wired as cli.py wires it: its worker_images
    for the fixed "model-route:worker" row whose participant is a Codex login follow that login's CLI rule, the same
    judgement picture_routes gives A and B (cli_job_fabric.judged_picture_routes). The mediated rule alone marks it."""
    from agent_rocko import cli
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
    from agent_rocko.component_application_services import build_component_application_service_bindings
    from agent_rocko.optional_components import OptionalComponentStateAuthority
    from .test_component_application_services import _catalog
    base = _fabric(tmp_path, monkeypatch, codex=codex_tools)
    gateway = base.model_route_execution_resolver.cli_routes
    gateway = NS(root=gateway.root, snapshot=gateway.snapshot, configured_model_routes=_rows)
    fixed = {'route_ref': 'model-route:worker', 'provider_id': CODEX, 'model': 'm', 'privacy': 'remote_allowed',
             'transport': 'CodexCliModelAdapter', 'supported_roles': ['worker', 'reviewer'], 'capacity': 1,
             'context_tokens': 131072}
    rows = [fixed, *_rows()]
    comfy = NS(installed=lambda: True)
    assert 'model-route:worker' in cli_job_fabric.mediated_image_routes(rows, comfy)  # What the list said before.
    resolver = NS(configured_model_routes=lambda: rows, route_statuses=lambda: [])
    binding = {item.capability_id: item for item in build_component_application_service_bindings(
        OptionalComponentStateAuthority(tmp_path / "state", catalog=_catalog()), model_route_resolver=resolver,
        image_worker_routes=lambda: cli._image_worker_routes(gateway, comfy),
        mediated_image_routes=lambda listed: cli._mediated_image_routes(listed, comfy, gateway),
        worker_comfy_starts=lambda: False)}["models.fleet"]
    context = ApplicationServiceContext("markfix1", ApplicationPrincipal.internal("capsule/rocko", ("models:read",)))
    view = binding.handler(context, {"action": "routes"})
    listed = {row["route_ref"] for row in view["routes"] if row.get("worker_images")}
    fabric = NS(model_route_execution_resolver=NS(configured_model_routes=lambda: rows, cli_routes=gateway),
                comfy_supervisors=comfy)
    assert listed == set(cli_job_fabric.picture_routes(fabric)[0])  # The list and A/B agree, route by route.
    assert ('model-route:worker' in listed) is codex_tools and (REF + 'codex-main' in listed) is codex_tools
