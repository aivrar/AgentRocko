"""Source349a: a tool the person's latest message names stays on a Full auto chat's tool page (context version 43),
after the saved preferences and never in their place; and Full auto may restart AR (execution policy 81).

The page tests run AR's real tool loop and catalog with a scripted model. The last page test drives a stand-in model
server as a real child process through a whole chat turn over AR's real HTTP adapter (loopback only). The restart
authorization tests run AR's real grant and authorization on a real workflow, as the `apply` tests do. Stand-ins only:
no network beyond 127.0.0.1, no login or key file of any kind is opened."""
import hashlib
import json
import subprocess
import sys
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko import mediated_model_tools, model_request_context
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_context_rollover import CURRENT_CONTEXT_VERSION, POLICY_EVENT, media_type, \
    projection_version
from agent_rocko.mediated_context_tools import context_read_definitions
from agent_rocko.model_provider import ModelMessage, ModelRequest, ModelRoute, OpenAICompatibleModelAdapter
from agent_rocko.task_execution_authorization import _context_text, _POLICY_VERSION

from .test_chat_tool_preferences import compose
from .test_compact_tool_discovery import catalog
from .test_mediated_tool_execution import _environment
from .test_ordered_chat_tool_preferences import PLANNING, setup
from .test_orchestration_workflow_runtime import _clear
from .test_task_execution_authorization import task, grant, invocation, PROMPT, USER  # noqa: F401
from .test_workflow_task_requirements import create_from_user
from agent_rocko.mediated_tool_builtin import tool_discovery_version_for_binding

RESTART_ID = 'application.self_build.application_restart'
RESTART = RESTART_ID.replace('.', '_')  # The name the model sees.
SAID = 'Restart Agent Rocko now.'  # The 15:28 Full auto chat's own words.
MANY = 'Restart Agent Rocko, then check the comfy workflows, the tts voices, the vme timeline and the canvases.'
CAP = 'Restart, check the timeline, save agent profiles and share agent with the person.'
FULL_AUTO = dict(preferred_tool_ids=PLANNING, ordered_tool_preferences=True, context_sized_tool_preferences=True,
                 recent_schema_page_bytes=32768, schema_lookup_choices=True)
# The v42 page for SAID, computed by the code before this change (base mediated_model_tools.py 8b1f7983...).
V42_PAGE_SHA256 = 'f5ef8c4ef30203d29c7da17c4f5ba776a2472dcfd7d394a4547abf441837a31b'
# sw26: a saved v42 run is bound to the policy of its time; its catalog is discovery 123's (policy 2.148.0), whose
# tool.catalog_page and tool.schema words are the ones its page was hashed with.
SAVED_DISCOVERY = 123


def _page(tmp_path, prompt, version, context=131072, registry=None):
    runner, provider, request = setup(tmp_path, prompt=prompt, context=context, registry=registry)
    definitions, _, visibility = runner._turn_catalog(request, request.messages, set(), context_version=version,
                                                      **FULL_AUTO)
    return runner, request, definitions, visibility


def _digest(definitions):
    return hashlib.sha256(json.dumps([d.as_dict() for d in definitions], sort_keys=True,
                                     separators=(',', ':')).encode()).hexdigest()


def _capture(runner):
    """The operation log's rows of this runner (the page-facts row goes there)."""
    logged = []
    runner.debug_log = SimpleNamespace(emit=lambda **row: logged.append(row))
    return logged


def _planning(names):
    return {x.replace('.', '_') for x in PLANNING} & set(names)


def test_version_43_is_current_and_reads_as_42_did():
    assert CURRENT_CONTEXT_VERSION >= 43 and media_type(43).endswith('.v43+json')  # ctxfit1 added v44
    assert media_type(42).endswith('.v42+json') and projection_version({'context_version': 43}) == 43
    definitions = context_read_definitions()
    assert definitions[43] is definitions[42], 'the archive reader is unchanged'


def test_full_auto_planning_page_shows_the_restart_tool_the_message_names(tmp_path):
    runner, provider, request = setup(tmp_path, prompt=SAID)
    logged = _capture(runner)
    runner.run(request)
    names = {t.name for t in provider.requests[0].tools}
    assert RESTART in names, 'the tool the person named is on the page'
    assert _planning(names) == {x.replace('.', '_') for x in PLANNING}, 'all 7 planning tools are still there'
    marker = next(e for e in runner._events(request.request_id) if e.event_type == POLICY_EVENT)
    assert marker.payload['context_version'] == CURRENT_CONTEXT_VERSION and marker.payload['context_sized_tool_preferences'] == 1
    row = next(r for r in logged if r['event_type'] == 'harness.model_tools.catalog.selected')
    assert RESTART_ID in row['details']['named_tool_ids']
    assert row['details']['named_tool_ids'] == runner.last_tool_visibility['named_tool_ids']
    assert set(runner.last_tool_visibility['named_tool_ids']) <= set(runner.last_tool_visibility['advertised_tool_ids'])


def test_a_saved_v42_run_gets_the_old_page_byte_for_byte(tmp_path):
    _, _, old, visibility = _page(tmp_path / 'old', SAID, 42, registry=catalog(SAVED_DISCOVERY))
    assert _digest(old) == V42_PAGE_SHA256
    assert RESTART not in {d.name for d in old} and 'named_tool_ids' not in visibility
    _, _, new, visibility = _page(tmp_path / 'new', SAID, 43)
    assert RESTART_ID in visibility['named_tool_ids']
    assert {d.name for d in new} - {d.name for d in old} == {x.replace('.', '_') for x in visibility['named_tool_ids']}
    assert {d.name for d in old} <= {d.name for d in new}, 'v43 only adds the named tools here'


def test_a_saved_v42_run_keeps_its_version_through_the_real_loop(tmp_path, monkeypatch):
    # Pin host wall-clock day so the trailing "UTC date at this step: YYYY-MM-DD" stays deterministic across UTC midnights.
    monkeypatch.setattr(time, "time_ns", lambda: 1_797_163_200_000_000_000)
    policy = replace(default_harness_routing_policy(), version="2.148.0")
    runner, provider, request = setup(tmp_path, prompt=SAID, registry=catalog(SAVED_DISCOVERY), policy=policy)
    assert tool_discovery_version_for_binding(runner.routing_binding) == SAVED_DISCOVERY

    def interrupt(*args, **kwargs):
        raise InterruptedError("saved before dispatch")

    with monkeypatch.context() as saving:
        saving.setattr(mediated_model_tools, "CURRENT_CONTEXT_VERSION", 42)
        saving.setattr(runner, "_load_task_budget", interrupt)
        with pytest.raises(InterruptedError, match="saved before dispatch"):
            runner.run(request)
    assert not provider.requests
    runner.run(request)
    marker = next(e for e in runner._events(request.request_id) if e.event_type == POLICY_EVENT)
    assert marker.payload['context_version'] == 42
    sent = provider.requests[0]
    assert _digest(sent.tools) == V42_PAGE_SHA256
    # Full provider request measured with the original policy and discovery 123.
    wire = model_request_context.encode_http_model_request(provider.route, sent)
    assert hashlib.sha256(wire).hexdigest() == "350822891c39fff0424ebcfb525a94f8388d621a56234304990d0b630edfc229"
    assert 'named_tool_ids' not in runner.last_tool_visibility


def test_at_most_four_named_tools_best_score_first(tmp_path):
    runner, request, definitions, visibility = _page(tmp_path, CAP, 43)
    rows, _, forced = runner._catalog_rows(request.messages, set(), context_read=False, context_version=43)
    terms = runner._selection_terms(request.messages)
    exact = {term.rstrip('.') for term in terms}
    labels = [f'{row[0].tool_id} {row[1].name}'.casefold() for row in rows]
    specific = [term for term in terms if sum(term in label for label in labels) <= 4]

    def value(row):
        name, description = f'{row[0].tool_id} {row[1].name}'.casefold(), row[1].description.casefold()
        return sum(8 if term in name else 2 if term in description else 0 for term in terms)

    named = [row for row in rows if row[0].tool_id not in forced and row[0].tool_id not in PLANNING
             and not ({row[0].tool_id.casefold(), row[1].name.casefold()} & exact)
             and any(term in f'{row[0].tool_id} {row[1].name}'.casefold() for term in specific)]
    assert len(named) > 4, 'the message names more tools than the cap'
    best = sorted(named, key=lambda row: (-value(row), row[0].provider_name))[:4]
    shown = set(visibility['named_tool_ids'])
    assert shown and shown <= {row[0].tool_id for row in best}, 'only the 4 best are named'
    room = visibility['preferred_schema_target_bytes'] - visibility['schema_bytes']
    for row in best:  # One of the best that is not shown did not fit the room the preferences left.
        if row[0].tool_id not in shown:
            assert runner._definition_bytes(row[1]) > room, row[0].tool_id
    assert _planning(d.name for d in definitions) == {x.replace('.', '_') for x in PLANNING}


@pytest.mark.parametrize('context', [32768, 65536, 131072])
@pytest.mark.parametrize('prompt', [SAID, MANY])
def test_a_named_tool_never_pushes_a_preferred_tool_off_the_page(tmp_path, context, prompt):
    _, _, old, _ = _page(tmp_path / 'old', prompt, 42, context)
    _, _, new, visibility = _page(tmp_path / 'new', prompt, 43, context)
    assert _planning(d.name for d in new) >= _planning(d.name for d in old)
    assert len(visibility['named_tool_ids']) <= 4


def test_without_a_named_tool_the_page_is_the_old_one(tmp_path):
    prompt = 'Please proceed.'  # Names no tool of this catalog.
    _, _, old, _ = _page(tmp_path / 'old', prompt, 42)
    _, _, new, visibility = _page(tmp_path / 'new', prompt, 43)
    assert visibility['named_tool_ids'] == []
    assert _digest(old) == _digest(new)


# --- A real child process through a whole chat turn ----------------------------------------------------------------

STAND_IN = r'''
import json, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
out = sys.argv[1]
usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        return

    def do_POST(self):
        sent = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        with open(out, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"path": self.path, "stream": bool(sent.get("stream")),
                                     "tools": [t["function"]["name"] for t in sent.get("tools", [])]}) + "\n")
        if sent.get("stream"):
            chunk = {"model": "m", "choices": [{"delta": {"content": "Asked for the restart."}, "finish_reason": "stop"}],
                     "usage": usage}
            body, kind = b"data: " + json.dumps(chunk).encode() + b"\n\ndata: [DONE]\n\n", "text/event-stream"
        else:
            whole = {"model": "m", "choices": [{"message": {"role": "assistant", "content": "Asked for the restart."},
                                                "finish_reason": "stop"}], "usage": usage}
            body, kind = json.dumps(whole).encode(), "application/json"
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
print(server.server_address[1], flush=True)
server.serve_forever()
'''


def test_a_real_child_model_server_receives_the_named_tool_beside_the_planning_tools(tmp_path, monkeypatch):
    monkeypatch.setattr(model_request_context, '_NO_STREAM', set())
    monkeypatch.setattr(model_request_context, '_STREAMS_PROVEN', set())
    script, seen = tmp_path / 'stand_in_model.py', tmp_path / 'seen.jsonl'
    script.write_text(STAND_IN, encoding='utf-8')
    child = subprocess.Popen([sys.executable, '-I', str(script), str(seen)], stdout=subprocess.PIPE, text=True)
    try:
        port = int(child.stdout.readline())
        route = ModelRoute(provider_id='local.openai-compatible', endpoint=f'http://127.0.0.1:{port}/v1',
                           model='qualified-model', privacy='local_only')
        env = _environment(tmp_path / 'env')
        env = replace(env, binding=default_harness_routing_policy().bind('chat', route, core_system_prompt='Core'))
        provider = OpenAICompatibleModelAdapter(route, context_tokens=131072, timeout_seconds=60)
        runner = compose(env, provider, catalog(tool_discovery_version_for_binding(env.binding)),
                         lambda: PLANNING).runner
        logged = _capture(runner)
        request = ModelRequest('named-real', (ModelMessage('user', SAID),), max_output_tokens=4096, stream=False)
        result = runner.run(request)
    finally:
        child.terminate()
        child.wait(timeout=10)
    calls = [json.loads(line) for line in seen.read_text(encoding='utf-8').splitlines()]
    assert calls and calls[0]['path'] == '/v1/chat/completions'
    assert RESTART in calls[0]['tools'], 'the child received the named tool'
    assert _planning(calls[0]['tools']) == {x.replace('.', '_') for x in PLANNING}
    assert 'Asked for the restart.' in json.dumps(getattr(result, 'content', None) or str(result))
    row = next(r for r in logged if r['event_type'] == 'harness.model_tools.catalog.selected')
    assert RESTART_ID in row['details']['named_tool_ids']


# --- Full auto may restart AR (execution policy 81) ----------------------------------------------------------------

def test_policy_83_is_current_and_the_full_auto_text_of_81_to_83_is_80s():
    assert _POLICY_VERSION >= 83  # fullread1: 82 own reads; Wave 9: 83 recover_workflow; text unchanged (84: Wave 15).
    for version in (81, 82, 83):
        for maximum in (1, 4, 128):
            assert _context_text(maximum, version) == _context_text(maximum, 80)
            assert (_context_text(maximum, version, public_research=True)
                    == _context_text(maximum, 80, public_research=True))
            assert (_context_text(maximum, version, switches=['never_asks'])
                    == _context_text(maximum, 80, switches=['never_asks']))


@pytest.mark.parametrize('version,mode,arguments,allowed', [
    (81, 'full_auto', {}, True),
    (81, 'full_auto', {'check': True}, True),
    (80, 'full_auto', {}, False),  # A saved policy 80 grant keeps its table: the card, as before.
    (81, 'approval_guided', {}, False),  # Ask before actions: the card, as now.
])
def test_full_auto_restarts_without_a_card_and_records_it_in_the_grant(task, monkeypatch, version, mode, arguments,  # noqa: F811
                                                                      allowed):
    scenario, runtime, authority = task
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', version)
    authority.grant(USER, capsule_id='rocko', request_id='requirements-user', prompt=PROMPT,
                    options={'mode': mode, 'max_effects': 2 if mode == 'full_auto' else 0})
    create_from_user(scenario, runtime, PROMPT)
    original, seen = scenario.worker.reply, []

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            call = invocation(scenario, document, 'restart', RESTART_ID)
            call.arguments = dict(arguments)
            approval = authority.authorize(call)
            seen.append(approval is not None and approval.task_grant is not None)
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    assert seen == [allowed]
    grants = authority.status(USER, capsule_id='rocko')['grants']
    assert grants[0]['effects_used'] == int(allowed), 'the grant records the restart it covered'
    _clear(scenario.broker)


@pytest.mark.parametrize('version,allowed', [(66, False), (80, True), (81, True)])
def test_apply_is_unchanged(task, monkeypatch, version, allowed):  # noqa: F811
    scenario, runtime, authority = task
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', version)
    grant(task)
    create_from_user(scenario, runtime, PROMPT)
    original, seen = scenario.worker.reply, []

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            call = invocation(scenario, document, 'apply', 'application.self_build.application_update')
            call.arguments = {'candidate_id': 'candidate-one', 'checkpoint_id': 'checkpoint-one'}
            seen.append(authority.authorize(call) is not None)
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    assert seen == [allowed]
    _clear(scenario.broker)


# --- Round 2: F1 (a tool ahead of the preferences is never named) and F2 (only specific words name a tool) ----------

def test_the_self_inspection_bootstrap_is_never_named_and_keeps_every_preference(tmp_path):
    prompt = 'Read your implementation and explain how it works.'  # "implementation" fits only a few tools.
    pages = {}
    for version in (42, 43):
        runner, provider, request = setup(tmp_path / str(version), prompt=prompt)
        definitions, _, seen = runner._turn_catalog(request, request.messages, set(), context_version=version,
                                                    initial_self_inspection=True, **FULL_AUTO)
        pages[version] = (definitions, seen)
    old, new = pages[42], pages[43]
    assert 'application.implementation.read' not in new[1]['named_tool_ids']
    assert _planning(d.name for d in new[0]) >= _planning(d.name for d in old[0]), 'every v42 preference is kept'
    assert ('application_implementation_read' in {d.name for d in new[0]}) == (
        'application_implementation_read' in {d.name for d in old[0]}), 'the bootstrap keeps its own place'
    # The same words on an ordinary turn do name it: only its place ahead of the preferences keeps it out.
    _, _, _, ordinary = _page(tmp_path / 'ordinary', prompt, 43)
    assert 'application.implementation.read' in ordinary['named_tool_ids']


def test_only_a_specific_word_names_a_tool(tmp_path):
    _, _, old, _ = _page(tmp_path / 'old', 'application file', 42)
    _, _, new, visibility = _page(tmp_path / 'new', 'application file', 43)
    assert visibility['named_tool_ids'] == [], '"application" and "file" fit too many tools to name any'
    assert _digest(new) == _digest(old)
    _, _, _, restart = _page(tmp_path / 'restart', 'restart', 43)
    assert restart['named_tool_ids'] == [RESTART_ID]
