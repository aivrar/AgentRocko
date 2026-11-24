"""Road line 4, step 4a: AR's creative tools inside a CLI job. A real child process speaks MCP through the real bridge
and the real socket (and, where AR's sandbox can run, from inside a real job sandbox); AR's services are a stand-in
(no GPU, no Comfy) that answers like comfy.manage, comfy.workflows and artifacts.content. The rules: the existing
actions only, Full auto for the submit only, the job's own capsule as caller, only this submit's own output, the file
inside the copy, the right kind of bytes, plain refusals, and the server's own run cancelled when the job stops, runs
out of time, cancels the call or goes away."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import select
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from agent_rocko import job_tool_server as tools
from agent_rocko.cli_job_sandbox import TOOLS_BRIDGE, TOOLS_SOCKET, JobSandbox
from agent_rocko.job_tool_server import JobToolServer
from agent_rocko.task_execution_authorization import _CREATIVE_RECIPE_INDEX_V33

BRIDGE = Path(tools.__file__).with_name("job_tool_bridge.py")
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
BIG_PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 6000  # About 1.5 MB: two content ranges.
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
PLAN = {"nodes": [{"key": "text", "class": "CLIPTextEncode", "params": {"text": "a red kite over hills"}},
                  {"key": "save", "class": "SaveImage", "params": {"filename_prefix": "job"}}],
        "connections": [{"from": "text.CONDITIONING", "to": "save.images"}]}
ALLOWED = {("comfy.manage", "instances"), ("comfy.manage", "node_search"), ("comfy.workflows", "compile"),
           ("comfy.workflows", "submit"), ("comfy.workflows", "wait"), ("comfy.workflows", "status"),
           ("comfy.workflows", "cancel"), ("artifacts.content", None)}


class Refusal(Exception):
    """Like ApplicationServiceError: a code and a message."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


ADMISSION = Refusal("comfy.conflict", "Comfy workflow resource admission failed: GPU 0 holds a loaded model")


class Service:
    """The stand-in for AR's services, with their reply shapes. `waits` bounded waits pass before the run ends."""

    def __init__(self, data=PNG, waits=0, forever=False, instances=("comfy-a",), compile_error=None,
                 submit_error=None, final="completed", other_operation=False, bad_digest=False, nodes=None):
        self.waits, self.forever, self.instances = waits, forever, instances
        self.compile_error, self.submit_error, self.final = compile_error, submit_error, final
        self.other_operation, self.bad_digest, self.nodes = other_operation, bad_digest, nodes
        self.artifacts = {"art-own": data, "art-other": PNG}
        self.calls, self.principals, self.submitted, self.cancelled, self.read = [], set(), [], [], []
        self.lock = threading.Lock()

    def _operation(self, identity, state, receipt=None):
        return {"operation_id": "someone-else" if self.other_operation and receipt else identity, "state": state,
                "final_receipt": receipt}

    def __call__(self, principal, capability, payload, timeout):
        assert 0 < timeout <= 30
        action = payload.get("action")
        with self.lock:
            self.principals.add(principal)
            self.calls.append((capability, action))
        if capability == "comfy.manage" and action == "instances":
            return {"instances": [{"instance_id": item, "generation": "g1"} for item in self.instances]}
        if capability == "comfy.manage" and action == "node_search":
            assert payload["instance_id"] == "comfy-a" and payload["include_schema"] is True
            nodes = self.nodes if self.nodes is not None else [
                {"class_type": "KSampler", "input_names": {"required": ["seed", "steps"]}, "output_types": ["LATENT"]}]
            return {"nodes": nodes, "has_more": False}
        if capability == "comfy.workflows" and action == "compile":
            assert payload["plan"] == PLAN and payload["instance_id"] == "comfy-a"
            if self.compile_error:
                raise self.compile_error
            return {"workflow": {}, "instance": {"instance_id": "comfy-a"}, "submits_workflow": False}
        if capability == "comfy.workflows" and action == "submit":
            if self.submit_error:
                raise self.submit_error
            assert payload["plan"] == PLAN and payload["idempotency_key"] == payload["operation_id"]
            self.submitted.append(payload["operation_id"])
            return {"operation": self._operation(payload["operation_id"], "queued")}
        if capability == "comfy.workflows" and action == "wait":
            assert payload["operation_id"] == self.submitted[-1] and payload["timeout_seconds"] >= 1
            time.sleep(0.2)
            if self.forever or self.waits > 0:
                self.waits -= 1
                return {"operation": self._operation(payload["operation_id"], "active"), "refresh_required": False}
            return {"operation": self._operation(payload["operation_id"], "active"), "refresh_required": True}
        if capability == "comfy.workflows" and action == "status":
            assert payload["refresh"] is True
            return {"operation": self._operation(payload["operation_id"], self.final,
                                                 {"artifact_ids": ["art-own", "art-other"]})}
        if capability == "comfy.workflows" and action == "cancel":
            self.cancelled.append(payload["operation_id"])
            return {"operation": self._operation(payload["operation_id"], "cancel_requested")}
        if capability == "artifacts.content":
            assert set(payload) <= {"artifact_id", "start", "end_exclusive"}
            data = self.artifacts[payload["artifact_id"]]
            start = payload["start"]
            end = payload.get("end_exclusive", min(start + 1024 * 1024, len(data)))
            assert end <= len(data) and end - start <= 1024 * 1024  # The service's own bounds.
            self.read.append((payload["artifact_id"], start))
            digest = hashlib.sha256(data + (b"x" if self.bad_digest else b"")).hexdigest()
            return {"artifact_id": payload["artifact_id"], "sha256": digest, "start": start, "end_exclusive": end,
                    "size_bytes": len(data), "content_encoding": "base64",
                    "content": base64.b64encode(data[start:end]).decode()}
        raise AssertionError(f"not an action a job may reach: {capability} {action}")


def _server(tmp_path, service, *, full_auto=True, deadline=60.0, rows=None, capsule="job-capsule-1", asked=None):
    copy = tmp_path / "copy"
    copy.mkdir(exist_ok=True)
    run = tmp_path / "run"
    run.mkdir(exist_ok=True)

    def authorize(capability, action, operation, payload):
        if asked is not None:
            asked.append((capability, action))
        return full_auto
    return JobToolServer(run / "tools.sock", capsule_id=capsule, copy=copy, deadline=time.monotonic() + deadline,
                         service=service, authorize=authorize,
                         record=None if rows is None else (lambda kind, row: rows.append((kind, row))))


class Client:
    """A CLI's side: a real bridge child process, one MCP line each way."""

    def __init__(self, command):
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.next_id = 0

    def send(self, message):
        self.process.stdin.write(json.dumps(message).encode() + b"\n")
        self.process.stdin.flush()

    def request(self, method, params=None):
        self.next_id += 1
        self.send({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}})
        return self.next_id

    def answer(self, limit=30.0):
        ready, _, _ = select.select([self.process.stdout], [], [], limit)  # A fault never hangs the run.
        assert ready, f"no answer within {limit} s"
        line = self.process.stdout.readline()
        assert line, self.process.stderr.read().decode(errors="replace")
        return json.loads(line)

    def call(self, method, params=None):
        identity = self.request(method, params)
        reply = self.answer()
        assert reply["id"] == identity
        return reply

    def close(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait(10)


def _client(server):
    client = Client([sys.executable, "-I", str(BRIDGE), str(server.socket_path)])
    assert client.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                      "clientInfo": {"name": "test", "version": "1"}})["result"]["protocolVersion"] \
        == "2025-06-18"
    client.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    return client


def _tool(client, name, arguments):
    result = client.call("tools/call", {"name": name, "arguments": arguments})["result"]
    return result["isError"], result["content"][0]["text"]


def _image(client, file="images/hero.png", **extra):
    return _tool(client, "image_generate", {"plan": PLAN, "file": file, **extra})


def _one(tmp_path, service, **options):
    with _server(tmp_path, service, **options) as server:
        client = _client(server)
        try:
            return _image(client)
        finally:
            client.close()


def test_a_real_child_reads_nodes_and_saves_its_own_runs_image_into_the_copy_as_the_jobs_capsule(tmp_path):
    rows, asked, service = [], [], Service(data=BIG_PNG, waits=2)
    with _server(tmp_path, service, rows=rows, asked=asked) as server:
        client = _client(server)
        try:
            listed = client.call("tools/list")["result"]["tools"]
            assert [tool["name"] for tool in listed] == ["image_nodes", "image_generate"]
            error, nodes = _tool(client, "image_nodes", {"query": "KSampler"})
            assert not error and json.loads(nodes)["nodes"][0]["class_type"] == "KSampler"
            error, words = _image(client)
        finally:
            client.close()
    assert not error and words == f"Saved a PNG image ({len(BIG_PNG) // 1024} KB) at images/hero.png.", words
    assert (tmp_path / "copy" / "images" / "hero.png").read_bytes() == BIG_PNG
    assert service.principals == {"capsule/job-capsule-1"} and set(service.calls) <= ALLOWED
    assert asked == [("comfy.workflows", "submit")]  # Only the submit asks the grant.
    assert service.read == [("art-own", 0), ("art-own", 1024 * 1024)]  # Its own first output, in two ranges.
    assert [kind for kind, _ in rows] == ["job_tools.nodes", "job_tools.image"]
    assert rows[1][1]["outcome"] == "made" and rows[1][1]["bytes"] == len(BIG_PNG)
    assert "hero" not in json.dumps(rows) and "kite" not in json.dumps(rows)  # No paths, no prompts.
    assert not [name for name in os.listdir(tmp_path / "copy" / "images") if name.endswith(".tmp")]


@pytest.mark.skipif(not JobSandbox.available() or os.geteuid() != 0,
                    reason="the job sandbox needs Linux, bwrap and AR's root service user")
def test_a_the_same_call_from_inside_a_real_job_sandbox_through_the_bound_socket_and_bridge(tmp_path):
    import socket as sockets
    copy, job_root = tmp_path / "copy", tmp_path / "job"
    copy.mkdir()
    box = JobSandbox(provider="codex", copy=copy, job_root=job_root, job_tools=True)
    box.prepare()
    proxy = sockets.socket(sockets.AF_UNIX, sockets.SOCK_STREAM)
    proxy.bind(str(box.proxy_socket))  # The proxy's place must exist to be bound; no proxy is needed here.
    service = Service()
    server = JobToolServer(box.tools_socket, capsule_id="job-capsule-2", copy=copy, deadline=time.monotonic() + 60,
                           service=service, authorize=lambda capability, action, operation, payload: True)
    server.start()
    try:
        client = Client([*box.bwrap_prefix(), sys.executable, "-I", TOOLS_BRIDGE])
        try:
            assert client.call("initialize", {"protocolVersion": "2025-11-25"})["result"]["serverInfo"]["name"] \
                == "agent-rocko-job-tools"
            error, words = _image(client)
        finally:
            client.close()
    finally:
        server.stop()
        proxy.close()
        box.remove()
    assert not error, words
    assert (copy / "images" / "hero.png").read_bytes() == PNG
    assert service.principals == {"capsule/job-capsule-2"}


def test_the_sandbox_binds_the_tool_socket_and_bridge_only_for_a_job_with_tools(tmp_path):
    copy = tmp_path / "copy"
    copy.mkdir()
    plain = JobSandbox(provider="codex", copy=copy, job_root=tmp_path / "a")
    tooled = JobSandbox(provider="codex", copy=copy, job_root=tmp_path / "b", job_tools=True)
    assert TOOLS_SOCKET not in plain.bwrap_prefix() and TOOLS_BRIDGE not in plain.bwrap_prefix()
    args = tooled.bwrap_prefix()
    assert args[args.index(TOOLS_SOCKET) - 2:args.index(TOOLS_SOCKET) + 1] == [
        "--bind", str(tooled.tools_socket), TOOLS_SOCKET]
    assert args[args.index(TOOLS_BRIDGE) - 2:args.index(TOOLS_BRIDGE) + 1] == [
        "--ro-bind", str(BRIDGE), TOOLS_BRIDGE]
    after = tooled.bwrap_prefix(after_job=True)
    assert TOOLS_SOCKET not in after and TOOLS_BRIDGE not in after  # AR's own after-job git calls no tools.


def test_the_tool_descriptions_carry_rockos_own_recipe_words_cut_to_the_clis_steps():
    words = tools.RECIPE_WORDS
    for piece in ("Use exact installed node/model schemas", "Use short subject-first prompts",
                  "submit the same named-socket plan"):
        assert piece in words and piece in _CREATIVE_RECIPE_INDEX_V33
    assert "comfy-sd15" not in words and "comfy-private-start" not in words  # Steps the CLI cannot take.
    assert words in tools._NODES["description"] and words in tools._IMAGE["description"]


def test_without_full_auto_the_tool_says_so_and_submits_nothing(tmp_path):
    rows, service = [], Service()
    error, words = _one(tmp_path, service, full_auto=False, rows=rows)
    assert error and words.startswith("Needs Full auto:") and "without the image" in words
    assert service.submitted == [] and not (tmp_path / "copy" / "images").exists()
    assert rows[0][1]["outcome"] == "needs_full_auto"


def test_a_plan_that_does_not_compile_comes_back_with_the_compilers_words_at_no_effect(tmp_path):
    asked, service = [], Service(compile_error=Refusal("comfy.plan_invalid", "Unknown node class: KSamplr"))
    error, words = _one(tmp_path, service, asked=asked)
    assert error and words.startswith("The plan did not compile: Unknown node class: KSamplr")
    assert asked == [] and service.submitted == [] and service.cancelled == []


def test_comfyui_not_running_is_said_plainly_by_both_tools(tmp_path):
    service = Service(instances=())
    with _server(tmp_path, service) as server:
        client = _client(server)
        try:
            nodes = _tool(client, "image_nodes", {"query": "KSampler"})
            image = _image(client)
        finally:
            client.close()
    assert nodes == (True, tools.NOT_RUNNING) and image == (True, tools.NOT_RUNNING)
    assert tools.NOT_RUNNING.startswith("ComfyUI is not running")  # imgfix2: no start offered here (start_comfy).
    assert service.submitted == []


def test_a_refused_gpu_is_said_plainly(tmp_path):
    error, words = _one(tmp_path, Service(submit_error=ADMISSION))
    assert error and words == "GPU busy: a local model is loaded. Finish the work without the image."


def test_only_its_own_runs_output_is_read_never_another_run_or_an_id_the_cli_names(tmp_path):
    service = Service(other_operation=True)
    with _server(tmp_path, service) as server:
        client = _client(server)
        try:
            other = _image(client)
            named = _image(client, artifact_id="art-other")
        finally:
            client.close()
    assert other == (True, tools.FAILED) and named[0] and "plan and file only" in named[1]
    assert service.read == [] and not (tmp_path / "copy" / "images").exists()


def test_bytes_that_do_not_match_the_services_digest_are_not_saved(tmp_path):
    error, words = _one(tmp_path, Service(bad_digest=True))
    assert (error, words) == (True, tools.FAILED) and not (tmp_path / "copy" / "images").exists()


def test_a_failed_run_is_said_plainly_and_not_cancelled_again(tmp_path):
    service = Service(final="failed")
    error, words = _one(tmp_path, service)
    assert (error, words) == (True, tools.FAILED) and service.cancelled == []


def test_stopping_the_job_cancels_the_servers_own_run_and_answers_the_call(tmp_path):
    service = Service(forever=True)
    server = _server(tmp_path, service)
    server.start()
    client = _client(server)
    try:
        threading.Timer(1.0, server.stop).start()
        error, words = _image(client)
    finally:
        client.close()
        server.stop()
    assert error and words == tools.STOPPED
    assert service.cancelled == [service.submitted[0]]


def test_a_job_cut_short_mid_image_cancels_it(tmp_path):
    service = Service(forever=True)
    with _server(tmp_path, service) as server:
        client = _client(server)
        client.request("tools/call", {"name": "image_generate", "arguments": {"plan": PLAN, "file": "kite.png"}})
        ends = time.monotonic() + 10
        while not service.submitted and time.monotonic() < ends:
            time.sleep(0.05)
        closed = time.monotonic()
        client.close()  # The CLI's process, and with it the bridge, is gone.
        while not service.cancelled and time.monotonic() < closed + 5:
            time.sleep(0.05)
        heard = list(service.cancelled)  # Before the server stops: its own stop would cancel too.
    assert heard == [service.submitted[0]]


def test_the_cli_cancelling_the_call_cancels_the_image(tmp_path):
    service = Service(forever=True)
    with _server(tmp_path, service) as server:
        client = _client(server)
        try:
            identity = client.request("tools/call", {"name": "image_generate",
                                                     "arguments": {"plan": PLAN, "file": "kite.png"}})
            time.sleep(0.5)
            client.send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": identity}})
            reply = client.answer(limit=5)  # Its deadline is a minute away: only the cancel ends it this soon.
        finally:
            client.close()
    assert reply["id"] == identity and reply["result"]["isError"]
    assert reply["result"]["content"][0]["text"] == tools.STOPPED
    assert service.cancelled == [service.submitted[0]]


def test_the_jobs_deadline_ends_and_cancels_the_image(tmp_path):
    service = Service(forever=True)
    with _server(tmp_path, service, deadline=2.0) as server:
        client = _client(server)
        try:
            started = time.monotonic()
            error, words = _image(client)
            elapsed = time.monotonic() - started
        finally:
            client.close()
    assert error and words == tools.TIME_UP and elapsed < 5
    assert service.cancelled == [service.submitted[0]]


@pytest.mark.parametrize("file", ["../outside.png", "/tmp/abs.png", ".git/hooks.png", "a.gif", "a/./b.png",
                                  "a//b.png", "dir\\x.png", "", ".png", "images/"])
def test_only_a_plain_relative_image_path_inside_the_copy_is_taken(tmp_path, file):
    service = Service()
    with _server(tmp_path, service) as server:
        client = _client(server)
        try:
            error, words = _image(client, file=file)
        finally:
            client.close()
    assert error and words.startswith("file must be a relative path"), words
    assert service.submitted == [] and not (tmp_path / "outside.png").exists()


def test_a_link_in_the_path_is_never_followed(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    service = Service()
    server = _server(tmp_path, service)
    (tmp_path / "copy" / "linked").symlink_to(outside, target_is_directory=True)
    (tmp_path / "copy" / "taken.png").symlink_to(outside / "taken.png")
    with server:
        client = _client(server)
        try:
            folder = _image(client, file="linked/x.png")
            place = _image(client, file="taken.png")
        finally:
            client.close()
    assert folder[0] and "not a plain folder" in folder[1]
    assert place[0] and "not a plain file" in place[1]
    assert os.listdir(outside) == []


@pytest.mark.parametrize("data,words", [(JPG, "AR made a JPEG image"), (b"GIF89a" + b"\x00" * 64, "not a PNG"),
                                        (PNG + b"\x00" * tools.JOB_IMAGE_MAX_BYTES, "larger than 8 MB")],
                         ids=["wrong_kind", "not_an_image", "too_large"])  # Short ids reach children's environment.
def test_bytes_of_the_wrong_kind_or_size_are_not_saved(tmp_path, data, words):
    service = Service(data=data)
    error, said = _one(tmp_path, service)
    assert error and words in said and not (tmp_path / "copy" / "images").exists()
    if words.startswith("larger"):
        assert service.read == [("art-own", 0)]  # Refused at its stated size, not read through.


def test_the_node_answer_is_kept_short(tmp_path):
    big = [{"class_type": f"Node{index}", "input_schema": {"x": "y" * 4000}} for index in range(8)]
    with _server(tmp_path, Service(nodes=big)) as server:
        client = _client(server)
        try:
            error, words = _tool(client, "image_nodes", {"query": "Node"})
        finally:
            client.close()
    answer, _, note = words.partition("\n")
    assert not error and len(answer) <= tools.MAX_NODES_ANSWER_CHARS and json.loads(answer)["more_matched"]
    assert 0 < len(json.loads(answer)["nodes"]) < 8 and note.startswith("More nodes matched")


@pytest.mark.parametrize("capsule", ["", "user", "capsule/x", "a/b"])
def test_the_caller_is_always_the_jobs_own_capsule(tmp_path, capsule):
    with pytest.raises(ValueError):
        _server(tmp_path, Service(), capsule=capsule)


def test_one_image_at_a_time_per_job(tmp_path):
    service = Service(waits=15)
    with _server(tmp_path, service) as server:
        first, second = _client(server), _client(server)
        try:
            first.request("tools/call", {"name": "image_generate", "arguments": {"plan": PLAN, "file": "a.png"}})
            ends = time.monotonic() + 10
            while not service.submitted and time.monotonic() < ends:
                time.sleep(0.05)
            error, words = _image(second, file="b.png")
            done = first.answer()
        finally:
            first.close()
            second.close()
    assert error and words == tools.ONE_AT_A_TIME
    assert not done["result"]["isError"] and len(service.submitted) == 1
