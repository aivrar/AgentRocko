"""Road line 4, step 4b: a CLI job calls AR's image tool. One real job: AR's worker step (run_worker), AR's job runner,
the real job sandbox, a stand-in CLI as a real child that starts AR's bridge from its own tool-server setting, the real
job tool server, and AR's real capture into a real project copy. Stand-ins: AR's services (no GPU, no Comfy; 4a's),
the Full auto check, and the grant (the capture writes as the store's own user, as sw24's tests do). Then each new
branch: the per-CLI tool entry, the Full auto check and the service as the job's own capsule, the server stopped when
the CLI ends (its image cancelled on a Stop), images in the capture as bytes (never merged), and the write-back."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import claude_sdk_worker, cli_job_fabric as fab, cli_job_runner, job_tool_server
from agent_rocko import workspace_file_edits as edits, workspace_materialization
from agent_rocko.cli_job_runner import JobSettings, job_command
from .test_job_stop_keeps_work import POSIX, _adapter, _runs, _seam, project_area  # noqa: F401
from .test_job_tools_4a import PLAN, PNG, Service
from .test_job_vouched_limit import SANDBOX
from .test_merge_at_capture_merge1 import EXP, USER, _copy, store  # noqa: F401

TASK = {"options": {"experiment_id": EXP, "editable_paths": ["app.py", "images/hero.png", "a.py", "images/old.png",
                                                             "notes.jpg", "a.png"],
                    "deletable_paths": ["images/old.png"]}}
JOB_CONTEXT = object()  # The step's context and binding; job_tool_hooks stands in for what is built from them.
REAL_TOOLS_PROVIDERS = cli_job_runner.TOOLS_PROVIDERS  # The rule as shipped (imgfix5: Claude only).

# A stand-in CLI as Codex is run: the prompt on stdin, JSON lines out. It starts AR's bridge exactly as its tool-server
# setting (--config mcp_servers=...) says, and calls image_generate once over MCP.
TOOLS_CLI = r'''#!{python} -I
import json, re, subprocess, sys
prompt = sys.stdin.read()
def out(**doc):
    print(json.dumps(doc), flush=True)
out(type="thread.started")
setting = [sys.argv[i + 1] for i, part in enumerate(sys.argv[:-1])
           if part == "--config" and sys.argv[i + 1].startswith("mcp_servers=")]
found = re.search(r'mcp_servers=\{{ar=\{{command="([^"]+)",args=\["-I","([^"]+)"\]', setting[0] if setting else "")
if found is None or "AR's image tools are here" not in prompt:
    out(type="item.completed", item={{"id": "m", "type": "agent_message", "text": "no AR tools in this job"}})
    sys.exit(0)
bridge = subprocess.Popen([found.group(1), "-I", found.group(2)], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
def send(doc):
    bridge.stdin.write(json.dumps(doc).encode() + b"\n")
    bridge.stdin.flush()
def ask(number, method, params):
    send({{"jsonrpc": "2.0", "id": number, "method": method, "params": params}})
    return json.loads(bridge.stdout.readline())
ask(1, "initialize", {{"protocolVersion": "2025-11-25", "capabilities": {{}}, "clientInfo": {{"name": "f", "version": "1"}}}})
send({{"jsonrpc": "2.0", "method": "notifications/initialized"}})
answer = ask(2, "tools/call", {{"name": "image_generate", "arguments": {{"plan": json.loads({plan!r}),
                                                                       "file": "images/hero.png"}}}})
out(type="item.completed", item={{"id": "m", "type": "agent_message",
                                 "text": "image tool: " + answer["result"]["content"][0]["text"]}})
bridge.stdin.close()
bridge.wait(10)
'''


@pytest.fixture
def tools_cli(project_area, monkeypatch):
    # imgfix5: the stand-in CLI is Codex-shaped (a script can take Codex's --config tool setting; Claude's goes through
    # its SDK), so these real-job tests of the shared bridge, server and capture let Codex in. The shipped rule (Codex
    # waits for a real Codex job's proof) is tested by test_imgfix5_a_codex_job_under_the_shipped_rule_gets_no_tools.
    monkeypatch.setattr(cli_job_runner, "TOOLS_PROVIDERS", ("codex", "claude-sdk"))
    (project_area / "prog" / "bin").mkdir(parents=True)
    fake = project_area / "prog" / "bin" / "fakecli"
    fake.write_text(TOOLS_CLI.format(python=sys.executable, plan=json.dumps(PLAN)))
    fake.chmod(0o755)
    return SimpleNamespace(root=project_area, adapter=_adapter(fake))


def _real(tools_cli, store, monkeypatch, service, *, allowed=True):
    """run_worker with AR's real runner, sandbox, server and capture; returns run and what the check was asked."""
    asked, real_capture = [], fab.capture
    run, _ = _seam(tools_cli.root, monkeypatch.setattr, adapter=tools_cli.adapter)

    def authorize(capability, action, operation, payload):
        asked.append((capability, action, operation))
        assert payload == job_tool_server.submit_payload(operation, PLAN, "comfy-a"), "the whole submit is checked"
        return allowed
    monkeypatch.setattr(fab, "job_tool_hooks", lambda fabric, context, capsule_id: (
        authorize, service) if context is JOB_CONTEXT and capsule_id == "w1" else None)
    monkeypatch.setattr(fab, "_comfy_installed", lambda fabric: True)  # markfix1: stand-in, as the Service is.
    monkeypatch.setattr(fab, "capture", lambda fabric, **values: real_capture(
        store, **{**values, "experiment_id": EXP, "principal_id": USER, "workspace_task": TASK}))
    seen = []
    real_job = cli_job_runner.run_cli_job

    def spy(adapter, **values):
        seen.append(dict(values))
        return real_job(adapter, **values)
    monkeypatch.setattr(cli_job_runner, "run_cli_job", spy)
    return run, asked, seen


def _image(store, path="images/hero.png"):
    value = edits.read_image(store.workspace_experiments, store, EXP, path, principal_id=USER)
    return value["data"] if value["exists"] else None


@POSIX
@SANDBOX
def test_real_job_makes_an_image_through_the_bridge_and_its_capture_takes_it_into_the_project(
        tools_cli, store, monkeypatch):
    service = Service()
    run, asked, seen = _real(tools_cli, store, monkeypatch, service)
    run(job_context=JOB_CONTEXT)
    row, = _runs(tools_cli.root)
    assert row["ok"] is True, row
    assert fab.IMAGE_TOOLS_LINE in seen[0]["prompt"] and callable(seen[0]["job_tools"])
    assert _image(store) == PNG, "the image is in the project copy, as bytes"
    assert service.principals == {"capsule/w1"} and service.submitted == [asked[0][2]]
    assert asked == [("comfy.workflows", "submit", service.submitted[0])], "only the submit, by its own id"
    assert not (Path(row["job_root"]) / "run" / "tools.sock").exists(), "the server is gone with the job"
    assert not (Path(row["job_root"]) / "records" / job_tool_server.IMAGE_PENDING).exists(), "settled: no mark left"


@POSIX
@SANDBOX
def test_real_job_without_full_auto_gets_the_plain_words_and_nothing_is_submitted(tools_cli, store, monkeypatch):
    service = Service()
    run, asked, _ = _real(tools_cli, store, monkeypatch, service, allowed=False)
    run(job_context=JOB_CONTEXT)
    assert len(asked) == 1 and service.submitted == [] and _image(store) is None


@POSIX
@SANDBOX
def test_a_stop_while_an_image_is_made_cancels_it(tools_cli, store, monkeypatch):
    from .test_job_end_table import _Signal
    service = Service(forever=True)
    run, _, _ = _real(tools_cli, store, monkeypatch, service)
    signal = _Signal(None)

    def stop_once_submitted():
        ends = time.monotonic() + 60
        while time.monotonic() < ends and not service.submitted:
            time.sleep(0.1)
        time.sleep(1)
        signal._set.set()
    threading.Thread(target=stop_once_submitted, daemon=True).start()
    with pytest.raises(fab.OwnToolsError):
        run(job_context=JOB_CONTEXT, cancellation=signal)
    assert service.submitted and service.cancelled == service.submitted, "the job's own image was cancelled"
    assert _image(store) is None


@POSIX
@SANDBOX
def test_a_job_with_no_step_context_has_no_tools_and_no_line(tools_cli, store, monkeypatch):
    service = Service()
    run, _, seen = _real(tools_cli, store, monkeypatch, service)
    run()
    assert fab.IMAGE_TOOLS_LINE not in seen[0]["prompt"] and "job_tools" not in seen[0]
    assert service.calls == []


@POSIX
@SANDBOX
def test_imgfix5_a_codex_job_under_the_shipped_rule_gets_no_tools(tools_cli, store, monkeypatch):
    monkeypatch.setattr(cli_job_runner, "TOOLS_PROVIDERS", REAL_TOOLS_PROVIDERS)
    assert "codex" not in REAL_TOOLS_PROVIDERS
    service = Service()
    run, asked, seen = _real(tools_cli, store, monkeypatch, service)
    commands = []
    real_command = cli_job_runner.job_command
    monkeypatch.setattr(cli_job_runner, "job_command", lambda *a, **k: commands.append(real_command(*a, **k)) or commands[-1])
    run(job_context=JOB_CONTEXT)
    row, = _runs(tools_cli.root)
    assert row["ok"] is True and row.get("ar_tools") == "provider", row
    assert fab.IMAGE_TOOLS_LINE not in seen[0]["prompt"] and seen[0].get("job_tools") is None
    assert [p for p in commands[0] if str(p).startswith("mcp_servers=")] == ["mcp_servers={}"]
    assert asked == [] and service.calls == [] and _image(store) is None


@POSIX
@SANDBOX
def test_a_reviewer_job_never_gets_ar_s_tools(tools_cli):
    made = []
    copy = cli_job_runner.make_job_copy(tools_cli.root / "project", tools_cli.root / "review" / "copy")
    outcome = cli_job_runner.run_cli_job(
        tools_cli.adapter, copy=copy, prompt=fab.IMAGE_TOOLS_LINE, job_root=tools_cli.root / "review" / "job",
        settings=JobSettings(), cancellation=None, on_state=lambda state: None, reviewer=True,
        job_tools=lambda *args: made.append(args))
    assert made == [] and outcome.final_text == "no AR tools in this job"


def test_the_orchestrator_hands_each_worker_job_its_step_s_context_and_binding():
    import ast
    import inspect
    from agent_rocko import orchestrator_fabric
    tree = ast.parse(inspect.getsource(orchestrator_fabric))
    own, = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "own_tools_execution"]
    passed = [ast.unparse(keyword.value) for node in ast.walk(own) if isinstance(node, ast.Call)
              and getattr(node.func, "id", None) == "run_worker" for keyword in node.keywords
              if keyword.arg == "job_context"]
    assert passed == ["(context, binding)"]


# --- the per-CLI tool entry ----------------------------------------------------------------------------------------

def _command(provider, tools, **more):
    adapter = SimpleNamespace(provider_name=provider, reasoning_effort="low", route=SimpleNamespace(model="m"),
                              executable="/x/cli", service_tier=None)
    return job_command(adapter, copy=Path("/c"), settings=JobSettings(), prompt_inside="/tmp/p", sdk_cli=None,
                       tools=tools, **more)


def test_codex_s_one_tool_server_is_ar_s_bridge_and_a_project_s_servers_stay_out():
    import tomllib
    with_tools = [part for part in _command("codex", "/usr/bin/python3") if part.startswith("mcp_servers=")]
    assert tomllib.loads(with_tools[0]) == {"mcp_servers": {"ar": {
        "command": "/usr/bin/python3", "args": ["-I", "/run/ar-job/tools-bridge.py"], "startup_timeout_sec": 20,
        "tool_timeout_sec": cli_job_runner.MCP_TOOL_SECONDS,
        "default_tools_approval_mode": "approve"}}}  # codextools1 (A)
    assert [part for part in _command("codex", None) if part.startswith("mcp_servers=")] == ["mcp_servers={}"]


def test_claude_s_worker_is_given_the_bridge_and_grok_never_gets_tools():
    assert _command("claude-sdk", "/usr/bin/python3")[-2:] == ["--job-tools", "/usr/bin/python3"]
    assert "--job-tools" not in _command("claude-sdk", None)
    assert "grok" not in REAL_TOOLS_PROVIDERS and "codex" not in REAL_TOOLS_PROVIDERS  # imgfix5
    assert fab.job_tools(SimpleNamespace(), "codex", "w1", JOB_CONTEXT) is None
    assert fab.job_tools(SimpleNamespace(), "grok", "w1", JOB_CONTEXT) is None


def test_claude_s_job_options_hold_only_ar_s_server_and_its_two_tools():
    sdk = SimpleNamespace(ClaudeAgentOptions=lambda **values: values)
    common = dict(model="m", effort="low", max_output_tokens=10, timeout_seconds=60, proxy_port=3128,
                  internet=False, cli_path=None)
    options = claude_sdk_worker.job_options(sdk, **common, job_tools="/usr/bin/python3")
    assert options["mcp_servers"] == {"ar": {"type": "stdio", "command": "/usr/bin/python3",
                                             "args": ["-I", "/run/ar-job/tools-bridge.py"]}}
    assert options["strict_mcp_config"] is True and options["env"]["MCP_TOOL_TIMEOUT"] == "660000"
    assert {"mcp__ar__image_nodes", "mcp__ar__image_generate"} <= set(options["allowed_tools"])
    plain = claude_sdk_worker.job_options(sdk, **common)
    assert plain["mcp_servers"] == {} and "MCP_TOOL_TIMEOUT" not in plain["env"]
    assert not {"mcp__ar__image_nodes", "mcp__ar__image_generate"} & set(plain["allowed_tools"])
    with pytest.raises(ValueError):
        claude_sdk_worker.job_options(sdk, **common, read_only=True, job_tools="/usr/bin/python3")


# --- the Full auto check and the service, as the job's own capsule ------------------------------------------------

class _Registry:
    def __init__(self, result=None):
        self.calls, self.result = [], result

    def definition(self, capability):
        return SimpleNamespace(required_scopes=("omni.observe", "tool.invoke"))

    def invoke(self, capability, context, payload):
        self.calls.append((capability, context, payload))
        return self.result or SimpleNamespace(ok=True, result={"instances": []}, error_code=None, error_message=None)


def _hooks(monkeypatch, decision=True, registry=None):
    made, asked = [], []

    def invocation(**values):
        made.append(values)
        return SimpleNamespace(**values)
    from agent_rocko import mediated_tool_builtin
    monkeypatch.setattr(mediated_tool_builtin, "mediated_tool_invocation_for_binding", invocation)

    def check(item):
        asked.append(item)
        if isinstance(decision, Exception):
            raise decision
        return object() if decision else None
    fabric = SimpleNamespace(task_execution_authority=SimpleNamespace(authorize=check),
                             _application_services=registry or _Registry())
    context = SimpleNamespace(operation_id="op-1", attempt=2, workload=SimpleNamespace(
        request=SimpleNamespace(workload_id="edit")), receipt=SimpleNamespace(lease_id="lease-1", fencing_token=7))
    authorize, service = fab.job_tool_hooks(fabric, (context, "binding"), "w1")
    return authorize, service, made, asked, fabric


def test_the_check_takes_only_this_submit_and_counts_it_as_the_step_s_own_tool_call(monkeypatch):
    authorize, _, made, asked, _ = _hooks(monkeypatch)
    operation = "job-image-" + "a" * 32
    payload = job_tool_server.submit_payload(operation, PLAN, "comfy-a")
    assert authorize("comfy.workflows", "submit", operation, payload) is True
    call, = made
    assert (call["tool_id"], call["invocation_id"], call["operation_id"], call["workload_id"]) == (
        "application.comfy.workflows", operation, "op-1", "edit")
    assert (call["workload_attempt"], call["lease_id"], call["fencing_token"], call["binding"]) == (
        2, "lease-1", 7, "binding")
    assert json.loads(call["arguments"]["payload_json"]) == payload, "the check is given the submit whole (fix 4)"
    other_id = job_tool_server.submit_payload("job-image-" + "c" * 32, PLAN, "comfy-a")
    for other in (("comfy.workflows", "cancel", operation, payload), ("comfy.manage", "submit", operation, payload),
                  ("comfy.workflows", "submit", "someone-else", payload), ("comfy.workflows", "submit", None, payload),
                  ("comfy.workflows", "submit", operation, other_id), ("comfy.workflows", "submit", operation, None),
                  ("comfy.workflows", "submit", operation, {**payload, "action": "cancel"})):
        assert authorize(*other) is False
    assert len(asked) == 1, "nothing else reaches the check"


@pytest.mark.parametrize("decision", [False, PermissionError("Full auto was revoked")])
def test_a_refusal_or_a_failing_check_is_false(monkeypatch, decision):
    authorize, _, _, _, _ = _hooks(monkeypatch, decision)
    operation = "job-image-" + "b" * 32
    assert authorize("comfy.workflows", "submit", operation,
                     job_tool_server.submit_payload(operation, PLAN, "comfy-a")) is False


def test_the_service_is_called_as_the_job_s_capsule_with_the_step_s_lease_and_only_for_the_image_tools(monkeypatch):
    _, service, _, _, fabric = _hooks(monkeypatch)
    assert service("capsule/w1", "comfy.manage", {"action": "instances"}, 5) == {"instances": []}
    capability, context, payload = fabric._application_services.calls[0]
    assert context.principal.principal_id == "capsule/w1"
    assert set(context.principal.scopes) == {"omni.observe", "tool.invoke"}
    assert (context.operation_id, context.mediated_workload_id, context.mediated_lease_id,
            context.mediated_fencing_token) == ("op-1", "edit", "lease-1", 7)
    for caller, wanted in (("capsule/other", "comfy.manage"), ("user", "comfy.manage"), ("capsule/w1", "fs.write")):
        with pytest.raises(fab.JobServiceRefused):
            service(caller, wanted, {"action": "instances"}, 5)
    assert len(fabric._application_services.calls) == 1


def test_a_service_refusal_keeps_its_code_and_words_for_the_tool(monkeypatch):
    refused = SimpleNamespace(ok=False, result=None, error_code="comfy.conflict",
                              error_message=job_tool_server.ADMISSION_REFUSED + ": GPU 0")
    _, service, _, _, _ = _hooks(monkeypatch, registry=_Registry(refused))
    with pytest.raises(fab.JobServiceRefused) as caught:
        service("capsule/w1", "comfy.workflows", {"action": "submit"}, 5)
    assert job_tool_server._service_refusal(caught.value).words == job_tool_server.GPU_BUSY


def test_the_server_asks_by_the_submit_s_own_id_and_a_check_that_raises_is_needs_full_auto(tmp_path):
    from .test_job_tools_4a import _client, _image as call_image
    for answer, made in ((RuntimeError("no reader"), False), (True, True)):
        asked, service = [], Service()
        copy = tmp_path / ("copy-" + str(made))
        copy.mkdir()

        def authorize(capability, action, operation, payload, answer=answer):
            asked.append(operation)
            if isinstance(answer, Exception):
                raise answer
            return answer
        server = job_tool_server.JobToolServer(tmp_path / f"t{made}.sock", capsule_id="w1", copy=copy,
                                               deadline=time.monotonic() + 60, service=service, authorize=authorize)
        with server:
            client = _client(server)
            try:
                error, words = call_image(client)
            finally:
                client.close()
        if made:
            assert not error and service.submitted == asked
        else:
            assert error and words == job_tool_server.NEEDS_FULL_AUTO and service.submitted == []


# --- images in the capture, as bytes, never merged ------------------------------------------------------------------

def _image_job(copy: Path, changes: dict) -> Path:
    records = copy.parent / (copy.name + "-records")
    records.mkdir()
    names = b""
    for path, data in changes.items():
        status = b"D" if data is None else b"M" if (copy / path).exists() else b"A"
        if data is None:
            (copy / path).unlink()
        else:
            (copy / path).parent.mkdir(parents=True, exist_ok=True)
            (copy / path).write_bytes(data)
        names += status + b"\0" + path.encode() + b"\0"
    (records / "diff.names").write_bytes(names)
    return records


def _take(store, copy, records, step="edit-a"):
    return fab.capture(store, experiment_id=EXP, principal_id=USER, copy=copy, records=records, workspace_task=TASK,
                       workload=step, workflow="wf-1")


OTHER_PNG = b"\x89PNG\r\n\x1a\n" + b"\x01" * 64


def test_an_image_is_taken_as_bytes_and_a_later_one_on_a_moved_image_is_left_as_the_project_has_it(store, tmp_path):
    first = _copy(store, tmp_path, "a", ["images/hero.png"])
    second = _copy(store, tmp_path, "b", ["images/hero.png"])  # Made before the first was taken.
    got = _take(store, first, _image_job(first, {"images/hero.png": PNG}))
    assert _image(store) == PNG and got["clashes"] == [] and got["counts"]["written"] == 1
    got = _take(store, second, _image_job(second, {"images/hero.png": OTHER_PNG}), step="edit-b")
    assert _image(store) == PNG, "never merged, never overwritten"
    assert got["clashes"] == [{"path": "images/hero.png", "change": "added", "marks": False}]
    assert fab.step_clashes(store, EXP, "edit-b", "wf-1") == {"marked": [], "not_written": ["images/hero.png"]}
    third = _copy(store, tmp_path, "c", ["images/hero.png"])  # Made from the project as it is now.
    got = _take(store, third, _image_job(third, {"images/hero.png": OTHER_PNG}), step="edit-c")
    assert _image(store) == OTHER_PNG and got["counts"]["written"] == 1


@pytest.mark.parametrize("data,reason", [
    (b"\xff\xfe not an image, not text", "not UTF-8 text"),
    (PNG[:8] + b"\0" * (8 * 1024 * 1024), "a link, not a regular file, or over 512 KiB")], ids=["wrong_kind", "too_big"])
def test_bytes_that_are_not_that_image_or_too_big_stay_outside(store, tmp_path, data, reason):
    """Fix 6: bytes that are not the image their name says go the text way, exactly as before 4b."""
    copy = _copy(store, tmp_path, "a", ["images/hero.png"])
    got = _take(store, copy, _image_job(copy, {"images/hero.png": data}))
    assert got["outside"] == [{"path": "images/hero.png", "change": "added", "reason": reason}]
    assert _image(store) is None


def test_an_image_saved_by_a_capture_that_fails_later_is_put_back(store, tmp_path, monkeypatch):
    copy = _copy(store, tmp_path, "a", ["images/hero.png", "a.py"])
    records = _image_job(copy, {"images/hero.png": PNG, "a.py": b"A = 2\n"})

    def broken(*args, **kwargs):
        raise OSError("disk gone")
    monkeypatch.setattr(fab, "_take_file", broken)
    with pytest.raises(ValueError, match="AR could not save a.py"):
        _take(store, copy, records)
    assert _image(store) is None


def test_an_allowed_removal_of_an_image_is_taken(store, tmp_path):
    first = _copy(store, tmp_path, "a", ["images/old.png"])
    _take(store, first, _image_job(first, {"images/old.png": PNG}))
    second = _copy(store, tmp_path, "b", ["images/old.png"])
    got = _take(store, second, _image_job(second, {"images/old.png": None}), step="edit-b")
    assert _image(store, "images/old.png") is None and got["counts"]["written"] == 1


def test_the_repair_round_gets_an_image_s_binary_section_of_the_kept_patch(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    for args in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty",
                                  "-m", "base"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    (repo / "images").mkdir()
    (repo / "images" / "hero.png").write_bytes(PNG)
    (repo / "a.py").write_text("A = 2\n")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    patch = subprocess.run(["git", "-C", str(repo), "diff", "--cached", "--binary", "HEAD"], check=True,
                           capture_output=True).stdout
    (tmp_path / "diff.patch").write_bytes(patch)
    kept = fab._kept_change({"patch": str(tmp_path / "diff.patch")}, ["images/hero.png"])["ar-previous.patch"]
    assert kept.startswith(b"diff --git a/images/hero.png b/images/hero.png") and b"GIT binary patch" in kept
    assert b"a.py" not in kept


# --- the edit layer and the write-back ----------------------------------------------------------------------------

def test_one_image_bound_and_one_list_of_kinds_everywhere():
    assert workspace_materialization.MAX_IMAGE_BYTES == job_tool_server.JOB_IMAGE_MAX_BYTES == edits.MAX_IMAGE_BYTES
    assert workspace_materialization.IMAGE_SUFFIXES == tuple(job_tool_server.IMAGE_TYPES)


def test_write_image_takes_only_the_image_its_name_says(store):
    write = edits.write_image
    authority = store.workspace_experiments
    for path, data in (("images/a.png", b"GIF89a"), ("images/a.jpg", PNG), ("images/a.gif", PNG),
                       ("images/a.png", PNG + b"\0" * (8 * 1024 * 1024))):
        with pytest.raises(ValueError):
            write(authority, store, EXP, path, principal_id=USER, expected_sha256=None, data=data)
    done = write(authority, store, EXP, "images/a.png", principal_id=USER, expected_sha256=None, data=PNG)
    assert done["sha256"] == hashlib.sha256(PNG).hexdigest() and _image(store, "images/a.png") == PNG
    assert edits.read_file(authority, store, EXP, "README.md", principal_id=USER)["exists"], "text reads as before"


def test_the_write_back_carries_an_image_and_the_text_patch_leaves_it_out(store):
    edits.write_image(store.workspace_experiments, store, EXP, "images/a.png", principal_id=USER,
                      expected_sha256=None, data=PNG)
    _, changes, left_out = workspace_materialization._project_changes(store.workspace_experiments, EXP, None,
                                                                      images=True)
    row, = [item for item in changes if item["path"] == "images/a.png"]
    assert row["image"] is True and row["new"] == PNG and row["change"] == "added"
    _, changes, left_out = workspace_materialization._project_changes(store.workspace_experiments, EXP, None)
    assert not [item for item in changes if item["path"] == "images/a.png"]
    assert {"path": "images/a.png", "reason": "binary or not UTF-8 text"} in left_out


# --- line 4's fix round: one deliberate case per fix ------------------------------------------------------------------

def _plain_server(tmp_path, service, *, pending=None, authorize=None, name="s"):
    copy = tmp_path / ("copy-" + name)
    copy.mkdir()
    return job_tool_server.JobToolServer(
        tmp_path / (name + ".sock"), capsule_id="w1", copy=copy, deadline=time.monotonic() + 60, service=service,
        authorize=authorize or (lambda capability, action, operation, payload: True), pending=pending), copy


def _call(server):
    from .test_job_tools_4a import _client, _image as call_image
    client = _client(server)
    try:
        return call_image(client)
    finally:
        client.close()


@pytest.mark.parametrize("taken", [True, False], ids=["unsure_failure_cancels", "definite_refusal_does_not"])
def test_fix1_a_submit_that_fails_unsure_is_cancelled_and_a_definite_refusal_is_not(tmp_path, taken):
    from .test_job_tools_4a import ADMISSION, Refusal
    service = Service(submit_error=Refusal("comfy.timeout", "no answer in time") if taken else ADMISSION)
    asked = []
    server, _ = _plain_server(tmp_path, service, authorize=lambda c, a, operation, p: asked.append(operation) or True)
    with server:
        error, _ = _call(server)
    assert error and service.cancelled == (asked if taken else [])


class _Watching(Service):
    """The stand-in services, also noting whether the image's mark is in the records at the moment of the submit."""

    def __init__(self, pending, **values):
        super().__init__(**values)
        self.pending, self.seen = pending, None

    def __call__(self, principal, capability, payload, timeout):
        if payload.get("action") == "submit":
            self.seen = job_tool_server.read_pending(self.pending.parent)
        return super().__call__(principal, capability, payload, timeout)


def test_fix2_the_image_is_marked_in_the_records_before_its_submit_and_the_mark_goes_when_it_settles(tmp_path):
    records = tmp_path / "records"
    records.mkdir()
    service = _Watching(records / job_tool_server.IMAGE_PENDING)
    server, copy = _plain_server(tmp_path, service, pending=records / job_tool_server.IMAGE_PENDING)
    with server:
        error, _ = _call(server)
    assert not error and service.seen == {"operation_id": service.submitted[0], "capsule_id": "w1"}
    assert not (records / job_tool_server.IMAGE_PENDING).exists()


def test_fix2_a_recovered_run_s_left_image_is_cancelled_as_its_capsule_once(tmp_path):
    area = tmp_path / "cli-jobs" / "copy" / "workload-edit"
    records = area / "run-1" / "records"
    records.mkdir(parents=True)
    operation = "job-image-" + "d" * 32
    (records / job_tool_server.IMAGE_PENDING).write_text(json.dumps({"operation_id": operation, "capsule_id": "w1"}))
    run = {"run": 1, "ended": True, "records": str(records)}
    fab._image_left(run, records.parent)  # What the recovery of the interrupted run reads.
    assert run["image_left"] == {"operation_id": operation, "capsule_id": "w1"}
    state, cancelled = {"runs": [run]}, []
    fab._write_state(area, state)
    for _ in range(2):  # A second look sends nothing more.
        fab._recover_interrupted(area, state, cancel_images=lambda capsule, op: cancelled.append((capsule, op)) or True)
    assert cancelled == [("w1", operation)] and fab._read_state(area)["runs"][0]["image_cancel"] == "sent"
    assert not (records / job_tool_server.IMAGE_PENDING).exists()


def test_fix2_the_cancel_after_a_restart_is_the_job_s_capsule_s_own_cancel(monkeypatch):
    registry = _Registry(SimpleNamespace(ok=True, result={}, error_code=None, error_message=None))
    cancel = fab.image_canceller(SimpleNamespace(_application_services=registry))
    assert cancel("w1", "job-image-" + "e" * 32) is True
    capability, context, payload = registry.calls[0]
    assert (capability, payload) == ("comfy.workflows", {"action": "cancel", "operation_id": "job-image-" + "e" * 32})
    assert context.principal.principal_id == "capsule/w1" and context.mediated_workload_id is None


class _StopDuringRead(Service):
    """The image's bytes arrive only once the server's stop has begun (and returned)."""

    server = None

    def __call__(self, principal, capability, payload, timeout):
        if capability == "artifacts.content" and payload.get("artifact_id") == "art-own":
            stopper = threading.Thread(target=self.server.stop, kwargs={"timeout": 0.2})
            stopper.start()
            stopper.join(5)
        return super().__call__(principal, capability, payload, timeout)


def test_fix3_no_image_is_written_once_stop_has_begun(tmp_path):
    service = _StopDuringRead()
    server, copy = _plain_server(tmp_path, service)
    service.server = server
    server.start()
    try:
        from .test_job_tools_4a import _client, _image as call_image
        client = _client(server)
        try:
            call_image(client)
        except Exception:
            pass  # The connection may close under it: the job has ended.
        finally:
            client.close()
        time.sleep(1.0)
    finally:
        server.stop()
    assert not (copy / "images" / "hero.png").exists(), "nothing reaches the copy after the job's end"


def test_fix4_a_plan_too_big_for_one_checked_call_is_refused_before_the_check(tmp_path):
    big = {**PLAN, "nodes": [*PLAN["nodes"], {"key": "note", "class": "Note", "params": {"text": '"' * 30000}}]}
    class AnyPlan(Service):  # ComfyUI's compile takes this plan; only the size of one checked call is in question.
        def __call__(self, principal, capability, payload, timeout):
            if payload.get("action") == "compile":
                return {"workflow": {}, "instance": {"instance_id": "comfy-a"}, "submits_workflow": False}
            return super().__call__(principal, capability, payload, timeout)
    asked, service = [], AnyPlan()
    server, _ = _plain_server(tmp_path, service, authorize=lambda c, a, o, p: asked.append(o) or True)
    from .test_job_tools_4a import _client, _tool
    with server:
        client = _client(server)
        try:
            error, words = _tool(client, "image_generate", {"plan": big, "file": "images/hero.png"})
        finally:
            client.close()
    assert error and "small enough for one AR tool call" in words and asked == [] and service.submitted == []


def test_fix5_a_project_file_under_an_image_name_that_is_not_an_image_is_put_back(store, tmp_path, monkeypatch):
    edits.write_file(store.workspace_experiments, store, EXP, "a.png", principal_id=USER, expected_sha256=None,
                     content="not really a picture\n")
    copy = _copy(store, tmp_path, "a", ["a.png", "a.py"], files={"a.png": "not really a picture\n", "a.py": "A = 1\n"})
    records = _image_job(copy, {"a.png": PNG, "a.py": b"A = 2\n"})

    def broken(*args, **kwargs):
        raise OSError("disk gone")
    monkeypatch.setattr(fab, "_take_file", broken)
    with pytest.raises(ValueError, match="AR could not save a.py"):
        _take(store, copy, records)
    assert _image(store, "a.png") == b"not really a picture\n"


def test_fix6_a_text_file_under_an_image_name_is_taken_as_text_as_before(store, tmp_path):
    edits.write_file(store.workspace_experiments, store, EXP, "notes.jpg", principal_id=USER, expected_sha256=None,
                     content="one\n")
    copy = _copy(store, tmp_path, "a", ["notes.jpg"], files={"notes.jpg": "one\n"})
    got = _take(store, copy, _image_job(copy, {"notes.jpg": b"one\ntwo\n"}))
    assert got["outside"] == [] and got["counts"]["written"] == 1
    assert edits.read_file(store.workspace_experiments, store, EXP, "notes.jpg", principal_id=USER)["content"] == (
        "one\ntwo\n")


def test_fix7_a_tracked_file_replaced_by_a_link_is_left_out_and_never_a_deletion(store):
    root = workspace_materialization.experiment_root(store.workspace_experiments, EXP)
    receipt = workspace_materialization.read_experiment(store.workspace_experiments, EXP)
    tracked = sorted(row["path"] for row in store.workspace_experiments.get_snapshot(receipt["checkpoint_id"])["files"])
    path = tracked[0]
    (root / path).unlink()
    (root / path).symlink_to("/etc/hostname")
    for images in (False, True):
        _, changes, left_out = workspace_materialization._project_changes(store.workspace_experiments, EXP, None,
                                                                          images=images)
        assert path not in [item["path"] for item in changes]
        assert {"path": path, "reason": "a link"} in left_out


class _CancelFailsOnce(Service):
    """The stand-in services, whose first cancel fails (AR's service could not be reached that moment)."""

    def __init__(self, pending, **values):
        super().__init__(forever=True, **values)
        self.pending, self.failed_once = pending, False

    def __call__(self, principal, capability, payload, timeout):
        if capability == "comfy.workflows" and payload.get("action") == "cancel" and not self.failed_once:
            self.failed_once = True
            raise RuntimeError("no answer")
        return super().__call__(principal, capability, payload, timeout)


def test_fix2b_a_failed_cancel_is_tried_once_more_at_stop_and_the_record_goes_only_then(tmp_path):
    records = tmp_path / "records"
    records.mkdir()
    service = _CancelFailsOnce(records / job_tool_server.IMAGE_PENDING)
    server, _ = _plain_server(tmp_path, service, pending=records / job_tool_server.IMAGE_PENDING)
    server.start()
    from .test_job_tools_4a import _client, _image as call_image
    client = _client(server)
    reply = threading.Thread(target=lambda: call_image(client), daemon=True)
    reply.start()
    ends = time.monotonic() + 30
    while not service.submitted and time.monotonic() < ends:
        time.sleep(0.1)
    assert (records / job_tool_server.IMAGE_PENDING).exists()
    server.stop(timeout=10)
    client.close()
    assert service.failed_once and service.cancelled == service.submitted, "the second try went through"
    assert not (records / job_tool_server.IMAGE_PENDING).exists()


def test_fix2b_the_job_s_end_names_a_still_recorded_image_and_cancels_it(tmp_path):
    job_root = tmp_path / "job"
    (job_root / "records").mkdir(parents=True)
    operation = "job-image-" + "f" * 32
    pending = job_root / "records" / job_tool_server.IMAGE_PENDING
    pending.write_text(json.dumps({"operation_id": operation, "capsule_id": "w1"}))
    run = {"job_root": str(job_root), "records": str(job_root / "records")}
    fab._image_at_end(run, SimpleNamespace())  # No services: the row names it, for the next look.
    assert run["image_left"] == {"operation_id": operation, "capsule_id": "w1"} and "image_cancel" not in run
    registry = _Registry(SimpleNamespace(ok=True, result={}, error_code=None, error_message=None))
    fab._image_at_end(run, SimpleNamespace(_application_services=registry))
    assert run["image_cancel"] == "sent" and not pending.exists()
    assert registry.calls[0][2] == {"action": "cancel", "operation_id": operation}
