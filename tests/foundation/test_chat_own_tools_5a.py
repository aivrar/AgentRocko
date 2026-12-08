"""Road line 5, step 5a: Rocko's chat turn on its CLI's own tools.

One real turn: own_tools_turn with AR's real job runner, the real job sandbox, line 4's real bridge, the new chat tool
server and AR's REAL mediated executor (stand-in application services). The CLI is a stand-in Claude as a real child: it
is started as AR starts the Claude worker, finds its tool python in --chat-tools, starts AR's bridge from inside the
sandbox, lists AR's tools, reads a schema (promotion), calls a tool, and tries to write its read-only project.
It cannot read a file beside its folder; on AR's own source it reads src and config only, and in source mode (state
under the source) it has no view.
Then the new branches only: the setting off, a turn outside Full auto (or revoked, or expired), no folder, a rerun, a
cut turn's closing note (at Stop or at the next turn), a CLI that fails after a call, a card settled as a refusal, a real refusal,
the call limit, a stop, an unknown tool, a failed job (to the backup), the turn folders, the worker's options and the
setting's validation."""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import chat_native_turn, chat_tool_server, claude_sdk_worker, cli_job_fabric
from agent_rocko import workspace_session_bindings
from agent_rocko.chat_native_turn import SETTING, first_page, own_tools_turn
from agent_rocko.chat_tool_server import NEEDS_CARD, STOPPED, ChatToolServer
from agent_rocko.cli_job_runner import JobSettings, job_command
from agent_rocko.harness_routing import ModelRoute
from agent_rocko.harness_settings import PERSON_ONLY_SETTINGS, defaults, normalize_settings
from agent_rocko.mediated_harness_composition import compose_mediated_harness_operation
from agent_rocko.mediated_model_tools import MediatedModelToolWorkload
from agent_rocko.model_provider import ModelExecutionCancelled, ModelMessage, ModelProviderError, ModelRequest
from .test_job_stop_keeps_work import POSIX, project_area  # noqa: F401
from .test_job_vouched_limit import SANDBOX
from .test_mediated_tool_execution import _environment, _ScriptedProvider
from .test_start_change import _chat_binding, _services
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.start_change import START_CHANGE_DISCOVERY

READ_TOOL = "application.workspaces.read"
READ_ARGS = {"payload": {"action": "files", "experiment_id": "proj-5a"}}

# A stand-in Claude, started as AR starts its worker: `<exe> -I <worker> --job ... --chat-tools <python>`.
CLAUDE = r'''#!{python} -I
import json, os, subprocess, sys
prompt = sys.stdin.read()
def out(**doc):
    print(json.dumps(doc), flush=True)
def crashed(*error):  # The stand-in's own fault is shown as its reply, so a test says what went wrong.
    import traceback
    out(type="job", event="result", text="CRASH " + "".join(traceback.format_exception(*error))[-4000:])
    out(job=True, result_shape={{}}, usage={{}})
    os._exit(0)
sys.excepthook = crashed
args = sys.argv
tools = args[args.index("--chat-tools") + 1] if "--chat-tools" in args else None
facts = {{"read": open("app.py").read().strip(), "args": [a for a in args if a.startswith("--")],
         "env": open(".env").read() if os.path.exists(".env") else None, "cwd": os.getcwd(),
         "prompt_names_cwd": "(" + os.getcwd() in prompt}}
def can_read(path):
    try:
        return open(path).read().strip()
    except OSError:
        return "unreadable"
up = os.path.dirname(os.getcwd())
facts["beside"] = can_read(os.path.join(up, "beside.txt"))
facts["config"] = can_read(os.path.join(up, "config", "product.json"))
# 5afix1: the folders the prompt names beside the one it starts in ("(<cwd> and <extra>)"), read where they are.
named = prompt.split("(" + os.getcwd(), 1)[1].split(")", 1)[0].split(" and ")[1:] if "(" + os.getcwd() in prompt else []
facts["config_named"] = can_read(os.path.join(named[0].strip(), "product.json")) if named else None
try:
    open("written.txt", "w").write("x")
    facts["write"] = "written"
except OSError:
    facts["write"] = "refused"
if tools is None:
    out(type="job", event="result", text=json.dumps(facts))
    out(job=True, result_shape={{}}, usage={{"input_tokens": 1, "output_tokens": 1}})
    sys.exit(0)
bridge = subprocess.Popen([tools, "-I", "/run/ar-job/tools-bridge.py"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
def ask(number, method, params):
    bridge.stdin.write(json.dumps({{"jsonrpc": "2.0", "id": number, "method": method, "params": params}}).encode() + b"\n")
    bridge.stdin.flush()
    while True:
        answer = json.loads(bridge.stdout.readline())
        if answer.get("id") == number and "error" in answer:
            raise RuntimeError(method + ": " + json.dumps(answer["error"]) + " listed " + json.dumps(facts.get("listed")))
        if answer.get("id") == number:
            return answer
        facts.setdefault("notices", []).append(answer.get("method"))
ask(1, "initialize", {{"protocolVersion": "2025-11-25", "capabilities": {{}}, "clientInfo": {{"name": "f", "version": "1"}}}})
facts["listed"] = [t["name"] for t in ask(2, "tools/list", {{}})["result"]["tools"]]
subprocess.run([tools, "-I", "/run/ar-job/tools-bridge.py", "--prompt"], check=True)
out(type="job", event="model")
out(type="job", event="tool_start", id="t1", label="ar tool", name="mcp__ar__tool_schema")
facts["schema"] = ask(3, "tools/call", {{"name": "tool_schema", "arguments": {{"tool_id": {read_tool!r}}}}})["result"]["isError"]
out(type="job", event="tool_done", id="t1", step="s1", result="r1", label="ar tool", name="mcp__ar__tool_schema")
facts["relisted"] = [t["name"] for t in ask(4, "tools/list", {{}})["result"]["tools"]]
name = [n for n in facts["relisted"] if n.endswith("workspaces_read")][0]
given = os.path.join(os.path.dirname(sys.argv[0]), "call-args.json")
call_args = json.load(open(given)) if os.path.exists(given) else json.loads({read_args!r})
answer = ask(5, "tools/call", {{"name": name, "arguments": call_args}})["result"]
facts["call"] = {{"error": answer["isError"], "text": json.loads(answer["content"][0]["text"])}}
if os.path.exists(os.path.join(os.path.dirname(sys.argv[0]), "fail-after-call")):
    os._exit(3)  # The session ends after AR's call ran, before any answer.
if os.path.exists(os.path.join(os.path.dirname(sys.argv[0]), "hang-after-call")):
    import time
    time.sleep(120)  # Cut while it waits: the test's Stop ends it.
bridge.stdin.close()
bridge.wait(10)
out(type="job", event="result", text=json.dumps(facts))
out(job=True, result_shape={{}}, usage={{"input_tokens": 120, "output_tokens": 30, "cache_read_input_tokens": 100}})
'''


class _Log:
    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)

    def kind(self, event_type):
        return [row for row in self.rows if row["event_type"] == event_type]


class _Grant:
    """The authority's own records for this request: its grant, and a revocation when there is one."""

    def __init__(self, mode, *, revoked=False, expired=False):
        self.mode, self.revoked, self.expired = mode, revoked, expired

    def _records(self, capsule, request_id):
        if self.mode is None:
            return []
        now = time.time_ns()
        grant = SimpleNamespace(event_type="task.execution.granted", payload={
            "options": {"mode": self.mode}, "granted_at_ns": now - 10 ** 12,
            "expires_at_ns": now - 1 if self.expired else now + 10 ** 12})
        return [grant] + ([SimpleNamespace(event_type="task.execution.revoked", payload={"revoked_by": "user"})]
                          if self.revoked else [])


def _registry(calls, *, principal_id="capsule/rocko", effects=None):
    """The chat's catalog as the chat has it: application tools plus the model's discovery (catalog page, schema)."""
    catalog = application_service_tool_catalog(_services(calls), principal_id=principal_id,
                                               recursive_coordination=False, discovery_version=START_CHANGE_DISCOVERY)
    return default_mediated_tool_registry(application_tool_catalog=catalog, include_model_discovery=True,
                                          discovery_version=START_CHANGE_DISCOVERY, granted_effects=effects)


def _composition(tmp_path, *, authority=None, answers=(), binding=None, principal_id="capsule/rocko", effects=None, registry=None):
    environment = replace(_environment(tmp_path), binding=binding or _chat_binding())
    calls = []
    if registry is None:
        registry = _registry(calls, principal_id=principal_id, effects=effects)
    provider = _ScriptedProvider(environment.binding.route, list(answers))
    composition = compose_mediated_harness_operation(
        provider, environment.graph, environment.broker, environment.binding,
        MediatedModelToolWorkload("operation-tool-1", "tool-workload-1", 1, environment.lease_id,
                                  environment.fencing_token),
        workspace_root=environment.root, registry=registry, recent_tool_ids=lambda: ())  # As the chat composes it.
    if authority is not None:
        composition.executor.task_approval_authority = authority
    return composition, calls, provider


def _request(request_id="turn-5a"):
    return ModelRequest(request_id=request_id, messages=(
        ModelMessage("system", "You are Rocko."), ModelMessage("user", "Look at the project and list its files.")),
        max_output_tokens=1024)


def _adapter(fake):
    return SimpleNamespace(
        provider_name="claude-sdk", login_environment_name=None, process_group_recovery_supported=True,
        reasoning_effort="low", service_tier=None, executable=str(fake), environment={},
        managed_sdk_state_root=None,
        route=SimpleNamespace(model="claude-test", provider_id="test.fake-claude"))


@pytest.fixture
def claude(project_area, monkeypatch):
    (project_area / "prog" / "bin").mkdir(parents=True)
    fake = project_area / "prog" / "bin" / "fakeclaude"
    fake.write_text(CLAUDE.format(python=sys.executable, read_tool=READ_TOOL, read_args=json.dumps(READ_ARGS)))
    fake.chmod(0o755)
    adapter = _adapter(fake)
    started = []

    def run_job(job, cancellation=None):
        started.append(1)
        return job(adapter, cancellation)
    cli = SimpleNamespace(adapter=adapter, owner=SimpleNamespace(root=project_area),
                          route=ModelRoute("test.fake-claude", "https://example.test/v1", "claude-test", "remote_allowed"),
                          run_job=run_job, started=started)
    # Dispatch tests inject an available bridge, isolation tests independently require bwrap.
    monkeypatch.setattr(cli_job_fabric, "unavailable_tools", lambda cli, mode: None)
    settings = {SETTING: True}
    monkeypatch.setattr(cli_job_fabric, "_settings", lambda _cli: dict(settings))
    (project_area / "beside.txt").write_text("beside\n")  # Beside the project: never readable from the turn.
    # The chat's view: a fabric's `bound` is its project copy; `bound=None` with "master" is Rocko on AR's source.
    monkeypatch.setattr(workspace_session_bindings, "_capsule_workspace_binding",
                        lambda fabric, capsule_id: getattr(fabric, "bound", None))
    monkeypatch.setattr(workspace_session_bindings, "bound_workspace_root", lambda experiments, binding: binding)
    monkeypatch.setattr(workspace_session_bindings, "reads_product_source", lambda capsule: capsule == "master")
    return SimpleNamespace(root=project_area, cli=cli, settings=settings)


def _fabric(claude, mode="full_auto", **grant):
    return SimpleNamespace(task_execution_authority=_Grant(mode, **grant), operation_log=_Log(),
                           bound=claude.root / "project", workspace_experiments=None, state_root=claude.root,
                           _retained_capsule=lambda capsule_id: "chat")


def _source_fabric(claude, *, state_inside=False):
    """Rocko on AR's own source: src (with the project's files) and config under `source`, state and logs beside it
    (or, `state_inside`, AR's state inside its config folder: source mode)."""
    source = claude.root / "source"
    (source / "src").mkdir(parents=True, exist_ok=True)
    (source / "src" / "app.py").write_text("print('one')\n")
    (source / "config").mkdir(exist_ok=True)
    (source / "config" / "product.json").write_text("{}\n")
    (source / "beside.txt").write_text("beside\n")
    state = source / "config" / "state" if state_inside else claude.root / "state"
    state.mkdir(exist_ok=True)
    fabric = _fabric(claude)
    fabric.bound, fabric._retained_capsule = None, lambda capsule_id: "master"
    fabric.source_root, fabric.state_root = source, state
    fabric.operation_log.log_root = claude.root / "logs"
    return fabric


def _turn_folders(claude):
    area = claude.root / "cli-jobs"
    return sorted(path.name for path in area.rglob("t-*")) if area.exists() else []


def _turn(claude, monkeypatch, composition, fabric, request=None):
    provider = composition.runner.provider
    monkeypatch.setattr(cli_job_fabric, "cli_route_executor", lambda p: claude.cli if p is provider else None)
    return own_tools_turn(fabric, SimpleNamespace(capsule_id="rocko"), "turn-5a", request or _request(), composition)


@POSIX
@SANDBOX
def test_a_real_turn_lists_the_loop_s_page_calls_through_the_executor_and_cannot_write(
        claude, monkeypatch, tmp_path):
    composition, calls, _ = _composition(tmp_path / "a")
    (claude.root / "project" / ".env").write_text("TOKEN=not-for-the-model\n")
    fabric = _fabric(claude)
    outcome = _turn(claude, monkeypatch, composition, fabric)
    content, _, host_line = outcome.final_result.content.partition("\n\n")
    if content.startswith("CRASH"):
        pytest.fail(outcome.final_result.content)
    facts = json.loads(content)
    assert host_line.startswith("Host record for this turn"), "the loop's own record line is under the reply"
    page, _, _, limit = first_page(composition.runner, _request())
    assert facts["env"] == "" and facts["read"] == "print('one')", "the secret reads empty; its neighbour reads"
    assert facts["prompt_names_cwd"] and facts["cwd"] == str(claude.root / "project"), "the prompt's path is the CLI's"
    assert facts["beside"] == "unreadable" and facts["config"] == "unreadable", "only the project copy is seen"
    assert _turn_folders(claude) == [], "the turn's folder is gone after the turn"
    assert facts["listed"] == [d.name for d in page if d.name != "context_read_tool_result"], "the loop's own page"
    assert {"tool_catalog_page", "tool_schema"} <= set(facts["listed"])
    assert facts["schema"] is False and "notifications/tools/list_changed" in facts.get("notices", [])
    assert any(name.endswith("workspaces_read") for name in facts["relisted"]), "promoted after its schema"
    assert facts["call"]["error"] is False and facts["call"]["text"]["status"] == "succeeded"
    assert facts["call"]["text"]["receipt"]["invocation_sha256"], "the executor's receipt comes back"
    assert calls == [READ_ARGS["payload"]], "the service ran once, through the executor"
    assert facts["read"] == "print('one')" and facts["write"] == "refused", "own tools read; the project is read-only"
    assert "--chat-tools" in facts["args"] and "--read-only" not in facts["args"] and "--job-tools" not in facts["args"]
    row, = fabric.operation_log.kind(chat_native_turn.ROW)
    details = row["details"]
    assert details["ok"] is True and details["calls"] == 2 and details["succeeded"] == 2 and details["promoted"] == 1
    assert details["tools_listed"] == len(page) and details["input_tokens"] == 120 and details["output_tokens"] == 30
    assert details["hidden_files"] == 1 and details["call_limit"] == limit and details["ended"] == "replied"
    assert not any(isinstance(v, str) and "/" in v for v in details.values()), "no path in the turn's row"
    assert [r["details"]["outcome"] for r in fabric.operation_log.kind(chat_tool_server.ROW)] == ["succeeded"] * 2
    assert outcome.final_result.usage.prompt_tokens == 220 and outcome.final_result.cached_prompt_tokens == 100

    # A rerun of the same turn (as after a restart): the same calls get their saved outcomes; nothing runs twice.
    fabric2 = _fabric(claude)
    again = json.loads(_turn(claude, monkeypatch, composition, fabric2).final_result.content.partition("\n\n")[0])
    assert again["call"]["text"]["status"] == "succeeded" and calls == [READ_ARGS["payload"]]
    assert fabric2.operation_log.kind(chat_native_turn.ROW)[0]["details"]["replayed"] == 2


@pytest.mark.parametrize("why", ["setting_off", "no_folder", "folder_is_a_link"])
def test_outside_its_case_the_turn_runs_as_today(claude, monkeypatch, tmp_path, why):
    composition, calls, provider = _composition(tmp_path / why, answers=[("Today's answer.", ())])
    if why == "setting_off":
        claude.settings[SETTING] = False
    fabric = _fabric(claude)
    if why == "no_folder":
        fabric.bound = claude.root / "nowhere"
    if why == "folder_is_a_link":
        (claude.root / "link").symlink_to(claude.root / "project")
        fabric.bound = claude.root / "link"
    assert _turn(claude, monkeypatch, composition, fabric) is None
    # 5afix1: a view that cannot be made writes its one fallback row; every other case writes nothing.
    fallback = [{"reason": "no_view", "cause": "the chat's read-only workspace was unavailable"}] if why in ("no_folder", "folder_is_a_link") else []
    assert claude.cli.started == [] and calls == []
    assert [row["details"] for row in fabric.operation_log.rows] == fallback
    assert not (claude.root / "cli-jobs").exists(), "nothing made for the turn"
    # The caller then runs AR's own loop as before.
    assert composition.runner.run(_request()).final_result.content.startswith("Today's answer.")
    assert len(provider.requests) == 1


def test_the_page_is_the_one_the_loop_advertises_on_its_first_turn(tmp_path):
    composition, _, provider = _composition(tmp_path / "loop", answers=[("Done.", ())])
    composition.runner.run(_request())
    looked, _, _ = _composition(tmp_path / "look")[0], None, None
    page, bindings, _, _ = first_page(looked.runner, _request())
    assert [d.name for d in page] == [d.name for d in provider.requests[0].tools]
    assert all(bindings[d.name].definition_sha256 for d in page)


# The server's new branches, on the real executor without a process ------------------------------------------------

def _server(composition, tmp_path, *, cancellation=None, page=None, **more):
    runner = composition.runner
    return ChatToolServer(tmp_path / "s.sock", capsule_id="rocko", request_id="turn-5a",
                          executor=composition.executor, routing_binding=runner.routing_binding,
                          workload=runner.workload, page=page or first_page(runner, _request())[:2],
                          catalog=runner.catalog, cancellation=cancellation, **more)


def _promote(server):
    reply, promoted = server.call("tool_schema", {"tool_id": "application.workspaces.manage"})
    assert reply["isError"] is False and promoted
    return next(n for n in server._bindings if n.endswith("workspaces_manage"))


class _NoGrant:
    def authorize(self, invocation, *, previous=None):
        return None

    def full_auto_refusal(self, invocation):
        return None


WRITE = {"payload": {"action": "experiment_file_write", "experiment_id": "p", "path": "a.md", "content": "x",
                     "expected_sha256": None}}


class _Refuses(_NoGrant):
    def full_auto_refusal(self, invocation):
        return "Files in a project copy are written by a worker. Add a writer stage."


def test_a_would_be_card_ends_as_a_refusal_with_nothing_pending_and_the_shared_executor_unchanged(tmp_path):
    authority = _NoGrant()
    composition, calls, _ = _composition(tmp_path, authority=authority)
    server = _server(composition, tmp_path)
    assert composition.executor.task_approval_authority is authority, "the turn's shared executor is not changed"
    name = _promote(server)
    reply, _ = server.call(name, WRITE)
    assert reply["isError"] is True and NEEDS_CARD in reply["content"][0]["text"]
    assert calls == [] and server.counts["needs_card"] == 1
    receipt = composition.executor.terminal_receipt(server.invocation_id("application.workspaces.manage", WRITE, 1))
    assert receipt.decision == "deny" and receipt.status == "failed", "the existing refusal path's terminal"
    assert composition.control.pending() == (), "nothing left pending"


def test_a_real_refusal_keeps_its_own_words_and_authorize_passes_through(tmp_path):
    composition, calls, _ = _composition(tmp_path, authority=_Refuses())
    server = _server(composition, tmp_path)
    reply, _ = server.call(_promote(server), WRITE)
    text = reply["content"][0]["text"]
    assert "written by a worker" in text and NEEDS_CARD not in text and server.counts["failed"] == 1
    seen = []

    class _Says(_NoGrant):
        def authorize(self, invocation, *, previous=None):
            seen.append((invocation, previous))
            return "the real approval"
    wrapped = chat_tool_server.BoundedApprovalAuthority(_Says())
    assert wrapped.authorize("call", previous="saved") == "the real approval" and seen == [("call", "saved")]


def test_past_the_request_s_tool_call_limit_a_call_is_not_run(tmp_path):
    composition, calls, _ = _composition(tmp_path)
    server = _server(composition, tmp_path, max_calls=1)
    assert server.call("tool_catalog_page", {})[0]["isError"] is False
    reply, _ = server.call("tool_catalog_page", {"cursor": "next"})
    assert reply["content"][0]["text"] == chat_tool_server.OVER_LIMIT.format(limit=1)
    assert server.counts["calls"] == 1 and server.counts["over_limit"] == 1


def test_a_stopped_turn_runs_nothing_and_an_unknown_tool_is_refused(tmp_path):
    composition, calls, _ = _composition(tmp_path)
    stop = threading.Event()
    stop.set()
    server = _server(composition, tmp_path, cancellation=stop)
    assert server.call("tool_catalog_page", {})[0]["content"][0]["text"] == STOPPED and calls == []
    unknown, = server._handle(json.dumps({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                                          "params": {"name": "application_secret", "arguments": {}}}).encode())
    assert unknown["error"]["code"] == -32602


def test_the_same_call_twice_in_one_turn_runs_twice_and_a_rerun_replays_both(tmp_path):
    composition, calls, _ = _composition(tmp_path)
    first = _server(composition, tmp_path)
    name = next(n for n in first._bindings if n == "tool_catalog_page")
    ids = [first.invocation_id(first._bindings[name].tool_id, {}, n) for n in (1, 2)]
    assert ids[0] != ids[1], "a call asked again is a new call"
    first.call(name, {})
    first.call(name, {})
    rerun = _server(composition, tmp_path)
    rerun.call(name, {})
    rerun.call(name, {})
    assert rerun.counts["replayed"] == 2 and first.counts["replayed"] == 0


def test_each_call_through_the_real_executor_is_one_tool_row_on_the_chat_s_live_activity(tmp_path):
    """SN6: the page's turn footer counts the tool rows on the live activity; an own-tools turn sends them too."""
    composition, _, _ = _composition(tmp_path)
    events = []
    server = _server(composition, tmp_path, on_stream_event=events.append)
    server.call("tool_catalog_page", {})
    server.call("tool_catalog_page", {})
    server._end_rows()  # The turn's end: the rows handed over go out, in order.
    rows = [event.activity for event in events]
    assert [(row["kind"], row["status"]) for row in rows] == [("tool", "running"), ("tool", "completed")] * 2
    assert len({row["activity_id"] for row in rows}) == 2 and rows[0]["label"] == "tool.catalog_page"


@POSIX
@SANDBOX
def test_a_turn_whose_cli_fails_before_any_call_raises_and_can_go_to_the_backup(claude, monkeypatch, tmp_path):
    (claude.root / "prog" / "bin" / "fakeclaude").write_text(f"#!{sys.executable} -I\nimport sys\nsys.exit(3)\n")
    composition, _, _ = _composition(tmp_path)
    fabric = _fabric(claude)
    with pytest.raises(ModelProviderError) as failed:
        _turn(claude, monkeypatch, composition, fabric)
    assert failed.value.code == "cli_exit_error"
    row, = fabric.operation_log.kind(chat_native_turn.ROW)
    assert row["level"] == "WARNING" and row["details"]["ended"] == "failed" and row["details"]["calls"] == 0
    events = composition.runner._events(_request().request_id)
    assert any(e.event_type == "mediated_model_turn.budget_started" for e in events), "the backup can read its limits"
    assert _turn_folders(claude) == []


@POSIX
@SANDBOX
def test_a_cli_that_fails_after_a_call_ran_ends_with_a_plain_reply_naming_it(claude, monkeypatch, tmp_path):
    (claude.root / "prog" / "bin" / "fail-after-call").write_text("")
    composition, calls, _ = _composition(tmp_path)
    fabric = _fabric(claude)
    reply = _turn(claude, monkeypatch, composition, fabric).final_result.content
    assert reply.startswith("This turn was cut short") and "workspaces_read" in reply and "cli_exit_error" in reply
    assert calls == [READ_ARGS["payload"]]
    row, = fabric.operation_log.kind(chat_native_turn.ROW)
    assert row["details"]["ended"] == "cut_short" and row["details"]["succeeded"] == 2
    assert not list((claude.root / "cli-jobs").rglob("done-*")), "the record goes with the reply"


SECRET = "sk-live-5aSECRETvalue4242"
SECRET_ARGS = {"payload": {"action": "files", "experiment_id": "proj-" + SECRET}}


def _cut_turn_record(composition, tmp_path, fabric, request_id):
    """A cut first run: its server ran the read (an argument holding a secret-looking value) and kept it in the turn's
    record (AR's process then ended)."""
    area = chat_native_turn.turn_area(fabric, "rocko")
    area.mkdir(parents=True, exist_ok=True)
    done = area / chat_native_turn.DONE_NAME.format(cli_job_fabric._token(request_id))
    rows = []
    cut = _server(composition, tmp_path, done_path=done, record=lambda kind, row: rows.append(row))
    cut.call("tool_schema", {"tool_id": READ_TOOL})
    cut.call(next(n for n in cut._bindings if n.endswith("workspaces_read")), SECRET_ARGS)
    record = done.read_text()
    assert SECRET not in record and SECRET not in json.dumps(rows), "no argument value in the record or a row"
    assert {"files"} <= {row.get("action") for row in json.loads(record)}, "the action is kept"
    return area, done


def test_stop_closes_a_cut_turn_with_a_note_naming_the_calls_that_ran(claude, tmp_path):
    composition, _, _ = _composition(tmp_path)
    fabric = _fabric(claude)
    _, done = _cut_turn_record(composition, tmp_path, fabric, "turn-5a")
    closed = chat_native_turn.cut_turn_note(fabric, "rocko", "turn-5a")
    assert closed["note"].startswith("This turn was cut off by a restart")
    assert any(step.endswith("workspaces_read (files)") for step in closed["steps"]), "named as tool (action)"
    assert SECRET not in json.dumps(closed), "no argument value in the note"
    assert not done.exists(), "the record goes with the note"
    assert chat_native_turn.cut_turn_note(fabric, "rocko", "turn-5a") is None, "no record, no note"


@POSIX
@SANDBOX
def test_a_stop_finds_the_record_the_real_turn_wrote(claude, monkeypatch, tmp_path):
    """The real turn writes its record where it writes it; the cut turn's Stop then finds it by turn_area: one root."""
    (claude.root / "prog" / "bin" / "hang-after-call").write_text("")
    (claude.root / "prog" / "bin" / "call-args.json").write_text(json.dumps(SECRET_ARGS))
    composition, calls, _ = _composition(tmp_path)
    fabric = _fabric(claude)
    record = chat_native_turn.turn_area(fabric, "rocko") / chat_native_turn.DONE_NAME.format(
        cli_job_fabric._token("turn-5a"))
    stop = threading.Event()

    def press_stop_once_the_call_ran():
        ends = time.monotonic() + 90
        # The schema call writes the record first; Stop waits for the read's own step in it.
        while time.monotonic() < ends and '"files"' not in (record.read_text() if record.exists() else ""):
            time.sleep(0.2)
        stop.set()
    threading.Thread(target=press_stop_once_the_call_ran, daemon=True).start()
    provider = composition.runner.provider
    monkeypatch.setattr(cli_job_fabric, "cli_route_executor", lambda p: claude.cli if p is provider else None)
    with pytest.raises(ModelExecutionCancelled):
        own_tools_turn(fabric, SimpleNamespace(capsule_id="rocko"), "turn-5a", _request(), composition,
                       cancellation=stop)
    assert calls == [SECRET_ARGS["payload"]], "the call ran before the cut"
    assert record.exists() and SECRET not in record.read_text(), "the cut turn's record stays, with no argument value"
    closed = chat_native_turn.cut_turn_note(fabric, "rocko", "turn-5a")
    assert closed is not None and any(step.endswith("workspaces_read (files)") for step in closed["steps"])
    assert not record.exists()
    assert SECRET not in json.dumps(fabric.operation_log.rows, default=str), "no argument value in any row"


def test_the_next_turn_closes_another_request_s_cut_record_in_a_row(claude, tmp_path):
    composition, _, _ = _composition(tmp_path)
    fabric = _fabric(claude)
    area, done = _cut_turn_record(composition, tmp_path, fabric, "turn-old")
    current = area / chat_native_turn.DONE_NAME.format(cli_job_fabric._token("turn-new"))
    current.write_text("[]")
    chat_native_turn._close_orphaned_records(fabric, "rocko", area, current)
    row, = fabric.operation_log.kind("orchestrator.chat.cut_turn_closed")
    assert row["message"] == chat_native_turn.CUT_ROW.format(count=2), "a fixed sentence with the count (schema, read)"
    assert row["details"]["steps"][-1].endswith("workspaces_read (files)") and row["details"]["found_at"] == "next_turn"
    assert SECRET not in json.dumps(row, default=str)
    assert not done.exists() and current.exists(), "only the other request's record goes"


@POSIX
@SANDBOX
def test_on_ar_s_source_the_turn_reads_src_and_config_and_nothing_beside(claude, monkeypatch, tmp_path):
    composition, _, _ = _composition(tmp_path)
    outcome = _turn(claude, monkeypatch, composition, _source_fabric(claude))
    content = outcome.final_result.content.partition("\n\n")[0]
    if content.startswith("CRASH"):
        pytest.fail(outcome.final_result.content)
    facts = json.loads(content)
    snapshot = claude.root / "state" / chat_native_turn.SOURCE_VIEW / chat_native_turn._SOURCE_TOKEN
    assert facts["cwd"] == str(snapshot) and facts["read"] == "print('one')", "5afix1: src's snapshot, in AR's state"
    assert facts["config_named"] == "{}", "config is seen read-only at the path the prompt names"
    assert facts["beside"] == "unreadable", "a file beside the bound folders cannot be read"
    assert facts["write"] == "refused"


def test_in_source_mode_with_state_under_the_source_the_turn_runs_as_today(claude, monkeypatch, tmp_path):
    composition, _, _ = _composition(tmp_path)
    fabric = _source_fabric(claude, state_inside=True)
    assert chat_native_turn._view(fabric, "rocko") == "no_view"
    assert _turn(claude, monkeypatch, composition, fabric) is None and claude.cli.started == []
    fabric.state_root = claude.root / "state"
    (claude.root / "state").mkdir(exist_ok=True)
    fabric.operation_log.log_root = claude.root / "source" / "config" / "logs"
    (claude.root / "source" / "config" / "logs").mkdir()
    assert chat_native_turn._view(fabric, "rocko") == "no_view", "logs under the source: no view either"


def test_an_earlier_turn_folder_goes_at_the_next_turn_but_a_home_whose_login_did_not_go_back_stays(
        tmp_path, monkeypatch):
    from agent_rocko import cli_job_runner
    area = tmp_path / "area"
    gone, kept = area / "t-a1", area / "t-b2"
    for folder in (gone, kept):
        for name in ("home", "tmp", "records"):
            (folder / name).mkdir(parents=True)
    monkeypatch.setattr(cli_job_runner, "login_back_after_restart",
                        lambda provider, folder, roots: "failed" if folder == kept else None)
    cli = SimpleNamespace(adapter=SimpleNamespace(provider_name="claude-sdk"), owner=SimpleNamespace(root=tmp_path))
    chat_native_turn._look_at_earlier_turns(area, cli, area / "t-c3")
    assert not gone.exists()
    assert (kept / "home").is_dir() and not (kept / "tmp").exists(), "a retained home is never removed"


# The worker's options, the command and the setting --------------------------------------------------------------

def test_the_chat_worker_holds_three_read_tools_and_ar_s_one_server_only():
    sdk = SimpleNamespace(ClaudeAgentOptions=lambda **values: values)
    options = claude_sdk_worker.job_options(sdk, model="m", effort="low", max_output_tokens=10, timeout_seconds=60,
                                            proxy_port=1, internet=False, cli_path=None, chat_tools="/usr/bin/python3")
    assert options["allowed_tools"] == ["Read", "Glob", "Grep", "mcp__ar"]
    assert {"Bash", "Write", "Edit", "MultiEdit", "NotebookEdit", "TodoWrite", "Task", "Agent", "WebFetch",
            "WebSearch"} <= set(options["disallowed_tools"])
    assert options["strict_mcp_config"] is True and list(options["mcp_servers"]) == ["ar"]
    # The chat bridge runs through the traced launcher (cli_job_sandbox.bridge_stdio): same bridge, same arguments.
    assert options["mcp_servers"]["ar"]["command"] == "/bin/sh"
    assert options["mcp_servers"]["ar"]["args"] == ["/run/ar-job/bridge-launch", "-I", claude_sdk_worker.JOB_TOOLS_BRIDGE]
    assert options["sandbox"]["allowUnsandboxedCommands"] is False and options["setting_sources"] == []
    for bad in ({"job_tools": "/usr/bin/python3"}, {"chat_tools": "/home/x/python"}):
        values = dict(model="m", effort="low", max_output_tokens=10, timeout_seconds=60, proxy_port=1,
                      internet=False, cli_path=None, chat_tools="/usr/bin/python3")
        with pytest.raises(ValueError):
            claude_sdk_worker.job_options(sdk, **{**values, **bad})


def test_read_only_commands_follow_the_granted_web_mode(tmp_path):
    adapter = _adapter(tmp_path / "x")
    command = job_command(adapter, copy=tmp_path, settings=JobSettings(internet=False), prompt_inside="/p",
                          sdk_cli=None, reviewer=True, tools="/usr/bin/python3", chat=True)
    assert command[-2:] == ["--chat-tools", "/usr/bin/python3"] and "--read-only" not in command
    research = job_command(adapter, copy=tmp_path, settings=JobSettings(internet=True), prompt_inside="/p",
                           sdk_cli=None, tools="/usr/bin/python3", chat=True)
    assert "--no-internet" not in research and "--chat-tools" in research
    codex = job_command(replace_provider(adapter, "codex"), copy=tmp_path, settings=JobSettings(internet=False),
                    prompt_inside="/p", sdk_cli=None, tools="/usr/bin/python3", chat=True)
    assert codex[codex.index("--sandbox") + 1] == "read-only"


def replace_provider(adapter, name):
    return SimpleNamespace(**{**vars(adapter), "provider_name": name})


def test_the_setting_is_a_true_or_false_off_by_default_and_rocko_may_change_it():
    assert SETTING not in PERSON_ONLY_SETTINGS
    base = dict(defaults())
    assert normalize_settings({**base, SETTING: True})[SETTING] is True
    assert SETTING not in normalize_settings(base)
    with pytest.raises(ValueError):
        normalize_settings({**base, SETTING: "yes"})
