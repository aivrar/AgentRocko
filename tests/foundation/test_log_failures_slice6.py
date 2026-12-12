"""Step 1 (Records) slice 6: the source places. A place that handles a failure itself (swallow, fallback, rewrap,
elsewhere, returned, counted) writes why through log_failure_note.note_failure; a row that lacked its reason gains
failure_fields. One test per pattern on a real function, plus the shared way's own rules."""
from __future__ import annotations

import json

import pytest

from agent_rocko import log_failure_note, model_call_watch
from agent_rocko.log_failure_note import note_failure
from agent_rocko.operation_debug_log import OperationDebugLog


def _rows(log, event_type=None):
    if not log.path.exists():  # No row written yet.
        return []
    rows = [json.loads(line) for line in log.path.read_text(encoding="utf-8").splitlines()]
    return [row for row in rows if event_type is None or row["event_type"] == event_type]


@pytest.fixture
def app_log(tmp_path, monkeypatch):
    """The app's log, as AR's start hands it over; each test starts with no remembered places."""
    log = OperationDebugLog(tmp_path / "app-log")
    monkeypatch.setattr(model_call_watch, "_log", log)
    monkeypatch.setattr(log_failure_note, "_places", {})
    monkeypatch.setattr(log_failure_note, "_codes", {})
    monkeypatch.setattr(log_failure_note, "_evicted", [0])
    return log


# The shared way -----------------------------------------------------------------------------------------------------

def test_a_note_says_why_with_typed_facts_only(app_log):
    try:
        open("/nonexistent-slice6/secret-folder/x.json", encoding="utf-8")
    except OSError as error:
        note_failure("cli_job.settings_read_failed", "The harness settings could not be read; defaults were used.",
                     component="cli_job_fabric", error=error, code="settings_unreadable",
                     correlation={"run_id": "run-1", "where": "/home/x"}, step="edit", tries=2, ok=False,
                     path="/home/x/secret", reply="model said hi", http_status=503)
    row, = _rows(app_log, "cli_job.settings_read_failed")
    assert row["level"] == "WARNING" and row["outcome"] == "failed"
    assert row["failure"]["code"] == "settings_unreadable" and row["details"]["failure"]["error_class"] == "FileNotFoundError"
    assert row["failure"]["facts"] == {"http_status": 503}
    assert row["details"]["step"] == "edit" and row["details"]["tries"] == 2 and row["details"]["ok"] is False
    assert row["correlation"]["run_id"] == "run-1" and row["correlation"]["where"].startswith("h-")  # A1: hashed.
    encoded = json.dumps(row)
    assert all(text not in encoded for text in ("secret", "/home/x", "model said", "No such file"))


def test_one_place_writes_once_a_minute_and_counts_the_rest(app_log):
    for _ in range(4):
        note_failure("x.read_failed", "Read failed.", component="test", code="unreadable")
    note_failure("x.read_failed", "Read failed.", component="test", code="other_code")
    assert [row["failure"]["code"] for row in _rows(app_log, "x.read_failed")] == ["unreadable", "other_code"]
    for place in log_failure_note._places.values():
        place[0] -= log_failure_note.NOTE_REPEAT_SECONDS + 1
    note_failure("x.read_failed", "Read failed.", component="test", code="unreadable")
    assert _rows(app_log, "x.read_failed")[-1]["details"]["repeats_not_written"] == 3


def test_no_log_writes_nothing_and_a_broken_log_never_reaches_the_place(monkeypatch):
    monkeypatch.setattr(model_call_watch, "_log", None)
    assert note_failure("x.read_failed", "Read failed.", component="test", code="unreadable") is None

    class Broken:
        def emit(self, **_row):
            raise OSError("disk full")

    monkeypatch.setattr(log_failure_note, "_places", {})
    monkeypatch.setattr(log_failure_note, "_codes", {})
    assert note_failure("x.read_failed", "Read failed.", component="test", code="unreadable", log=Broken()) is None


def test_in_an_except_block_a_failing_log_leaves_the_original_error_and_the_return(monkeypatch):
    """The except block a place has: one line added, its error raised and its default returned as before."""
    class Broken:
        def emit(self, **_row):
            raise OSError("disk full")

    monkeypatch.setattr(log_failure_note, "_places", {})
    monkeypatch.setattr(log_failure_note, "_codes", {})

    def reraises():
        try:
            raise ValueError("the place's own error")
        except ValueError as error:
            note_failure("x.parse_failed", "Parse failed.", component="test", error=error, log=Broken())
            raise

    def falls_back():
        try:
            raise ValueError("bad")
        except ValueError as error:
            note_failure("x.parse_failed", "Parse failed.", component="test", error=error, code="other",
                         log=Broken())
            return "default"

    with pytest.raises(ValueError, match="the place's own error"):
        reraises()
    assert falls_back() == "default"

    class Stopped:
        def emit(self, **_row):
            raise KeyboardInterrupt  # A stop that arrives during the write is not the log's failure.

    with pytest.raises(KeyboardInterrupt):
        note_failure("x.stop", "Stop.", component="test", code="other", log=Stopped())


def test_different_ids_each_get_their_row_and_one_id_s_repeats_are_counted(app_log):
    for job in ("job-1", "job-2", "job-3"):
        note_failure("x.job_failed", "A job failed.", component="test", code="job_failed",
                     correlation={"job_id": job})
    assert [row["correlation"]["job_id"] for row in _rows(app_log, "x.job_failed")] == ["job-1", "job-2", "job-3"]
    for _ in range(3):
        note_failure("x.same_failed", "A job failed.", component="test", code="job_failed",
                     correlation={"job_id": "job-9"})
    assert len(_rows(app_log, "x.same_failed")) == 1
    for place in log_failure_note._places.values():
        place[0] -= log_failure_note.NOTE_REPEAT_SECONDS + 1
    note_failure("x.same_failed", "A job failed.", component="test", code="job_failed", correlation={"job_id": "job-9"})
    assert _rows(app_log, "x.same_failed")[-1]["details"]["repeats_not_written"] == 2


def test_one_code_writes_rows_for_a_bounded_number_of_ids_a_minute(app_log, monkeypatch):
    monkeypatch.setattr(log_failure_note, "NOTE_KEYS_PER_CODE", 3)
    for number in range(5):
        note_failure("x.flood", "A job failed.", component="test", code="job_failed",
                     correlation={"job_id": f"job-{number}"})
    assert len(_rows(app_log, "x.flood")) == 3
    for window in log_failure_note._codes.values():
        window[0] -= log_failure_note.NOTE_REPEAT_SECONDS + 1
    note_failure("x.flood", "A job failed.", component="test", code="job_failed", correlation={"job_id": "job-7"})
    assert _rows(app_log, "x.flood")[-1]["details"]["repeats_not_written"] == 2


def test_the_places_kept_are_bounded_and_an_evicted_count_reaches_a_later_row(app_log, monkeypatch):
    monkeypatch.setattr(log_failure_note, "NOTE_PLACES_KEPT", 2)
    note_failure("x.a", "A failed.", component="test", code="a_failed")
    note_failure("x.a", "A failed.", component="test", code="a_failed")  # One count on place a.
    note_failure("x.b", "B failed.", component="test", code="b_failed")
    note_failure("x.c", "C failed.", component="test", code="c_failed")  # Pushes a out.
    assert len(log_failure_note._places) == 2
    details = _rows(app_log, "x.c")[-1]["details"]  # Fix round A3: another place's count, in its own field.
    assert details["repeats_dropped_elsewhere"] == 1 and "repeats_not_written" not in details


def test_ids_that_are_not_code_tokens_keep_two_rows_and_never_their_text(app_log):
    """Fix round A1: a route ref or an LM Studio instance ID holds "/"; an int is an ID too."""
    for ref in ("model-route:lmstudio/qwen-a", "model-route:lmstudio/qwen-b"):
        note_failure("x.route_failed", "A route failed.", component="test", code="route_failed",
                     correlation={"route_ref": ref, "turn": 3})
    rows = _rows(app_log, "x.route_failed")
    assert len(rows) == 2 and rows[0]["correlation"]["route_ref"] != rows[1]["correlation"]["route_ref"]
    assert all(row["correlation"]["route_ref"].startswith("h-") and row["correlation"]["turn"] == "3" for row in rows)
    assert "lmstudio/" not in json.dumps(rows)


def test_a_row_the_log_could_not_write_leaves_the_next_line_free_with_its_counts(monkeypatch):
    """Fix round A2: a failed write takes the key's entry back out and its counts return."""
    monkeypatch.setattr(log_failure_note, "_places", {})
    monkeypatch.setattr(log_failure_note, "_codes", {})
    monkeypatch.setattr(log_failure_note, "_evicted", [0])

    class FailsOnce:
        def __init__(self):
            self.rows, self.fail_next = [], False

        def emit(self, **row):
            if self.fail_next:
                self.fail_next = False
                raise OSError("disk full")
            self.rows.append(row)

    log = FailsOnce()
    for _ in range(3):  # One row, two counted.
        note_failure("x.read_failed", "Read failed.", component="test", code="unreadable", log=log)
    for place in log_failure_note._places.values():
        place[0] -= log_failure_note.NOTE_REPEAT_SECONDS + 1
    log.fail_next = True
    note_failure("x.read_failed", "Read failed.", component="test", code="unreadable", log=log)  # Not written.
    note_failure("x.read_failed", "Read failed.", component="test", code="unreadable", log=log)  # Written at once.
    assert len(log.rows) == 2 and log.rows[-1]["details"]["repeats_not_written"] == 2


# The patterns, each on a real place -------------------------------------------------------------------------------

def test_swallow_a_watch_that_cannot_be_attached_says_why_and_the_call_goes_on(app_log):
    class Signal:
        def attach_watch(self, _watch):
            raise RuntimeError("budget closed at /home/x")

    assert model_call_watch.attach_watch(Signal(), object()) is None
    row, = _rows(app_log, "model_call.watch_attach_failed")
    assert row["failure"]["code"] == "watch_not_attached" and row["details"]["failure"]["error_class"] == "RuntimeError"
    assert "/home/x" not in json.dumps(row)


def test_fallback_unreadable_cooling_marks_say_why_and_a_missing_file_stays_silent(app_log, tmp_path, monkeypatch):
    from agent_rocko import model_route_cooling as cooling
    monkeypatch.setattr(cooling, "_held_notes", [])
    monkeypatch.setattr(cooling, "_path", tmp_path / "missing.json")
    assert cooling._read() == {}
    cooling._write_held_notes()
    assert _rows(app_log) == [], "no file yet is the normal first start"
    broken = tmp_path / "cooling.json"
    broken.write_text("{not json at /home/x", encoding="utf-8")
    monkeypatch.setattr(cooling, "_path", broken)
    assert cooling._read() == {}
    assert _rows(app_log) == [], "read under the lock: the note waits until the lock is let go"
    cooling._write_held_notes()
    row, = _rows(app_log, "model_route_cooling.marks_read_failed")
    assert row["failure"]["code"] == "marks_unreadable" and "/home/x" not in json.dumps(row)


def test_fallback_an_unreadable_owners_folder_says_why_with_the_workflow(app_log, tmp_path):
    from types import SimpleNamespace
    from agent_rocko import cli_job_fabric as fab
    fabric = SimpleNamespace(state_root=tmp_path)
    assert fab._named_elsewhere(fabric, "wf-1") == set()
    assert _rows(app_log) == [], "no folder yet: no workflow started an instance"
    (tmp_path / "cli-jobs").mkdir()
    (tmp_path / "cli-jobs" / fab.COMFY_STARTED).write_text("a file where the folder belongs", encoding="utf-8")
    assert fab._named_elsewhere(fabric, "wf-1") == set()
    row, = _rows(app_log, "cli_job.comfy_owners_unreadable")
    assert row["failure"]["code"] == "started_folder_unreadable" and row["correlation"]["workflow_id"] == "wf-1"


def test_rewrap_a_bridge_that_cannot_start_says_why_before_its_transport_error(app_log, monkeypatch):
    from agent_rocko import endpoint_model_pool as pool
    from agent_rocko.model_provider import ModelProviderError
    import threading

    def bridge(*_args):
        raise OSError(r"cannot run C:\Users\x\python.exe")

    monkeypatch.setattr(pool, "LMStudioWindowsBridge", bridge)
    transport = object.__new__(pool._EndpointTransport)
    transport.configuration, transport.port = {"windows_python": "python"}, 1234
    transport._lock, transport._bridge, transport._closed = threading.RLock(), None, False
    with pytest.raises(ModelProviderError) as raised:
        transport.endpoint()
    assert raised.value.code == "transport_error", "the place raises what it raised before"
    row, = _rows(app_log, "endpoint_model_pool.bridge_start_failed")
    assert (row["failure"]["code"], row["failure"]["kind"]) == ("bridge_unavailable", "network")
    assert "Users" not in json.dumps(row)


def test_returned_an_unreadable_admission_says_why_and_the_route_is_set_aside(app_log, monkeypatch):
    """The real route selection, with the fleet's status reader failing for one route."""
    from agent_rocko import model_route_selection as selection
    from agent_rocko.inference_fleet_status import InferenceFleetStatusError

    def broken(_statuses):
        raise InferenceFleetStatusError("bad status from /home/x")

    monkeypatch.setattr(selection, "_model_route_statuses", broken)
    role = sorted(selection.POOL_ROLES)[0]
    chosen = selection.select_model_route(
        {"candidate_route_refs": ["route-1"], "role": role, "minimum_context_tokens": 1024, "privacy": "local_only"},
        routes=[{"route_ref": "route-1", "privacy": "local", "supported_roles": [role], "context_tokens": 4096}],
        statuses=[{"route_ref": "route-1", "available_capacity": 1, "published": True, "resource_admission": {}}])
    candidate, = chosen["candidates"]
    assert candidate["reasons"] == ["resource_admission_unknown"] and chosen["state"] == "unavailable"
    row, = _rows(app_log, "model_route_selection.resource_admission_failed")
    assert row["failure"]["code"] == "resource_admission_unknown" and row["details"]["route_ref"] == "route-1"
    assert "/home/x" not in json.dumps(row)


# A sample of places per piece (the helpers' groups) -----------------------------------------------------------------

def _record_readers():
    from agent_rocko import chat_tool_server, cli_job_fabric, job_tool_server
    return {
        "chat_tools.done_read_failed": (lambda path: chat_tool_server.read_done(path), [], "done_record_unreadable"),
        "job_tools.pending_read_failed": (lambda path: job_tool_server.read_pending(path.parent), None,
                                          "pending_record_unreadable"),
        "cli_job.comfy_started_record_unreadable": (lambda path: cli_job_fabric._read_started(path),
                                                    {"instances": []}, "started_record_unreadable"),
    }


@pytest.mark.parametrize("event", ["chat_tools.done_read_failed", "job_tools.pending_read_failed",
                                   "cli_job.comfy_started_record_unreadable"])
def test_a_record_reader_is_silent_when_there_is_none_and_says_why_when_it_is_broken(app_log, tmp_path, event):
    from agent_rocko import job_tool_server
    read, default, code = _record_readers()[event]
    path = tmp_path / (job_tool_server.IMAGE_PENDING if event.startswith("job_tools") else "record.json")
    assert read(path) == default
    assert _rows(app_log) == [], "no record yet is the normal case"
    path.write_text("{broken at /home/x", encoding="utf-8")
    assert read(path) == default, "the place returns what it returned before"
    row, = _rows(app_log, event)
    assert row["failure"]["code"] == code and row["details"]["failure"]["error_class"] == "JSONDecodeError"
    assert "/home/x" not in json.dumps(row)


def test_a_done_record_that_is_not_a_regular_file_says_why(app_log, tmp_path):
    from agent_rocko import chat_tool_server
    (tmp_path / "done").mkdir()
    assert chat_tool_server.read_done(tmp_path / "done") == []
    row, = _rows(app_log, "chat_tools.done_read_failed")
    assert row["failure"]["code"] == "done_record_unusable" and row["details"]["max_bytes"] == 512 * 1024


def test_an_unreadable_thinking_setting_says_why_and_stays_off(app_log, monkeypatch):
    from agent_rocko import model_request_context, model_thinking

    def broken():
        raise RuntimeError("store at /home/x")

    monkeypatch.setattr(model_request_context, "_limits_root", broken)
    assert model_thinking.setting_level() == "off"
    row, = _rows(app_log, "model_thinking.setting_read_failed")
    assert row["failure"]["code"] == "setting_unreadable" and "/home/x" not in json.dumps(row)


def test_an_unreadable_idea_stance_says_why_and_the_default_stands(app_log, monkeypatch):
    from types import SimpleNamespace
    from agent_rocko import task_brief
    monkeypatch.setattr(task_brief, "_last_stance", None)
    assert task_brief.default_stance(SimpleNamespace()) == task_brief.DEFAULT_STANCE
    row, = _rows(app_log, "task_brief.idea_stance_read_failed")
    assert (row["failure"]["code"], row["details"]["failure"]["error_class"]) == ("idea_stance_unreadable",
                                                                                 "AttributeError")


def test_an_lm_studio_listing_with_an_unreadable_tools_verdict_says_why_and_lists_the_route(app_log):
    from types import SimpleNamespace
    from agent_rocko.lm_studio_lifecycle import LMStudioLifecycle

    def snapshot(_instance_id):
        raise KeyError("instance at /home/x")

    owner = SimpleNamespace(_snapshot=snapshot, management=SimpleNamespace(endpoint="http://127.0.0.1:1234"))
    assert LMStudioLifecycle._route_tools(owner, "lms-1") == {}
    row, = _rows(app_log, "lmstudio.route_tools_read_failed")
    assert row["failure"]["code"] == "route_tools_unreadable" and row["correlation"]["instance_id"] == "lms-1"


def test_a_cli_catalog_that_cannot_be_read_says_why_and_one_not_saved_yet_stays_silent(app_log, tmp_path):
    from types import SimpleNamespace
    from agent_rocko.native_cli_model_catalog_store import NativeCliModelCatalogStore, TRANSPORTS

    def broken(_component=None):
        raise OSError("disk error at /home/x")

    store = object.__new__(NativeCliModelCatalogStore)
    store.runtime = SimpleNamespace(record=lambda _component: None)
    store.claude = SimpleNamespace(record=broken)
    store.codex = SimpleNamespace(record=lambda: None)
    shown = store.snapshot()
    assert shown[TRANSPORTS["cli.claude"]]["status"] == "unavailable"
    row, = _rows(app_log, "native_cli_catalog.read_failed")
    assert row["failure"]["code"] == "catalog_or_record_unreadable" and row["correlation"]["component_id"] == "cli.claude"
    assert "/home/x" not in json.dumps(row)

    def missing(_component=None):
        raise FileNotFoundError("no catalog")

    store.claude = SimpleNamespace(record=missing)
    log_failure_note._places.clear()  # So a second row would not be held back as a repeat.
    log_failure_note._codes.clear()
    store.snapshot()
    assert len(_rows(app_log, "native_cli_catalog.read_failed")) == 1, "no saved list yet is not a failure"

    def earlier_release(_component=None):  # Fix round B5: _read's ValueError, a list saved for an earlier release.
        raise ValueError("CLI catalog identity or shape differs")

    store.claude = SimpleNamespace(record=earlier_release)
    store.snapshot()
    assert len(_rows(app_log, "native_cli_catalog.read_failed")) == 1, "an earlier release's list is not a failure"


# The fix round ---------------------------------------------------------------------------------------------------

def _as_written(kind, row):
    """A chat tool row as chat_native_turn's record writes it: the row is the details, its outcome the row's."""
    return {"event_type": kind, "level": "INFO", "outcome": row.get("outcome"), "details": row}


def test_a_declined_or_lapsed_card_is_a_decision_and_a_failed_call_still_fails():
    """Fix round B1: the real _row and log_failure.is_failure."""
    from agent_rocko import chat_tool_server as cts
    from agent_rocko.log_failure import is_failure

    written = []
    server = object.__new__(cts.ChatToolServer)
    server.on_stream_event = None
    server._record = lambda kind, row: written.append(_as_written(kind, row))
    for code in ("approval_declined", "approval_not_answered"):
        server._row("tool.x", "failed", invocation_id="inv-1", code=code)
    server._row("tool.x", "failed", invocation_id="inv-2", code="tool_failed")
    declined, lapsed, failed = written
    assert (declined["outcome"], declined["details"]["code"]) == ("declined", "approval_declined")
    assert (lapsed["outcome"], lapsed["details"]["code"]) == ("not_answered", "approval_not_answered")
    assert not is_failure(declined) and not is_failure(lapsed)
    assert is_failure(failed) and failed["details"]["failure"]["code"] == "tool_failed"


def test_a_stopped_context_phase_is_cancelled_and_a_failed_one_still_fails():
    """Fix round B7: the real _context_call; the interrupt is raised as before."""
    from agent_rocko.log_failure import is_failure
    from agent_rocko.mediated_model_tools import MediatedModelToolTurnRunner
    from agent_rocko.model_provider import ModelExecutionCancelled

    emitted = []
    runner = object.__new__(MediatedModelToolTurnRunner)
    runner.debug_log = object()
    runner._emit = lambda **row: emitted.append(row)

    def stopped():
        raise ModelExecutionCancelled()

    def broken():
        raise ValueError("bad history")

    for function, error in ((stopped, ModelExecutionCancelled), (broken, ValueError)):
        with pytest.raises(error):
            runner._context_call("run-1", 1, "history_read", function)
    ends = [{"event_type": row["event_type"], "level": row["level"], "outcome": row["outcome"],
             "details": row["details"]} for row in emitted if row["outcome"] != "started"]
    assert [row["outcome"] for row in ends] == ["cancelled", "failed"]
    assert not is_failure(ends[0]) and is_failure(ends[1])


def test_the_fleet_reconcile_writes_its_notes_after_both_locks_are_released(app_log, monkeypatch):
    """Check (3): the log sees both fleet locks released when the note is written."""
    import contextlib
    from agent_rocko.inference_model_fleet import InferenceModelFleetManager

    held = {"fleet": False, "process": False}
    seen = []

    class Lock:
        def __enter__(self):
            held["fleet"] = True

        def __exit__(self, *_exc):
            held["fleet"] = False

    @contextlib.contextmanager
    def process_lock():
        held["process"] = True
        try:
            yield
        finally:
            held["process"] = False

    fleet = object.__new__(InferenceModelFleetManager)
    fleet._lock, fleet._process_lock, fleet.list_status = Lock(), process_lock, lambda: []

    def reconcile_locked(_candidates, _prepared, failures):
        failures.append(("lms/qwen-1", False, OSError("worker gone")))
        return {"adopted": []}

    fleet._reconcile_locked = reconcile_locked
    real_emit = app_log.emit

    def emit(**row):
        seen.append(dict(held))
        return real_emit(**row)

    monkeypatch.setattr(app_log, "emit", emit)
    assert fleet.reconcile() == {"adopted": []}
    row, = _rows(app_log, "inference.fleet.recovery_failed")
    assert seen == [{"fleet": False, "process": False}] and row["correlation"]["instance_id"].startswith("h-")


def test_each_file_of_a_clash_check_keeps_its_own_row(app_log, monkeypatch):
    """Fix round C1: one loop, two unreadable files, two rows (the file's index and the job's ID, never a name)."""
    from types import SimpleNamespace
    from agent_rocko import cli_job_fabric, workspace_file_edits

    monkeypatch.setattr(cli_job_fabric, "clash_paths", lambda _experiments, _experiment_id: ["a/one.py", "b/two.py"])

    def unreadable(*_args, **_kwargs):
        raise OSError("disk error")

    monkeypatch.setattr(workspace_file_edits, "read_file", unreadable)
    left = cli_job_fabric.clash_marks_left(SimpleNamespace(workspace_experiments=None), "exp-1", principal_id="p")
    assert left == ["a/one.py", "b/two.py"]
    rows = _rows(app_log, "cli_job.clash_marks_file_unreadable")
    assert [(row["correlation"]["experiment_id"], row["correlation"]["file_index"]) for row in rows] == [
        ("exp-1", "0"), ("exp-1", "1")]
    assert "one.py" not in json.dumps(rows)
