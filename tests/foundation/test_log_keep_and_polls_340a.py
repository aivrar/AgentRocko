"""Source340a (baby step 6, build 2): how long logs are kept, the page's timed reads, and the observability sink.

What each test holds: a folder's rule file decides how its rotated files are kept (age and the disk cap for the main and
read logs, the count of 8 everywhere else, as before), every object writing the folder applies it, an unreadable rule
deletes nothing, expiry runs on the compress thread and never removes a .pending in use, and one row says what went;
tail's new filter, time floor, time stop and coverage; the three settings are checked, exported and shown; the page
marks its timed reads and the server decides which are polls (never a GET that changes state unless its action is a
declared routine read), and their rows go where the setting says while a failed one stays in the main log; the
observability sink's work leaves the writer's thread, its thread starts when it is made, and shutdown drains it within a
bound; what it drops is counted and reported.
"""
from __future__ import annotations

import gzip
import json
import os
import threading
import time
from pathlib import Path
from unittest.mock import Mock

import pytest

from agent_rocko import operation_debug_log as odl
from agent_rocko.operation_debug_log import OperationDebugLog

UI = Path(odl.__file__).resolve().parent / "ui"


def _rows(root):
    path = Path(root) / "operations.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def _emit(log, event_type="test.row", **values):
    return log.emit(level="INFO", event_type=event_type, component="t", message="a row", **values)


def _event_types_in_files(root):
    """Every row's event type in a folder's log files, live and rotated (lines that are not rows are passed over)."""
    found = []
    for path in sorted(Path(root).glob("operations*.jsonl*")):
        with (gzip.open(path, "rb") if path.name.endswith(".gz") else path.open("rb")) as stream:
            for line in stream.read().splitlines():
                try:
                    found.append(json.loads(line).get("event_type"))
                except Exception:
                    pass
    return found


def _old_archive(root, days_ago, size=2000):
    stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime(time.time() - days_ago * 86400)) + "000000Z"
    path = Path(root) / f"operations.{stamp}.{os.urandom(4).hex()}.jsonl.gz"
    with gzip.open(path, "wb") as stream:
        stream.write(b'{"occurred_at_ns": 1}\n' + os.urandom(size))
    return path


# --- Keeping logs: the folder's rule (R1), off the writer (R2), never a .pending in use (R3) ---------------------------

def _rule(root, days=7, cap=1024**3):
    return odl.write_retention_rule(root, days, cap)


def test_rotated_files_older_than_the_history_days_go_and_one_row_says_so(tmp_path):
    root = tmp_path / "logs"
    root.mkdir()
    _rule(root, days=3)
    old, older = _old_archive(root, 5), _old_archive(root, 10)
    recent, newest = _old_archive(root, 1), _old_archive(root, 0.5)
    log = OperationDebugLog(root)
    _emit(log, "first.row")  # The first write asks for a check; a quiet folder is checked again within the hour.
    assert log.settle(10)
    assert not old.exists() and not older.exists() and recent.exists() and newest.exists()
    report, = [row for row in _rows(root) if row["event_type"] == "operation_log.archives_expired"]
    assert report["details"]["by_age"] == 2 and report["details"]["history_days"] == 3
    assert report["details"]["bytes"] > 0 and report["outcome"] == "removed"


def test_over_the_cap_the_oldest_go_and_the_newest_rotated_file_stays(tmp_path):
    root = tmp_path / "logs"
    root.mkdir()
    _rule(root, cap=3 * 1024)
    archives = [_old_archive(root, days, size=1500) for days in (2.0, 1.5, 1.0, 0.5)]
    log = OperationDebugLog(root)
    _emit(log)
    assert log.settle(10)
    kept = [path for path in archives if path.exists()]
    assert kept and kept[-1] == archives[-1] and not archives[0].exists()
    assert sum(path.stat().st_size for path in kept) <= 3 * 1024 or len(kept) == 1
    report, = [row for row in _rows(root) if row["event_type"] == "operation_log.archives_expired"]
    assert report["details"]["by_cap"] == len(archives) - len(kept)


def test_a_folder_without_a_rule_file_keeps_the_count_of_8_as_before(tmp_path):
    """A log built with no arguments (resources, harness, components, protocols...) in a folder with no rule file:
    old files are not removed by age, and rotation keeps 8 rotated files, as before 340a."""
    root = tmp_path / "logs"
    root.mkdir()
    archives = [_old_archive(root, days, size=100) for days in (40, 30, 20, 10, 9, 8, 7, 6, 5, 4)]
    log = OperationDebugLog(root, max_file_bytes=1200, max_record_bytes=900)
    _emit(log, details={"padding": "x" * 220})
    assert log.settle(10)
    assert all(path.exists() for path in archives), "no age rule without a rule file"
    for index in range(6):  # Rotates.
        _emit(log, details={"index": index, "padding": "x" * 220})
    assert log.settle(10)
    assert len(log._archives()) == odl.DEFAULT_RETAINED_LOG_ARCHIVES
    assert "operation_log.archives_expired" not in _event_types_in_files(root)


def test_archives_does_not_double_count_pending_when_gz_sibling_exists(tmp_path):
    root = tmp_path / "logs"
    root.mkdir()
    gz = _old_archive(root, 1, size=100)
    pending = root / (gz.name[:-3] + ".pending")
    pending.write_bytes(b'{"occurred_at_ns": 1}\n')
    log = OperationDebugLog(root)
    assert log._archives() == [gz]


def test_an_explicit_count_keeps_the_count_rule_and_writes_no_report(tmp_path):
    log = OperationDebugLog(tmp_path / "logs", max_file_bytes=1200, max_record_bytes=900, retained_archives=2)
    for index in range(12):
        _emit(log, details={"index": index, "padding": "x" * 220})
    assert log.settle(10)
    assert 1 <= len(list(log.log_root.glob("operations.*.jsonl.gz"))) <= 2
    assert not [row for row in log.tail(limit=100) if row["event_type"] == "operation_log.archives_expired"]


def test_every_object_writing_a_folder_applies_its_rule_file(tmp_path):
    """The rule belongs to the folder: a second object (even one built with a count) applies the same rule."""
    root = tmp_path / "logs"
    root.mkdir()
    _rule(root, days=3)
    old, newer = _old_archive(root, 5), _old_archive(root, 1)  # The newest rotated file always stays.
    other = OperationDebugLog(root, retained_archives=2)
    _emit(other, "from.the.other.object")
    assert other.settle(10)
    assert not old.exists() and newer.exists()


def test_a_rule_file_that_cannot_be_read_deletes_nothing_and_says_so(tmp_path):
    root = tmp_path / "logs"
    root.mkdir()
    (root / odl.RETENTION_RULE_NAME).write_text("{not json", encoding="utf-8")
    old = _old_archive(root, 400)
    log = OperationDebugLog(root, max_file_bytes=1200, max_record_bytes=900, retained_archives=1)
    for index in range(6):  # Rotations too: no count rule either, the folder has a rule file.
        _emit(log, details={"index": index, "padding": "x" * 220})
    assert log.settle(10)
    assert old.exists() and len(log._archives()) > 1
    said = [row for row in _rows(root) if row["event_type"] == "operation_log.archives_expired"]
    assert said and all(row["details"] == {"rule_unreadable": 1} and row["level"] == "WARNING" for row in said)


@pytest.mark.parametrize("content", ['{"rule": "count"}', '{"rule": "age_and_cap", "history_days": 0, "cap_bytes": 5}',
                                     '{"rule": "age_and_cap", "history_days": 7, "cap_bytes": "5"}', "[]"])
def test_a_rule_file_that_makes_no_sense_is_unreadable(tmp_path, content):
    (tmp_path / odl.RETENTION_RULE_NAME).write_text(content, encoding="utf-8")
    assert odl.read_retention_rule(tmp_path) == odl.RETENTION_RULE_UNREADABLE
    assert odl.read_retention_rule(tmp_path / "none") is None


def test_the_rule_file_is_written_whole_and_named_apart_from_logs_and_the_index(tmp_path):
    from agent_rocko import log_index
    path = _rule(tmp_path, days=9, cap=12345)
    assert odl.read_retention_rule(tmp_path) == (9, 12345)
    assert [entry.name for entry in tmp_path.iterdir()] == [odl.RETENTION_RULE_NAME], "no temporary file left"
    assert not log_index._ARCHIVE.match(path.name) and path.name != log_index._LIVE
    assert not any(path.match(pattern) for pattern in ("operations.*.jsonl.gz", "operations.*.jsonl.pending",
                                                       "operations.*.jsonl.gz.tmp", "operations.*.jsonl.gz.*.tmp"))


def test_expiry_runs_on_the_compress_thread_and_a_write_never_waits_on_it(tmp_path, monkeypatch):
    root = tmp_path / "logs"
    root.mkdir()
    _rule(root)
    gate, threads = threading.Event(), []

    def slow(self):
        threads.append(threading.current_thread().name)
        gate.wait(10)
    monkeypatch.setattr(OperationDebugLog, "_expire_by_rule", slow)
    log = OperationDebugLog(root, max_file_bytes=1200, max_record_bytes=900)
    started = time.monotonic()
    for index in range(8):  # The first write and every rotation ask for expiry.
        _emit(log, details={"index": index, "padding": "x" * 220})
    assert time.monotonic() - started < 2, "no write waited on expiry"
    gate.set()
    assert log.settle(10)
    assert threads and set(threads) == {"ar-operation-log-compress"}


def test_a_pending_file_is_kept_unless_older_than_the_history_days(tmp_path):
    root = tmp_path / "logs"
    root.mkdir()
    _rule(root, days=3, cap=1)  # Over the cap at once: every rotated file but the newest would go.
    recent, old = _old_archive(root, 1), _old_archive(root, 5)
    recent_pending = recent.rename(recent.with_name(recent.name[:-3] + ".pending"))
    old_pending = old.rename(old.with_name(old.name[:-3] + ".pending"))
    newest = _old_archive(root, 0.5)
    log = OperationDebugLog(root)
    log._expire_by_rule()
    assert recent_pending.exists(), "a compressor may still be reading it"
    assert not old_pending.exists(), "older than the history days: no compressor of this run is on it"
    assert newest.exists()


def test_the_start_writes_the_rule_for_the_main_and_read_logs_and_the_read_log_is_a_plain_log(tmp_path, monkeypatch):
    from agent_rocko import cli
    monkeypatch.setattr(cli, "_READ_LOGS", {})
    monkeypatch.setenv(odl.LOG_HISTORY_DAYS_ENV, "14")
    main = OperationDebugLog(tmp_path / "m")
    index = cli._start_log_index(main)
    try:
        assert index is not None
    finally:
        index.stop()
    assert odl.read_retention_rule(tmp_path / "m") == (14, odl.log_disk_cap_bytes("main"))
    assert odl.read_retention_rule(tmp_path / "m" / "reads") == (14, odl.log_disk_cap_bytes("reads"))
    read_log = cli._read_log(main)
    assert read_log.retained_archives == odl.DEFAULT_RETAINED_LOG_ARCHIVES
    settings, = [row for row in _rows(tmp_path / "m") if row["event_type"] == "operation_log.settings"]
    assert settings["details"]["retention"] == {"main": "age_and_cap", "reads": "age_and_cap"}
    monkeypatch.setattr(odl, "write_retention_rule", lambda *args: 1 / 0)  # R18: a write that fails.
    cli._start_log_index(main).stop()
    settings = [row for row in _rows(tmp_path / "m") if row["event_type"] == "operation_log.settings"][-1]
    assert settings["details"]["retention"]["reads"] == (
        f"older age_and_cap (14 days, cap {odl.log_disk_cap_bytes('reads')} bytes) "
        "(rule file not written: ZeroDivisionError)")


def test_a_file_that_vanishes_before_its_unlink_costs_no_further_file(tmp_path, monkeypatch):
    """R17: another writer of the folder removed it between the listing and the unlink; its bytes still leave the
    total, so no extra file goes for the cap."""
    root = tmp_path / "logs"
    root.mkdir()
    oldest, *rest = [_old_archive(root, days, size=1500) for days in (2.0, 1.5, 1.0, 0.5)]
    _rule(root, cap=sum(path.stat().st_size for path in rest))  # Under the cap once the oldest is gone.
    real = Path.unlink

    def vanished_first(self, *args, **kwargs):
        if self == oldest:
            real(self)  # The other writer's unlink.
            raise FileNotFoundError(str(self))
        return real(self, *args, **kwargs)
    monkeypatch.setattr(Path, "unlink", vanished_first)
    OperationDebugLog(root)._expire_by_rule()
    assert not oldest.exists() and all(path.exists() for path in rest)
    assert "operation_log.archives_expired" not in _event_types_in_files(root), "nothing removed by this writer"


@pytest.mark.parametrize("value,expected", [(None, 7), ("30", 30), ("0", 7), ("366", 7), ("x", 7)])
def test_history_days_come_from_settings_within_range(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv(odl.LOG_HISTORY_DAYS_ENV, raising=False)
    else:
        monkeypatch.setenv(odl.LOG_HISTORY_DAYS_ENV, value)
    assert odl.log_history_days() == expected


def test_the_cap_is_shared_by_the_main_log_the_read_log_and_the_index(monkeypatch):
    monkeypatch.delenv(odl.LOG_DISK_CAP_MB_ENV, raising=False)
    parts = {share: odl.log_disk_cap_bytes(share) for share in ("main", "reads", "index")}
    assert parts == {"main": 1024 * 2**20, "reads": int(204.8 * 2**20), "index": int(819.2 * 2**20)}
    assert sum(odl.LOG_CAP_SHARES.values()) == pytest.approx(1.0)


# --- tail: a row filter, a time floor, a time stop and what was covered -------------------------------------------------

def test_tail_filters_skips_older_files_and_says_what_it_covered(tmp_path):
    log = OperationDebugLog(tmp_path / "logs", max_file_bytes=1200, max_record_bytes=900)
    for index in range(10):
        _emit(log, details={"index": index, "padding": "x" * 220})
    assert log.settle(10)
    coverage = {}
    rows = log.tail(limit=3, match=lambda row: row["details"]["index"] % 2 == 0, coverage=coverage)
    assert [row["details"]["index"] for row in rows] == [4, 6, 8]
    assert coverage["cut_by_limit"] is True and coverage["oldest_ns"] <= coverage["newest_ns"]
    future = time.time_ns() + 10**9
    coverage = {}
    log.tail(limit=100, since_ns=future, coverage=coverage)
    assert coverage["files_read"] == 1 and coverage["files_skipped_by_time"] >= 1, "only the live file is read"


def test_tail_stopped_by_time_returns_the_files_read_whole_and_says_so(tmp_path):
    log = OperationDebugLog(tmp_path / "logs", max_file_bytes=1200, max_record_bytes=900)
    for index in range(10):
        _emit(log, details={"index": index, "padding": "x" * 220})
    assert log.settle(10)
    whole = log.tail(limit=100)
    asked = []
    coverage = {}
    rows = log.tail(limit=100, coverage=coverage, stop_check=lambda: asked.append(1) or len(asked) > 1)
    assert coverage["cut_by_time"] is True and coverage["files_read"] == 1
    assert rows == whole[-len(rows):] and 0 < len(rows) < len(whole), "the newest file, read whole"
    assert coverage["oldest_ns"] == rows[0]["occurred_at_ns"] and coverage["newest_ns"] == rows[-1]["occurred_at_ns"]


# --- Settings ----------------------------------------------------------------------------------------------------------

def test_the_three_settings_are_checked_and_exported():
    from agent_rocko.harness_settings import defaults, normalize_settings, startup_environment
    snapshot = lambda settings: {"settings": settings, "revision": 1, "sha256": "0" * 64}
    for name in ("AR_LOG_HISTORY_DAYS", "AR_LOG_DISK_CAP_MB", "AR_LOG_PAGE_POLL_ROWS"):
        assert name not in startup_environment(snapshot(defaults()), {}), "unset: the defaults in the code"
    settings = normalize_settings({**defaults(), "log_history_days": 14, "log_disk_cap_mb": 4096,
                                   "page_poll_rows": "sampled"})
    exported = startup_environment(snapshot(settings), {})
    assert (exported["AR_LOG_HISTORY_DAYS"], exported["AR_LOG_DISK_CAP_MB"], exported["AR_LOG_PAGE_POLL_ROWS"]) == (
        "14", "4096", "sampled")
    for wrong in ({"log_history_days": 0}, {"log_history_days": 366}, {"log_history_days": "7"},
                  {"log_disk_cap_mb": 255}, {"page_poll_rows": "always"}):
        with pytest.raises(ValueError):
            normalize_settings({**defaults(), **wrong})


def test_the_settings_page_shows_them_and_says_no_restart_is_needed():
    page = (UI / "endpoint-settings.js").read_text(encoding="utf-8")
    for key in ("log_history_days", "log_disk_cap_mb", "page_poll_rows"):
        start = page.index("harnessDraft." + key)
        assert "No restart needed." in page[start:start + 1500], key  # harness_settings_live: they apply when saved.


# --- The page's timed reads ----------------------------------------------------------------------------------------------

def test_only_the_page_s_timers_ask_for_the_poll_marker():
    client = (UI / "application-client.js").read_text(encoding="utf-8")
    assert client.count("headers[POLL_HEADER] = \"1\"") == 2, "invoke and stream, each only when asked"
    assert "pollMarked]" in client, "a poll and a click never share one request"
    asked = {name: (UI / name).read_text(encoding="utf-8").count("poll: true") + (UI / name).read_text(
        encoding="utf-8").count("refresh(true)") for name in ("product-state-client.js", "runtime-update-client.js",
                                                              "saved-chat-activity.js", "conversation-client.js")}
    assert all(asked.values()), asked


EMPTY = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


@pytest.fixture
def authority(monkeypatch):
    from agent_rocko import cli, first_party_ui as fpu
    from agent_rocko.first_party_ui import FirstPartyUiSessionAuthority
    monkeypatch.setattr(fpu, "_PAGE_POLL_RULE", cli._page_poll_allowed)  # As AR's start sets it.
    events = []
    authority = FirstPartyUiSessionAuthority(("system:read",), audit_sink=events.append)
    issued = authority.issue_or_resume(None)
    return authority, events, dict(cookie_token=issued.cookie_token, csrf_token=issued.csrf_token,
                                   body_sha256=EMPTY, request_bytes=0)


def test_the_marker_is_read_only_on_a_get_and_lives_while_the_request_does(authority):
    from agent_rocko import first_party_ui as fpu
    authority, events, common = authority
    common = {**common, "path": "/api/v1/x"}
    timed = authority.authorize(request_id="poll-1", method="GET", page_poll=True, **common)
    clicked = authority.authorize(request_id="click-1", method="GET", **common)
    posted = authority.authorize(request_id="post-1", method="POST", page_poll=True, **common)
    assert timed.page_poll and not clicked.page_poll and not posted.page_poll
    assert fpu.page_poll_request("poll-1") and not fpu.page_poll_request("click-1")
    admitted = {event["request_id"]: event["details"] for event in events if event["event_type"] == "ui.request.admitted"}
    assert admitted["poll-1"]["poll"] is True and "poll" not in admitted["click-1"]
    authority.release(timed, outcome="completed", status=200)
    done, = [event for event in events if event["event_type"] == "ui.request.completed"]
    assert done["details"]["poll"] is True and not fpu.page_poll_request("poll-1")
    assert fpu._poll_header({"x-agent-rocko-poll": "1"}) and not fpu._poll_header({})


def test_without_the_server_s_rule_no_request_is_a_page_poll(authority, monkeypatch):
    from agent_rocko import first_party_ui as fpu
    authority, _, common = authority
    monkeypatch.setattr(fpu, "_PAGE_POLL_RULE", None)
    assert not authority.authorize(request_id="poll-2", method="GET", page_poll=True, path="/api/v1/x", **common).page_poll
    monkeypatch.setattr(fpu, "_PAGE_POLL_RULE", lambda path, query: 1 / 0)
    assert not authority.authorize(request_id="poll-3", method="GET", page_poll=True, path="/api/v1/x", **common).page_poll


@pytest.mark.parametrize("mode", ["own_log", "sampled", "off"])
def test_a_marked_get_that_changes_state_stays_in_the_main_log_unless_its_action_is_a_routine_read(
        authority, two_logs, monkeypatch, mode):
    """R14: the server decides, not the header. Each GET_CHANGES_STATE path, marked, with no action, a state-changing
    action or two actions, is an ordinary request in every mode; the page session's own GET is never admitted here
    (its path is outside /api/v1/), and the rule refuses it too. A component read whose one action is in the declared
    routine-read list is a page poll."""
    cli, main, reads, root = two_logs
    monkeypatch.setattr(cli, "_PAGE_POLLS", cli._PagePollRows(mode))
    authority, events, common = authority
    asked = []
    for capability, (path, _) in cli.GET_CHANGES_STATE.items():
        if not path.startswith("/api/v1/"):
            assert not cli._page_poll_allowed(path, ""), capability
            continue
        for query in ("", "action=refresh", "action=runtime_update_check", "action=runtime_updates&action=refresh"):
            asked.append(path + "?" + query)
            admission = authority.authorize(request_id="r" + str(len(asked)), method="GET", page_poll=True,
                                            path=path, query=query, **common)
            assert not admission.page_poll, asked[-1]
            authority.release(admission, outcome="completed", status=200)
    routine = authority.authorize(request_id="routine", method="GET", page_poll=True, path="/api/v1/components",
                                  query="action=runtime_updates", **common)
    assert routine.page_poll
    authority.release(routine, outcome="completed", status=200)
    sink = cli._first_party_ui_audit_sink(main, reads)
    for event in events:
        sink(event)
    in_main = [row for row in _rows(root) if row["event_type"].startswith("ui.request.")]
    assert len(in_main) == 2 * len(asked), "admitted and completed rows of every ordinary request"
    assert all("poll" not in row["details"] for row in in_main)
    polls = [row for row in _rows(root / "reads") if row["details"].get("poll")]
    assert len(polls) == {"own_log": 2, "sampled": 2, "off": 0}[mode]


def _ui(event_type, outcome, status=None, poll=True, path="/api/v1/components"):
    details = {"method": "GET", "path": path, **({"poll": True} if poll else {})}
    if status is not None:
        details["status"] = status
    return {"session_id": "s", "request_id": "r", "event_type": event_type, "outcome": outcome, "details": details}


@pytest.fixture
def two_logs(tmp_path, monkeypatch):
    from agent_rocko import cli
    main, reads = OperationDebugLog(tmp_path / "m"), OperationDebugLog(tmp_path / "m" / "reads")
    return cli, main, reads, tmp_path / "m"


@pytest.mark.parametrize("mode,in_reads", [("own_log", 6), ("sampled", 2), ("off", 0)])
def test_timed_page_reads_go_where_the_setting_says(two_logs, monkeypatch, mode, in_reads):
    cli, main, reads, root = two_logs
    monkeypatch.setattr(cli, "_PAGE_POLLS", cli._PagePollRows(mode))
    sink = cli._first_party_ui_audit_sink(main, reads)
    for _ in range(3):  # A component poll (finding 5): before, these stayed in the main log.
        sink(_ui("ui.request.admitted", "admitted"))
        sink(_ui("ui.request.completed", "completed", 200))
    assert not _rows(root) and len(_rows(root / "reads")) == in_reads


def test_a_sampled_row_says_how_many_were_left_out(two_logs, monkeypatch):
    cli, main, reads, root = two_logs
    sampler = cli._PagePollRows("sampled")
    monkeypatch.setattr(cli, "_PAGE_POLLS", sampler)
    sink = cli._first_party_ui_audit_sink(main, reads)
    for _ in range(3):
        sink(_ui("ui.request.admitted", "admitted"))
    for key in sampler._last:
        sampler._last[key] -= cli.PAGE_POLL_SAMPLE_SECONDS + 1  # A minute later.
    sink(_ui("ui.request.admitted", "admitted"))
    rows = _rows(root / "reads")
    assert len(rows) == 2 and rows[1]["details"]["poll_rows_left_out"] == 2


@pytest.mark.parametrize("mode", ["own_log", "sampled", "off"])
def test_a_failed_poll_and_a_click_are_never_poll_rows(two_logs, monkeypatch, mode):
    cli, main, reads, root = two_logs
    monkeypatch.setattr(cli, "_PAGE_POLLS", cli._PagePollRows(mode))
    sink = cli._first_party_ui_audit_sink(main, reads)
    sink(_ui("ui.request.completed", "failed", 500))
    sink(_ui("ui.request.completed", "completed", 404))
    sink(_ui("ui.request.completed", "completed", 200, poll=False))  # A click on a component read: as before.
    assert [row["details"]["status"] for row in _rows(root)] == [500, 404, 200]


def test_a_timed_service_read_follows_the_setting_and_a_failure_stays(two_logs, monkeypatch):
    from agent_rocko import first_party_ui as fpu
    cli, main, reads, root = two_logs
    monkeypatch.setattr(cli, "_PAGE_POLLS", cli._PagePollRows("off"))
    monkeypatch.setitem(fpu._PAGE_POLLS, "poll-1", None)
    sink = cli._combined_application_service_audit_sink(main, Mock(), read_log=reads)
    event = {"event_type": "capability.invoke.completed", "request_id": "poll-1", "capability_id": "models.fleet",
             "principal_id": "first-party-ui:s", "operation_id": None, "transport": "http", "remote": False,
             "elapsed_ms": 2, "request_method": "GET"}
    sink(event)
    sink({**event, "request_id": "click-1"})
    sink({**event, "event_type": "capability.invoke.failed", "error_code": "x"})
    assert [row["correlation"]["request_id"] for row in _rows(root)] == ["poll-1"], "the failure stays in the main log"
    assert [row["correlation"]["request_id"] for row in _rows(root / "reads")] == ["click-1"]


def test_the_settings_in_force_and_the_index_start_leave_rows(tmp_path):
    from agent_rocko import cli
    main = OperationDebugLog(tmp_path / "m")
    index = cli._start_log_index(main)
    try:
        assert index is not None and index.catch_up(0.2) is False  # Source342a (X1): held until AR serves.
        index.ready()
        deadline = time.monotonic() + 10  # Fix Y3: no search waits for the first reading; wait for it here.
        while not index.status()["caught_up"] and time.monotonic() < deadline:
            time.sleep(0.02)
        assert index.catch_up(10)
    finally:
        index.stop()
    types = [row["event_type"] for row in _rows(tmp_path / "m")]
    assert "operation_log.settings" in types and "log_index.started" in types


# --- The observability sink leaves the writer's thread ------------------------------------------------------------------

def test_a_slow_observability_store_never_holds_a_log_write(tmp_path):
    from agent_rocko.observability import OperationLogSinkQueue
    gate, stored = threading.Event(), []

    def slow(record):
        gate.wait(10)
        stored.append(record["event_type"])
    slow.wanted = lambda record: record["event_type"].startswith("governance.")
    queue_sink = OperationLogSinkQueue(slow)
    log = OperationDebugLog(tmp_path / "logs")
    log.add_record_sink(queue_sink)
    started = time.monotonic()
    _emit(log, "governance.changed")
    _emit(log, "chat.turn")  # Not wanted: never queued.
    assert time.monotonic() - started < 2, "the write did not wait for the store"
    gate.set()
    assert queue_sink.flush(10) and stored == ["governance.changed"]


def test_a_full_queue_drops_counts_and_reports_once_a_minute(tmp_path):
    from agent_rocko.observability import OperationLogSinkQueue
    gate, said = threading.Event(), []
    queue_sink = OperationLogSinkQueue(lambda record: gate.wait(10), lambda **row: said.append(row), maxsize=1)
    for _ in range(5):
        queue_sink({"event_type": "governance.x"})
    assert queue_sink.dropped >= 3
    gate.set()
    assert queue_sink.flush(10)
    reports = [row for row in said if row["event_type"] == "observability.log_sink_trouble"]
    assert len(reports) == 1 and reports[0]["details"]["dropped"] >= 3
    for _ in range(5):
        queue_sink({"event_type": "governance.x"})
    assert queue_sink.flush(10) and len([row for row in said
                                         if row["event_type"] == "observability.log_sink_trouble"]) == 1


def test_the_sink_s_thread_starts_when_the_sink_is_made():
    from agent_rocko.observability import OperationLogSinkQueue
    queue_sink = OperationLogSinkQueue(lambda record: None)
    assert queue_sink._thread.is_alive() and not hasattr(queue_sink, "_ensure_thread")
    queue_sink.close(1)


def test_close_drains_the_queue_and_writes_one_last_row(tmp_path):
    from agent_rocko.observability import OperationLogSinkQueue
    stored, said = [], []
    queue_sink = OperationLogSinkQueue(lambda record: stored.append(record["event_type"]),
                                       lambda **row: said.append(row))
    for number in range(50):
        queue_sink({"event_type": "governance.x" + str(number)})
    totals = queue_sink.close(2)
    assert len(stored) == 50 and totals["left_at_close"] == 0 and not queue_sink._thread.is_alive()
    closed, = [row for row in said if row["event_type"] == "observability.log_sink_closed"]
    assert closed["details"]["written"] == 50 and closed["outcome"] == "completed"
    queue_sink({"event_type": "governance.late"})
    assert queue_sink.refused_after_close == 1 and len(stored) == 50
    queue_sink.close(2)
    assert len([row for row in said if row["event_type"] == "observability.log_sink_closed"]) == 1, "one last row"


def test_close_is_bounded_and_counts_the_rows_still_queued():
    from agent_rocko.observability import OperationLogSinkQueue
    gate, said = threading.Event(), []
    queue_sink = OperationLogSinkQueue(lambda record: gate.wait(10), lambda **row: said.append(row))
    for _ in range(5):
        queue_sink({"event_type": "governance.x"})
    started = time.monotonic()
    totals = queue_sink.close(0.3)
    assert time.monotonic() - started < 1.5, "the shutdown was not held past the bound"
    assert totals["left_at_close"] >= 3
    closed, = [row for row in said if row["event_type"] == "observability.log_sink_closed"]
    assert closed["details"]["left_at_close"] == totals["left_at_close"] and closed["outcome"] == "degraded"
    gate.set()


def test_the_shutdown_helper_stops_the_index_and_the_queue_each_bounded(tmp_path):
    from agent_rocko import cli
    from agent_rocko.log_index import LogIndex
    from agent_rocko.observability import OperationLogSinkQueue
    calls = []
    queue_sink = OperationLogSinkQueue(lambda record: None)
    index = LogIndex(tmp_path / "logs")
    index.start()
    real_close, real_stop = queue_sink.close, index.stop
    queue_sink.close = lambda timeout: calls.append(("close", timeout)) or real_close(timeout)
    index.stop = lambda timeout: calls.append(("stop", timeout)) or real_stop(timeout)
    started = time.monotonic()
    cli._stop_log_helpers(queue_sink, index)
    cli._stop_log_helpers(queue_sink, index)  # Twice (a retried shutdown): still fine.
    cli._stop_log_helpers(None, None)
    assert time.monotonic() - started < 5
    assert calls[:2] == [("close", cli.LOG_HELPER_STOP_SECONDS), ("stop", cli.LOG_HELPER_STOP_SECONDS)]
    assert not queue_sink._thread.is_alive() and not index._thread.is_alive()


def test_the_real_sink_s_filter_matches_what_it_stores():
    from agent_rocko.observability import ObservabilityAuthority
    sink = ObservabilityAuthority.operation_log_event_sink(Mock())
    assert sink.wanted({"event_type": "self_build.qualification.done", "level": "INFO"})
    assert sink.wanted({"event_type": "chat.turn", "level": "ERROR"})
    assert sink.wanted({"event_type": "chat.turn", "level": "INFO", "outcome": "failed"})
    assert not sink.wanted({"event_type": "chat.turn", "level": "INFO", "outcome": "completed"})
    assert not sink.wanted({"event_type": "Not.Lower", "level": "ERROR"})


def test_the_contract_and_the_transport_know_the_search_fields():
    from agent_rocko.api_contracts import _OPENAPI_QUERY_PARAMETER_SCHEMAS as schemas
    from agent_rocko.application_service_http import APPLICATION_SERVICE_QUERY_PARAMETER_TYPES as types
    for field in ("action", "since_ns", "until_ns", "contains", "level", "component", "outcome", "event_type_prefix",
                  "task_id", "stores", "include"):
        assert ("logs.read", field) in schemas, field
    assert types[("logs.read", "since_ns")] == "integer" and types[("logs.read", "stores")] == "string_array"
