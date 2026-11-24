"""sw23 and sw23b (the user's decision 1 of 11-16: a stop action for the speech service; the forced stop on the user's
word of 11-17). tts.manage action stop ends only the speech gateway, so a later connect is a normal first start. By
default it is refused while any worker is registered, while another speech effect is in flight, or when the gateway's
workers can't be read within a short limit; force with confirmation "stop:force" stops anyway through the gateway's
own shutdown. The gateway here is the supervisor's own lifecycle fixture: a real child process under real containment
and lifecycle stores, answering /api/workers from a file, made to hang on it, or to hold a load in flight."""
from __future__ import annotations

import json
import socket
import threading
import time

import pytest

from agent_rocko.application_services import (
    ApplicationServiceRegistry, declare_application_service_catalog, load_application_service_catalog,
)
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.runtime_supervisor import SpeechProcessesSurvived
from agent_rocko.tts_application_services import TTS_MANAGE_ACTIONS, build_tts_application_service_bindings

from .test_runtime_supervisor_lifecycle import _runtime
from .test_service_actions_before_card import _entries, _tools
from .test_tts_application_services import _context

GET = '''if self.path == "/api/workers":
            import time
            with open(token_path.parent / "workers-reads", "a") as reads:
                reads.write("1")  # One mark per read of the workers.
            hang = token_path.parent / "hang"
            started = time.monotonic()
            while hang.exists() and time.monotonic() - started < 30:
                time.sleep(0.05)
            listed = token_path.parent / "workers.json"
            body = (listed.read_text() if listed.exists() else '{"workers": []}').encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path != "/health":'''
POST = '''if self.path.startswith("/api/models/speecht5/load"):
            import json, time
            (token_path.parent / "load-arrived").write_text("1")
            started = time.monotonic()
            while not (token_path.parent / "load-release").exists() and time.monotonic() - started < 20:
                time.sleep(0.05)
            body = json.dumps({"status": "loading", "model": "speecht5"}).encode()
            self.send_response(202)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path != "/api/shutdown":'''
FORCE = {"force": True, "confirmation": "stop:force"}


def _setup(tmp_path, monkeypatch, *, stopper=None, stoppable=True):
    containment, lifecycle, runtime = _runtime(tmp_path, monkeypatch)
    script = runtime.engine_script
    source = script.read_text(encoding="utf-8")
    for old, new in (('if self.path != "/health":', GET), ('if self.path != "/api/shutdown":', POST)):
        assert source.count(old) == 1
        source = source.replace(old, new)
    script.write_text(source, encoding="utf-8")
    log = OperationDebugLog(tmp_path / "log")
    bindings = build_tts_application_service_bindings(
        runtime, ProductArtifactStore(tmp_path / "artifacts"), DurableJobDocumentStore(tmp_path / "operations.sqlite3"),
        operation_log=log,
        runtime_starter=lambda context: runtime.start(cancelled=context.cancelled,
                                                      deadline_monotonic_ns=context.deadline_monotonic_ns),
        runtime_stopper=(None if not stoppable else stopper(runtime) if stopper is not None
                         else lambda before_stop: runtime.stop_speech(before_stop=before_stop)),
    )
    registry = ApplicationServiceRegistry()
    declare_application_service_catalog(registry, load_application_service_catalog())
    for binding in bindings:
        registry.bind(binding.capability_id, binding.handler, binding.status_provider, binding.stream_handler)
    registry.freeze()
    return runtime, containment, lifecycle, registry, log


def _call(registry, action, name, **extra):
    return registry.invoke("tts.manage", _context(),
                           {"action": action, "operation_id": name, "idempotency_key": name, **extra})


def _file(runtime, name):
    return runtime.token_path.parent / name


def _workers(runtime, *workers, raw=None):
    _file(runtime, "workers.json").write_text(raw if raw is not None else json.dumps({"workers": list(workers)}),
                                              encoding="utf-8")


def _port_free(port):
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def _rows(log, event_type):
    log.settle()
    return log.tail(limit=50, event_type=event_type)


def _refused_and_settled(registry, name, code, **extra):
    """The stop is refused with code, and the operation is settled: the same key answers 'prior request rejected'."""
    refused = _call(registry, "stop", name, **extra)
    assert not refused.ok and refused.error_code == code, refused.as_dict()
    again = _call(registry, "stop", name, **extra)
    assert again.error_code == "tts.prior_request_rejected", again.as_dict()
    return refused


# The default stop ---------------------------------------------------------------------------------------------------

def test_stop_ends_only_the_gateway_and_connect_starts_it_again(tmp_path, monkeypatch):
    runtime, containment, lifecycle, registry, log = _setup(tmp_path, monkeypatch)
    try:
        assert _call(registry, "connect", "connect-1").ok and runtime.gateway_running
        first = runtime.status().pid
        stopped = _call(registry, "stop", "stop-1")
        assert stopped.ok, stopped.as_dict()
        assert stopped.result["upstream"] == {"status": "stopped", "was_running": True}
        assert not runtime.gateway_running and lifecycle.get("tts-gateway").state == "stopped"
        assert containment.active(component_id="tts-engine") == ()
        assert not runtime.token_path.exists() and not runtime.process_record_path.exists()
        assert not runtime._engine_log.running and _port_free(runtime.tts_port)
        assert not runtime._shutdown_requested.is_set()  # AR's own shutdown path is untouched.
        assert registry.invoke("tts.manage", _context(), {"action": "catalog"}).result["runtime_control"]["state"] == "stopped"
        replay = _call(registry, "stop", "stop-1")
        assert replay.ok and replay.result == stopped.result
        assert _call(registry, "connect", "connect-2").ok and runtime.gateway_running  # A normal first start.
        assert runtime.status().pid != first and lifecycle.get("tts-gateway").state == "ready"
        assert _call(registry, "stop", "stop-2").ok
        plain = _call(registry, "stop", "stop-3")  # Already stopped: a plain no-op answer.
        assert plain.ok and plain.result["upstream"] == {"status": "stopped", "was_running": False}
        rows = _rows(log, "tts.gateway.stopped")
        assert {row["correlation"]["operation_id"]: (row["details"]["was_running"], row["details"]["forced"])
                for row in rows} == {"stop-1": (True, False), "stop-2": (True, False), "stop-3": (False, False)}
        text = json.dumps(rows)
        assert "127.0.0.1" not in text and str(tmp_path) not in text  # No address and no path.
    finally:
        runtime.stop()


def test_stop_is_refused_while_any_worker_is_registered_naming_each_its_unload_call_and_the_option(tmp_path, monkeypatch):
    runtime, _containment, _lifecycle, registry, log = _setup(tmp_path, monkeypatch)
    try:
        assert _call(registry, "connect", "connect-1").ok
        pid = runtime.status().pid
        _workers(runtime, {"worker_id": "kokoro-1", "model": "kokoro", "status": "ready", "port": 19123, "pid": 4321},
                 {"worker_id": "kokoro-2", "model": "kokoro", "status": "busy", "current_job": "job-1"},
                 {"worker_id": "whisper-1", "model": "whisper", "status": "loading"})
        refused = _refused_and_settled(registry, "stop-1", "tts.workers_loaded")
        assert refused.status == 409
        message = refused.error_message
        for words in ("kokoro-1 (kokoro, ready)", "kokoro-2 (kokoro, busy)", "whisper-1 (whisper, loading)",
                      '{"action":"unload","model":"kokoro","dry_run":false,"confirmation":"unload:kokoro"',
                      '"confirmation":"unload:whisper"', "let it finish", "new operation_id",
                      '"force":true and "confirmation":"stop:force": this ends the listed workers and any job they '
                      'are running.'):
            assert words in message, words
        assert message.count('"model":"kokoro"') == 1  # One unload call per model.
        assert "19123" not in message and "4321" not in message and len(message) <= 1000
        assert runtime.gateway_running and runtime.status().pid == pid  # Nothing was cut.
        [row] = _rows(log, "tts.gateway.stop_refused")
        assert row["details"]["reason"] == "workers_loaded" and row["details"]["worker_count"] == 3
        assert [w["worker_id"] for w in row["details"]["workers"]] == ["kokoro-1", "kokoro-2", "whisper-1"]
        _workers(runtime)
        assert _call(registry, "stop", "stop-2").ok and not runtime.gateway_running
    finally:
        runtime.stop()


def test_a_late_load_seen_under_the_lock_gets_the_same_refusal_as_the_first_check(tmp_path, monkeypatch):
    late = {"worker_id": "kokoro-9", "model": "kokoro", "status": "loading"}

    def stopper(runtime):
        def stop(before_stop):
            _workers(runtime, late)  # Arrives after the first check.
            return runtime.stop_speech(before_stop=before_stop)
        return stop
    runtime, _containment, _lifecycle, registry, _log = _setup(tmp_path, monkeypatch, stopper=stopper)
    try:
        assert _call(registry, "connect", "connect-1").ok
        under_the_lock = _refused_and_settled(registry, "stop-1", "tts.workers_loaded")
        assert runtime.gateway_running
        first_check = _call(registry, "stop", "stop-2")  # The worker is now there before the first check too.
        assert first_check.error_code == "tts.workers_loaded"
        assert under_the_lock.error_message == first_check.error_message  # Same code and words from both checks.
    finally:
        runtime.stop()


def test_a_stop_while_a_load_is_in_flight_is_refused_and_the_load_finishes(tmp_path, monkeypatch):
    runtime, _containment, _lifecycle, registry, log = _setup(tmp_path, monkeypatch)
    try:
        assert _call(registry, "connect", "connect-1").ok
        loads = []
        load = threading.Thread(target=lambda: loads.append(_call(registry, "load", "load-1", model="speecht5",
                                                                 dry_run=False)))
        load.start()
        deadline = time.monotonic() + 15
        while not _file(runtime, "load-arrived").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert _file(runtime, "load-arrived").exists()  # Past prepare_model_load, its POST not yet answered.
        refused = _refused_and_settled(registry, "stop-1", "tts.speech_action_in_progress")
        assert "Another speech action is in progress; nothing was stopped" in refused.error_message
        assert runtime.gateway_running
        _file(runtime, "load-release").write_text("1")
        load.join(20)
        assert loads and loads[0].ok, loads[0].as_dict()  # The load was not cut.
        assert _rows(log, "tts.gateway.stop_refused")[0]["details"] == {"reason": "action_in_progress",
                                                                         "effects_in_flight": 1}
        assert _call(registry, "stop", "stop-2").ok  # Nothing in flight now.
    finally:
        _file(runtime, "load-release").write_text("1")
        runtime.stop()


def test_a_gateway_that_does_not_answer_its_workers_read_is_refused_within_the_short_limit(tmp_path, monkeypatch):
    runtime, _containment, _lifecycle, registry, log = _setup(tmp_path, monkeypatch)
    try:
        assert _call(registry, "connect", "connect-1").ok
        _file(runtime, "hang").write_text("1")
        started = time.monotonic()
        refused = _call(registry, "stop", "stop-1")
        elapsed = time.monotonic() - started
        assert not refused.ok and refused.error_code == "tts.gateway_not_answering" and refused.status == 503
        assert elapsed < 8, elapsed  # The read has its own limit (about 5 s), not the caller's 30 s or more.
        assert refused.error_message.startswith("The speech gateway is not answering, so its workers cannot be "
                                                "checked; nothing was stopped. Restarting Agent Rocko ends it.")
        assert '"confirmation":"stop:force": this ends the gateway and any workers it could not report' in refused.error_message
        assert runtime.gateway_running
        _file(runtime, "hang").unlink()
        assert _call(registry, "stop", "stop-1").error_code == "tts.prior_request_rejected"  # Settled, not unknown.
        assert _rows(log, "tts.gateway.stop_refused")[0]["details"] == {"reason": "not_answering"}
    finally:
        _file(runtime, "hang").unlink(missing_ok=True)
        runtime.stop()


@pytest.mark.parametrize("raw", ['{}', '{"workers": null}', '{"workers": ["kokoro-1"]}', '[]', 'not json'])
def test_an_unreadable_worker_list_is_not_no_workers(tmp_path, monkeypatch, raw):
    runtime, _containment, _lifecycle, registry, _log = _setup(tmp_path, monkeypatch)
    try:
        assert _call(registry, "connect", "connect-1").ok
        _workers(runtime, raw=raw)
        _refused_and_settled(registry, "stop-1", "tts.gateway_not_answering")
        assert runtime.gateway_running
    finally:
        runtime.stop()


def test_the_refusal_keeps_whole_workers_and_calls_and_its_closing_words_within_1000(tmp_path, monkeypatch):
    runtime, _containment, _lifecycle, registry, _log = _setup(tmp_path, monkeypatch)
    try:
        assert _call(registry, "connect", "connect-1").ok
        _workers(runtime, *({"worker_id": f"worker-{n:02d}-" + "w" * 50, "model": f"model-{n % 10}-" + "m" * 50,
                             "status": "busy" if n == 0 else "ready", "current_job": "job-0" if n == 0 else None}
                            for n in range(20)))
        message = _call(registry, "stop", "stop-1").error_message
        assert len(message) <= 1000
        assert "more (read workers)" in message
        assert message.count('{"action":"unload"') == message.count('"idempotency_key":"<new>"}') >= 1  # Whole calls.
        assert message.endswith("this ends the listed workers and any job they are running.")
        assert "let it finish" in message and "Then stop again with a new operation_id" in message
    finally:
        runtime.stop()


def test_a_stop_that_fails_says_so_with_counts_only_and_is_settled(tmp_path, monkeypatch):
    runtime, _containment, _lifecycle, registry, log = _setup(tmp_path, monkeypatch)
    try:
        assert _call(registry, "connect", "connect-1").ok
        monkeypatch.setattr(runtime, "cleanup_owned_processes", lambda include_omni=True: (424242,))
        failed = _refused_and_settled(registry, "stop-1", "tts.gateway_stop_failed")
        assert failed.status == 500
        assert failed.error_message.startswith("The speech gateway stop did not finish: 1 of its processes are still "
                                               "running. Restarting Agent Rocko ends them")
        [row] = _rows(log, "tts.gateway.stop_failed")
        assert row["details"] == {"survivor_count": 1, "forced": False} and "424242" not in json.dumps(row["details"])
        assert "424242" not in failed.error_message
    finally:
        monkeypatch.undo()
        runtime.stop(raise_on_survivors=False)


def test_the_survivor_error_keeps_its_message_and_counts(tmp_path, monkeypatch):
    error = SpeechProcessesSurvived((7, 9))
    assert isinstance(error, RuntimeError) and error.survivor_count == 2
    assert str(error) == "AR-owned TTS processes survived shutdown: (7, 9)"
    _containment, _lifecycle, runtime = _runtime(tmp_path, monkeypatch)
    runtime.start()
    monkeypatch.setattr(runtime, "cleanup_owned_processes", lambda include_omni=True: (424242,))
    with pytest.raises(SpeechProcessesSurvived) as raised:
        runtime.stop_speech()
    assert raised.value.survivor_count == 1
    monkeypatch.undo()
    runtime.stop(raise_on_survivors=False)


def test_stop_speech_leaves_ar_shutdown_and_minimax_alone(tmp_path, monkeypatch):
    _containment, _lifecycle, runtime = _runtime(tmp_path, monkeypatch)

    class MiniMax:
        stopped = False

        def stop(self, **_kwargs):
            self.stopped = True
    minimax = MiniMax()
    try:
        runtime.start()
        runtime._minimax = minimax
        # With containment only the gateway's group is signalled: no sweep of worker processes by their script.
        assert runtime.stop_speech() == {"status": "stopped", "was_running": True, "workers_swept": False}
        assert runtime._minimax is minimax and not minimax.stopped
        assert not runtime._stopped and not runtime._shutdown_requested.is_set()
        assert runtime.stop_speech() == {"status": "stopped", "was_running": False}
        assert runtime.start().ready  # start() works again after stop_speech.
        with pytest.raises(RuntimeError, match="refused"):
            runtime.stop_speech(before_stop=lambda: (_ for _ in ()).throw(RuntimeError("refused")))
        assert runtime.gateway_running  # A refusal under the lock stops nothing.
    finally:
        runtime.stop()
    assert minimax.stopped  # AR's own stop still ends everything.
    with pytest.raises(RuntimeError, match="shutting down"):
        runtime.stop_speech()


def test_without_a_stopper_the_stop_says_so(tmp_path, monkeypatch):
    runtime, _containment, _lifecycle, registry, _log = _setup(tmp_path, monkeypatch, stoppable=False)
    refused = _call(registry, "stop", "stop-1")
    assert not refused.ok and refused.error_code == "tts.runtime_unavailable"
    runtime.stop()


def test_a_model_finds_stop_and_its_option_in_the_action_set_and_the_tool_text():
    assert "stop" in TTS_MANAGE_ACTIONS and "shutdown" not in TTS_MANAGE_ACTIONS
    manage = next(entry.definition for entry in _entries(_tools([]))
                  if entry.definition.tool_id == "application.tts.manage")
    for words in ("stop (operation_id, idempotency_key) ends the speech gateway once nothing is loaded or running",
                  "force:true with confirmation stop:force ends them anyway", "connect starts the gateway again"):
        assert words in manage.description, words


# The forced stop ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("extra", [{"force": True}, {"force": True, "confirmation": "stop"},
                                   {"force": False, "confirmation": "stop:force"}, {"confirmation": "stop:force"}])
def test_a_forced_stop_needs_force_true_and_its_exact_confirmation(tmp_path, monkeypatch, extra):
    runtime, _containment, _lifecycle, registry, _log = _setup(tmp_path, monkeypatch)
    try:
        assert _call(registry, "connect", "connect-1").ok
        refused = _call(registry, "stop", "stop-1", **extra)
        assert not refused.ok and refused.error_code in {"tts.confirmation_required", "tts.invalid_request"}
        assert runtime.gateway_running
    finally:
        runtime.stop()


def test_a_forced_stop_ends_registered_workers_says_what_it_ended_and_connect_starts_again(tmp_path, monkeypatch):
    runtime, _containment, lifecycle, registry, log = _setup(tmp_path, monkeypatch)
    try:
        assert _call(registry, "connect", "connect-1").ok
        _workers(runtime, {"worker_id": "kokoro-1", "model": "kokoro", "status": "ready"},
                 {"worker_id": "kokoro-2", "model": "kokoro", "status": "busy", "current_job": "job-1"})
        forced = _call(registry, "stop", "stop-1", **FORCE)
        assert forced.ok, forced.as_dict()
        answer = forced.result["upstream"]
        assert {key: answer[key] for key in ("status", "was_running", "forced", "workers_ended", "jobs_cut")} == {
            "status": "stopped", "was_running": True, "forced": True, "workers_ended": 2, "jobs_cut": 1}
        assert answer["note"].startswith("Ended the speech gateway, 2 worker(s) and 1 running job(s)")
        assert not runtime.gateway_running and lifecycle.get("tts-gateway").state == "stopped"
        [row] = _rows(log, "tts.gateway.stopped")
        assert row["details"] == {"status": "stopped", "was_running": True, "forced": True, "workers": 2,
                                  "jobs_cut": 1, "effects_in_flight": 0}
        assert _call(registry, "connect", "connect-2").ok and lifecycle.get("tts-gateway").state == "ready"
    finally:
        runtime.stop()


@pytest.mark.parametrize("swept", [False, True])
def test_a_forced_stop_of_a_gateway_that_does_not_answer_ends_it_within_the_limit_plus_the_stop(tmp_path, monkeypatch,
                                                                                               swept):
    # With process containment (AR's own start, and here) only the gateway's process group is signalled: workers of
    # a gateway that never ran its shutdown keep running with their claims until its next start. The fallback
    # without containment ends them by their script (stand-in: the stopper's answer), and the claims stay held.
    stopper = (lambda runtime: lambda before_stop: {**runtime.stop_speech(before_stop=before_stop),
                                                    "workers_swept": True}) if swept else None
    runtime, _containment, lifecycle, registry, log = _setup(tmp_path, monkeypatch, stopper=stopper)
    try:
        assert _call(registry, "connect", "connect-1").ok
        _file(runtime, "workers-reads").unlink(missing_ok=True)
        _file(runtime, "hang").write_text("1")
        started = time.monotonic()
        forced = _call(registry, "stop", "stop-1", **FORCE)
        elapsed = time.monotonic() - started
        assert forced.ok, forced.as_dict()
        assert elapsed < 12, elapsed  # One bounded read (about 5 s), never a second wait, then the stop.
        assert _file(runtime, "workers-reads").read_text() == "1", "the workers were read once, not again under the lock"
        answer = forced.result["upstream"]
        assert answer["workers_ended"] == "unknown" and answer["jobs_cut"] == "unknown"
        assert "its workers could not be read" in answer["note"]
        assert ("every speech worker process" in answer["note"]) is swept
        assert "keep running, with their resource claims, until the speech service next starts" in answer[
            "note"] or swept
        assert "their resource claims stay held until the speech service next starts" in answer["note"] or not swept
        assert not runtime.gateway_running
        details = _rows(log, "tts.gateway.stopped")[0]["details"]
        assert details["workers"] == "unknown"
        assert details["left_until_next_start"] == ("worker_claims" if swept else "workers_and_claims")
        _file(runtime, "hang").unlink()
        assert _call(registry, "connect", "connect-2").ok and lifecycle.get("tts-gateway").state == "ready"
    finally:
        _file(runtime, "hang").unlink(missing_ok=True)
        runtime.stop()


def test_a_forced_stop_with_a_load_in_flight_goes_ahead_and_says_it_cut_it(tmp_path, monkeypatch):
    runtime, _containment, _lifecycle, registry, log = _setup(tmp_path, monkeypatch)
    try:
        assert _call(registry, "connect", "connect-1").ok
        loads = []
        load = threading.Thread(target=lambda: loads.append(_call(registry, "load", "load-1", model="speecht5",
                                                                 dry_run=False)))
        load.start()
        deadline = time.monotonic() + 15
        while not _file(runtime, "load-arrived").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        forced = _call(registry, "stop", "stop-1", **FORCE)
        assert forced.ok, forced.as_dict()
        assert "1 speech action(s) in progress were cut" in forced.result["upstream"]["note"]
        assert not runtime.gateway_running
        load.join(30)
        assert loads and not loads[0].ok  # The cut load says so; it is not reported as done.
        assert _rows(log, "tts.gateway.stopped")[0]["details"]["effects_in_flight"] == 1
    finally:
        runtime.stop()
