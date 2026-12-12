"""Step 1 slice 6 (side coder's places): a place that handles a failure itself now writes why, through the one shared
way (log_failure_note.note_failure, or failure_fields on a row the place already writes), and does nothing else
differently.

Two kinds of test. (1) The source of every file the side coder changed: each note_failure call sits in an except block
(or in the one shared error translator its except blocks call) as a statement of its own, its event type, words and
code are fixed literals, the error it gives is the block's own, and the error is used for nothing else (never its text:
only its class, its own `code` or an isinstance test). (2) Per pattern, a real AR function made to fail at its place:
it returns or keeps exactly what it did before, and the log gets one row whose failure block carries the place's code
and the error's class, never the error's text. The patterns' samples also cover the pieces: memory, pictures, models,
voice, music, video, start and stop.
"""
from __future__ import annotations

import ast
import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import log_failure_note, model_call_watch

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src" / "agent_rocko"
EVENT = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")
CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
SECRET = "do-not-log-this-text"  # The planted error text: it must never reach a row.

PLACED_FILES = (
    "comfy_application_services.py", "comfy_bridge.py", "comfy_completion_delivery.py", "comfy_extension_catalog.py",
    "comfy_placement.py", "comfy_private_supervisor.py", "component_application_services.py", "component_packs.py",
    "component_setup_jobs.py", "finished_media_application_services.py", "finished_media_runtime.py",
    "host_resource_pressure.py", "omni_application_services.py", "omni_cold_memory.py", "omni_private_worker.py",
    "omni_runtime_supervisor.py", "optional_preparation_retention.py", "optional_python_installation.py",
    "product_resource_policy.py", "production_stage_delivery.py", "resource_governed_native_process.py",
    "runtime_supervisor.py", "runtime_update_delivery.py", "runtime_update_jobs.py", "self_build_qualification.py",
    "speech_cache.py", "tts_application_services.py", "tts_transcription_operations.py",
    "verification_read_cache.py", "vme_application_services.py", "vme_audio_generation.py", "vme_beat_analysis.py",
    "vme_fluidsynth.py", "vme_project_store.py", "vme_render_runtime.py", "vme_speech_runtime.py",
    "vme_transcription.py",
)
# The shared error translators: every except block of these services ends in them, so the reason is written once there
# (at the fall-through for a type the service does not know), not at each block.
TRANSLATORS = {("comfy_application_services.py", "_translate"), ("finished_media_application_services.py", "_translate")}
# Errors collected under a lock and written after it: the error is the loop's own (review round, item 3).
DEFERRED = {("vme_render_runtime.py", "shutdown")}
# Damaged-row startup-resilience scanners and shared helper functions that receive a checked/stored error object
# directly instead of sitting syntactically inside an except block (Cycles 35-54).
CHECKED_ROW_HELPERS = {
    ("component_setup_jobs.py", "__init__"),
    ("component_setup_jobs.py", "_readable_rows"),
    ("component_setup_jobs.py", "_assert_cleanup_settled"),
    ("finished_media_runtime.py", "_restore_registered_sources"),
    ("product_resource_policy.py", "_legacy_upgrade_unobserved"),
    ("production_stage_delivery.py", "_note_damaged"),
    ("runtime_update_delivery.py", "scan_page"),
    ("runtime_update_jobs.py", "__init__"),
    ("runtime_update_jobs.py", "_note_unreadable"),
    ("runtime_update_jobs.py", "stop"),
    ("tts_application_services.py", "_note_history_unreadable"),
    ("vme_audio_generation.py", "reconcile_abandoned_resource_activities"),
    ("vme_beat_analysis.py", "reconcile_terminal_temporary_pcm"),
    ("vme_beat_analysis.py", "reconcile_abandoned_resource_activities"),
    ("vme_render_runtime.py", "_reconcile_abandoned_operations"),
    ("vme_speech_runtime.py", "_note_unreadable"),
}


class RecordingLog:
    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)
        return row


@pytest.fixture
def app_log(monkeypatch):
    log = RecordingLog()
    monkeypatch.setattr(model_call_watch, "_log", log)
    log_failure_note._places.clear()
    log_failure_note._codes.clear()
    yield log
    log_failure_note._places.clear()
    log_failure_note._codes.clear()


def _test_consts(tree):
    return {
        node.targets[0].id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    }


def _literal(node, consts=None):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if consts and isinstance(node, ast.Name) and node.id in consts:
        return consts[node.id]
    return None


def _parents(tree):
    parents = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    return parents


def _error_uses_are_typed(value, name):
    """The block's error appears in a fact only as getattr(error, "code"...) or isinstance(error, ...)."""
    for node in ast.walk(value):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) in {"getattr", "isinstance"} \
                and node.args and isinstance(node.args[0], ast.Name) and node.args[0].id == name:
            if node.func.id == "getattr" and _literal(node.args[1]) != "code":
                return False
            continue
        if isinstance(node, ast.Name) and node.id == name:
            parent_ok = False
            for call in ast.walk(value):
                if isinstance(call, ast.Call) and call.args and call.args[0] is node \
                        and getattr(call.func, "id", None) in {"getattr", "isinstance"}:
                    parent_ok = True
            if not parent_ok:
                return False
    return True


@pytest.mark.parametrize("name", PLACED_FILES)
def test_every_added_reason_is_fixed_and_sits_in_its_except_block(name):
    tree = ast.parse((SOURCE / name).read_text(encoding="utf-8"))
    consts = _test_consts(tree)
    parents = _parents(tree)
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "note_failure"]
    rows = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "failure_fields"]
    assert calls or rows, f"{name}: no reason written"
    for call in calls:
        where = f"{name}:{call.lineno}"
        assert isinstance(parents[call], ast.Expr), f"{where}: not a statement of its own"
        node, handler, function, loop = call, None, None, None
        while node in parents:
            node = parents[node]
            if handler is None and isinstance(node, ast.ExceptHandler):
                handler = node
            if loop is None and isinstance(node, ast.For):
                loop = node
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                function = node
                break
        if handler is None and (name, function.name) in DEFERRED:
            assert loop is not None, f"{where}: a deferred note walks the collected errors"
            error_name = next(target.id for target in ast.walk(loop.target) if isinstance(target, ast.Name)
                              and target.id == getattr(dict((k.arg, k.value) for k in call.keywords).get("error"), "id", None))
        elif handler is None and (name, function.name) in CHECKED_ROW_HELPERS:
            error_name = None
        elif handler is None:
            assert (name, function.name) in TRANSLATORS, f"{where}: outside an except block"
            error_name = function.args.args[0].arg
        else:
            assert handler.name is not None, f"{where}: the block does not name its error"
            error_name = handler.name
        assert len(call.args) == 2, f"{where}: event type and words, and nothing else positional"
        event, words = (_literal(argument, consts) for argument in call.args)
        assert event and EVENT.fullmatch(event), f"{where}: the event type is not a fixed identifier"
        if not (handler is None and (name, function.name) in CHECKED_ROW_HELPERS):
            assert words and words.strip().endswith("."), f"{where}: the words are not a fixed sentence"
        keywords = {keyword.arg: keyword.value for keyword in call.keywords}
        assert None not in keywords, f"{where}: **keywords hide what is written"
        assert _literal(keywords.get("component"), consts) and EVENT.fullmatch(_literal(keywords["component"], consts)), where
        code = keywords.get("code")
        codes = [_literal(code, consts)] if not isinstance(code, ast.IfExp) else [_literal(code.body, consts), _literal(code.orelse, consts)]
        assert all(value and CODE.fullmatch(value) for value in codes), f"{where}: no fixed code"
        if error_name is not None:
            assert isinstance(keywords.get("error"), ast.Name) and keywords["error"].id == error_name, \
                f"{where}: the error given is not the block's own"
        if "kind" in keywords:
            assert _literal(keywords["kind"]) in log_failure_note.failure_fields.__globals__["FAILURE_KINDS"], where
        for key, value in keywords.items():
            assert not isinstance(value, ast.JoinedStr), f"{where}: {key} is built text"
            if key not in {"error", "code"}:
                assert _error_uses_are_typed(value, error_name), f"{where}: {key} is made from the error"
        log = keywords.get("log")
        if log is not None:  # self.<log>, a local name, or getattr(<object>, "<log>", None): never an attribute that may be missing.
            assert (isinstance(log, ast.Name)
                    or (isinstance(log, ast.Attribute) and isinstance(log.value, ast.Name) and log.value.id == "self")
                    or (isinstance(log, ast.Call) and getattr(log.func, "id", None) == "getattr" and len(log.args) == 3
                        and isinstance(log.args[2], ast.Constant) and log.args[2].value is None)), \
                f"{where}: log= may raise over the original error"
        correlation = keywords.get("correlation")
        if correlation is not None:
            assert isinstance(correlation, ast.Dict), f"{where}: the correlation is not written out"
            assert all(key is None or _literal(key, consts) for key in correlation.keys), where
    for call in rows:
        where = f"{name}:{call.lineno}"
        keywords = {keyword.arg: keyword.value for keyword in call.keywords}
        assert _literal(keywords.get("words")) or (
            isinstance(keywords.get("words"), ast.BinOp)), f"{where}: failure_fields without fixed words takes the error's text"
        assert all(isinstance(part, ast.Constant) for part in ast.walk(keywords["words"])
                   if not isinstance(part, (ast.BinOp, ast.Add))), f"{where}: words are not literal"
        assert _literal(keywords.get("code")) and CODE.fullmatch(_literal(keywords["code"])), f"{where}: no fixed code"


def _one_row(log, *, code, error_class, kind=None):
    assert len(log.rows) == 1, log.rows
    row = log.rows[0]
    failure = row["details"]["failure"]
    assert (failure["code"], failure.get("error_class")) == (code, error_class)
    if kind is not None:
        assert failure["kind"] == kind
    assert row["level"] == "WARNING"
    assert SECRET not in repr(row)
    return row


# P1, swallow and carry on (memory): the page-cache hint refused; the call still answers False, as before.
def test_p1_a_refused_cache_hint_still_answers_false_and_says_why(app_log, monkeypatch):
    from agent_rocko import verification_read_cache

    def refuse(*_args):
        raise OSError(SECRET)

    monkeypatch.setattr(os, "posix_fadvise", refuse, raising=False)
    monkeypatch.setattr(os, "POSIX_FADV_DONTNEED", 4, raising=False)
    assert verification_read_cache.release_consumed_read_cache(3, 0, 4096) is False
    _one_row(app_log, code="verification.cache_release_failed", error_class="OSError", kind="resource")


# P2, catch and return a default (start and stop; music): the default answer stays, the reason is written.
def test_p2_an_unreadable_memory_figure_still_reads_zero_and_says_why(app_log, monkeypatch):
    from agent_rocko.runtime_supervisor import AgentRockoRuntimeSupervisor

    def unreadable(self, *args, **kwargs):
        raise OSError(SECRET)

    monkeypatch.setattr(Path, "read_text", unreadable)
    assert AgentRockoRuntimeSupervisor._available_memory_mb() == 0
    _one_row(app_log, code="runtime.meminfo_unreadable", error_class="OSError")


def test_p2_an_unreadable_music_file_is_still_not_audio_and_says_why(app_log, tmp_path):
    from agent_rocko.omni_application_services import _wav_signature

    assert _wav_signature(tmp_path / "missing.wav") is False
    _one_row(app_log, code="omni.minimax_output_unreadable", error_class="FileNotFoundError")


# P3, an in-memory failure list (models): the list keeps its entry; the row says why, with the job's ID.
def test_p3_an_undelivered_update_notice_stays_listed_and_is_written(app_log):
    from agent_rocko.runtime_update_delivery import RuntimeUpdateDelivery

    row = SimpleNamespace(document_schema="components.runtime-update", document_id="job-1", revision=1,
                          document={"chat_delivery_origin": {"capsule_id": "c"}, "state": "completed"})
    checked_row = SimpleNamespace(snapshot=row, document_id=row.document_id, error=None)
    store = SimpleNamespace(enumerate_current=lambda **_: [row],
                            enumerate_current_checked=lambda **_: [checked_row])
    delivery = RuntimeUpdateDelivery(SimpleNamespace(controller=SimpleNamespace(fabric=None)),
                                     SimpleNamespace(store=store), None)

    def broken(_controller, _row):
        raise ValueError(SECRET)

    delivery._deliver = broken
    import agent_rocko.runtime_update_delivery as module
    if "completed" not in module._STATES:
        row.document["state"] = sorted(module._STATES)[0]
    assert delivery.scan_page() is False
    assert list(delivery.failures) == [("job-1", "ValueError")]
    written = _one_row(app_log, code="runtime_update.notice_not_delivered", error_class="ValueError")
    assert written["correlation"] == {"job_id": "job-1"}


# P4, a result counted with no reason (voice): the count stays, each failed file says why.
def test_p4_a_speech_cache_file_that_will_not_go_is_counted_and_written(app_log, tmp_path, monkeypatch):
    from agent_rocko.speech_cache import maintain_speech_cache

    (tmp_path / "tts" / "tmp").mkdir(parents=True)
    for name in ("a.wav", "b.wav"):
        (tmp_path / "tts" / "tmp" / name).write_bytes(b"RIFF")
    review = maintain_speech_cache(tmp_path)
    assert review["files"] == 2

    def refuse(self, *args, **kwargs):
        raise PermissionError(SECRET)

    monkeypatch.setattr(Path, "unlink", refuse)
    result = maintain_speech_cache(tmp_path, review_id=review["review_id"])
    assert (result["failed_files"], result["complete"]) == (review["files"], False)
    # Each file keeps its own row: its token is a digest of its place in the cache, never its name.
    assert [row["details"]["failure"]["code"] for row in app_log.rows] == ["speech.cache_file_not_removed"] * 2
    tokens = {row["correlation"]["file"] for row in app_log.rows}
    assert len(tokens) == 2 and all(len(token) == 16 for token in tokens)
    assert "a.wav" not in repr(app_log.rows) and SECRET not in repr(app_log.rows)


# P5, catch and raise another error (pictures): the person still gets the same generic error; the cause's class is
# written once, at the translator's fall-through; a known error type writes nothing.
def test_p5_an_unknown_picture_failure_still_answers_internal_and_writes_its_class(app_log):
    from agent_rocko.comfy_application_services import _translate

    class StrangeFailure(Exception):
        pass

    translated = _translate(StrangeFailure(SECRET))
    assert translated.code == "comfy.internal_failure"
    _one_row(app_log, code="comfy.internal_failure", error_class="StrangeFailure")
    app_log.rows.clear()
    log_failure_note._places.clear()  # A fresh minute: the repeat guard must not hide a row here.
    log_failure_note._codes.clear()
    assert _translate(ValueError("a bad field")).code == "comfy.invalid_request"
    assert app_log.rows == []


# P2 with the place's own log (video): a frame that cannot be checked is still refused; the row goes to that log.
def test_p2_an_uncheckable_frame_is_still_refused_and_written_to_the_runtime_log(app_log):
    from agent_rocko.finished_media_runtime import FinishedMediaRuntime

    own = RecordingLog()

    def missing(_artifact_id):
        raise KeyError(SECRET)

    runtime = SimpleNamespace(artifact_store=SimpleNamespace(require=missing), operation_log=own)
    assert FinishedMediaRuntime.owned_completed_image(runtime, "owner-1", "artifact-1") is False
    assert app_log.rows == []
    row = _one_row(own, code="media.owned_image_check_failed", error_class="KeyError")
    assert row["correlation"] == {"artifact_id": "artifact-1"}


# P7, a row the place already writes gains the block (models): one row, not two, with its reason.
def test_p7_the_release_sweep_row_gains_its_reason(app_log):
    from agent_rocko.runtime_update_jobs import RuntimeUpdateJobs

    own = RecordingLog()

    def broken():
        raise RuntimeError(SECRET)

    jobs = SimpleNamespace(latest_releases=None, keep_superseded=broken, operation_log=own)
    RuntimeUpdateJobs._sweep(jobs, SimpleNamespace(is_set=lambda: False))
    assert app_log.rows == []
    row = _one_row(own, code="components.superseded_release.sweep_failed", error_class="RuntimeError")
    assert row["details"]["failure_type"] == "RuntimeError" and row["event_type"] == "components.superseded_release.sweep_failed"


# No app log (tests, tools, a worker process): nothing is written and the place behaves the same.
def test_no_log_installed_writes_nothing_and_changes_nothing(monkeypatch, tmp_path):
    from agent_rocko.omni_application_services import _wav_signature

    monkeypatch.setattr(model_call_watch, "_log", None)
    assert _wav_signature(tmp_path / "missing.wav") is False


@pytest.mark.parametrize("name", PLACED_FILES)
def test_every_changed_module_still_imports(name):
    import importlib

    assert importlib.import_module("agent_rocko." + name[:-3])


# The request row of the TTS client is written inside its except blocks: a log that cannot be written leaves the
# request's own error (with its retry-safety flag) raised, never an OSError of the log's.
def test_a_failing_log_leaves_the_original_tts_error_raised(tmp_path):
    import socket

    from agent_rocko.operation_debug_log import OperationDebugLog
    from agent_rocko.tts_private_api import TtsPrivateApiClient, TtsPrivateApiError

    class BrokenLog(OperationDebugLog):
        def emit(self, **_row):
            raise OSError(SECRET)

    with socket.socket() as probe:  # A loopback port with nothing listening: the request fails to connect.
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    client = TtsPrivateApiClient(f"http://127.0.0.1:{port}", {"X-Test": "1"}, timeout_seconds=2,
                                 operation_log=BrokenLog(tmp_path / "logs"))
    with pytest.raises(TtsPrivateApiError) as raised:
        client.request_json("POST", "/v1/jobs", payload={})
    assert raised.value.ambiguous is True and SECRET not in str(raised.value)


# Row 23 (auditor's decision): no NVIDIA tool is a host without a GPU, not a failure; a probe that ran and failed is.
@pytest.mark.parametrize(("raised", "rows"), [(FileNotFoundError, 0), (RuntimeError, 1)])
def test_a_missing_gpu_tool_writes_nothing_and_a_failed_probe_writes_its_reason(app_log, tmp_path, raised, rows):
    from agent_rocko.product_resource_policy import observe_product_host_capacity

    def probe():
        raise raised(SECRET)

    observe_product_host_capacity(cgroup_root=str(tmp_path), gpu_observer=probe)
    assert len(app_log.rows) == rows
    if rows:
        _one_row(app_log, code="resources.gpu_probe_failed", error_class="RuntimeError")


# Review round (1): a busy chat lease is the scan's normal answer (tried again next scan): no failure row; the in-memory
# list keeps the entry exactly as before.
def test_a_busy_chat_lease_writes_no_failure_row(app_log):
    from agent_rocko.harness_event_store import HarnessExecutionLeaseUnavailable
    from agent_rocko.runtime_update_delivery import RuntimeUpdateDelivery

    row = SimpleNamespace(document_schema="components.runtime-update", document_id="job-1", revision=1,
                          document={"chat_delivery_origin": {"capsule_id": "c"}, "state": "completed"})
    checked_row = SimpleNamespace(snapshot=row, document_id=row.document_id, error=None)
    delivery = RuntimeUpdateDelivery(SimpleNamespace(controller=SimpleNamespace(fabric=None)),
                                     SimpleNamespace(store=SimpleNamespace(
                                         enumerate_current=lambda **_: [row],
                                         enumerate_current_checked=lambda **_: [checked_row])), None)

    def busy(_controller, _row):
        raise HarnessExecutionLeaseUnavailable("busy")

    delivery._deliver = busy
    assert delivery.scan_page() is False
    assert list(delivery.failures) == [("job-1", "HarnessExecutionLeaseUnavailable")]
    assert app_log.rows == []


# Review round (1): a person's Stop or a revoked grant reaches the production stage as a PermissionError: saved as
# blocked as before, no failure row; any other error still writes its row.
@pytest.mark.parametrize(("raised", "rows"), [(PermissionError, 0), (RuntimeError, 1)])
def test_a_stopped_production_writes_no_failure_row(app_log, raised, rows):
    import threading

    from agent_rocko.production_stage_delivery import ProductionStageDelivery

    saved_states = []

    def deliver_one(*_args, **_kwargs):
        raise raised(SECRET)

    notice = SimpleNamespace(as_dict=lambda: {"stage": {"production_id": "production-1"}})
    stage = SimpleNamespace(
        deliver_one=deliver_one, failures=[], _lock=threading.Lock(), _thread=object(),
        producer=SimpleNamespace(store=SimpleNamespace(load=lambda document_id: document_id)),
        _save_delivery=lambda saved, **kwargs: saved_states.append(kwargs),
        workflow=SimpleNamespace(delivery=SimpleNamespace(wake=lambda: None)))
    ProductionStageDelivery._run(stage, SimpleNamespace(document_id="doc-1"), notice, False)
    assert stage.failures == [{"production_id": "production-1", "error_type": raised.__name__}]
    assert saved_states == ([{"state": "blocked", "reason": "PermissionError"}] if raised is PermissionError else [])
    assert len(app_log.rows) == rows
    if rows:
        _one_row(app_log, code="production.stage_delivery_failed", error_class="RuntimeError")


# Review round (1): a size wired to another node is a link (a list), the ordinary graph: no row; a value that is there
# and unreadable still is. The estimate falls back the same way in both.
def test_a_linked_video_size_writes_no_row_and_an_unreadable_one_does(app_log):
    from agent_rocko.comfy_placement import _humo_runtime_overhead_mb

    def graph(width):
        return {"1": {"class_type": "WanHuMoImageToVideo", "inputs": {"width": width, "height": 480, "length": 49}}}

    assert _humo_runtime_overhead_mb(graph(["7", 0])) == _humo_runtime_overhead_mb(graph("wide"))
    assert len(app_log.rows) == 1
    _one_row(app_log, code="comfy.humo_size_unreadable", error_class="ValueError")


# Review round (3): the render shutdown writes its rows after it lets go of the condition lock; it still raises as before.
def test_render_shutdown_writes_after_releasing_its_lock(app_log):
    import threading

    from agent_rocko.vme_render_runtime import VmeProjectRenderRuntime, VmeRenderRuntimeError

    condition = threading.Condition()
    held = []

    class OwnLog(RecordingLog):
        def emit(self, **row):
            held.append(condition._is_owned())
            return super().emit(**row)

    def unreadable(_document_id):
        raise OSError(SECRET)

    own = OwnLog()
    runtime = SimpleNamespace(
        _condition=condition, _accepting=True, _queued={"op-1": SimpleNamespace(operation_id="op-1", kind="render")},
        _queue=[], _active={}, _worker=None, _worker_failure_type=None, operation_log=own,
        operations=SimpleNamespace(store=SimpleNamespace(load=unreadable), _document_id=lambda operation_id: operation_id))
    with pytest.raises(VmeRenderRuntimeError):
        VmeProjectRenderRuntime.shutdown(runtime, timeout_seconds=0)
    assert held == [False]
    row = _one_row(own, code="vme.render.shutdown_transition_failed", error_class="OSError")
    assert row["correlation"] == {"operation_id": "op-1"}


# Review round (6): a successful TTS call with a log that cannot be written still answers (accepted by the auditor:
# a diagnostic row that cannot be written does not fail the call it describes).
def test_a_successful_tts_call_still_answers_with_a_broken_log(tmp_path):
    import http.server
    import threading

    from agent_rocko.operation_debug_log import OperationDebugLog
    from agent_rocko.tts_private_api import TtsPrivateApiClient

    class BrokenLog(OperationDebugLog):
        def emit(self, **_row):
            raise OSError(SECRET)

    class Answer(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Answer)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = TtsPrivateApiClient(f"http://127.0.0.1:{server.server_address[1]}", {"X-Test": "1"},
                                     timeout_seconds=5, operation_log=BrokenLog(tmp_path / "logs"))
        assert dict(client.request_json("GET", "/health")) == {"ok": True}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


# Review check 2: each unreadable project keeps its own row in one listing (a digest of its name, never the name).
def test_two_unreadable_projects_in_one_listing_give_two_rows(app_log, tmp_path):
    from agent_rocko.vme_project_store import AgentRockoVmeProjectStore

    store = AgentRockoVmeProjectStore(tmp_path)
    store.list_projects()
    for name in ("alpha", "beta"):
        (store.named_root / name).mkdir(parents=True)
        (store.named_root / name / "project.json").write_bytes(b"{" + SECRET.encode())
    listed = store.list_projects()
    assert [row["state"] for row in listed["projects"] if row["kind"] == "named"] == ["unavailable", "unavailable"]
    unreadable = [row for row in app_log.rows if row["event_type"] == "vme.project_unreadable"]
    assert len(unreadable) == 2
    assert len({row["correlation"]["project"] for row in unreadable}) == 2
    assert "alpha" not in repr(unreadable) and SECRET not in repr(app_log.rows)
