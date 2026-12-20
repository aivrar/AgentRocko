"""Source347a (baby step 7, the guardian fixes): the Windows guardian's own log read through logs.read as a third
store, "guardian", beside main and reads. Made-up rows in the guardian's shape, through the real handler.

Read-only and scanned, never indexed; searched only when a search names it (a search that does not is answered
exactly as before); rows in the shape the model reads (occurred_at_ns, component guardian, event_type, outcome,
details), each value passed only by log_detail's rules and the rest named in details.withheld, never copied; paging
by time with the other stores, no row twice or missed; and nothing about the file can fail a read.
"""

from __future__ import annotations

import collections
import json
import os
import random
import time
import types

import pytest

from agent_rocko import log_application_services as las
from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.log_application_services import build_log_application_service_binding, guardian_log_path
from agent_rocko.log_index import LogIndex
from agent_rocko.operation_debug_log import OperationDebugLog

BASE = time.time_ns() - 3600 * 10**9
GUARDIAN_ID = "agent-rocko.windows-guardian/1"
SECRET_TEXT = "wsl --import failed: Access is denied at C:\\Users\\someone\\guardian"


class _Context:
    tool_result_bytes = 64 * 1024  # The model's path.

    def __init__(self, deadline_ns=None):
        if deadline_ns is not None:
            self.deadline_monotonic_ns = deadline_ns

    def cancelled(self):
        return False

    def deadline_expired(self):
        return False


def _guardian(n, event_type, outcome, **details):
    return {"schema_version": 1, "observed_at_ns": BASE + n, "guardian_id": GUARDIAN_ID, "event_type": event_type,
            "outcome": outcome, "details": details}


# The guardian's rows as the auditor quoted them, plus the free-text kinds it named (error, reason, log).
SAMPLES = [
    _guardian(10, "guardian.runtime.started", "started", build_id="build-c7a9e1"),
    _guardian(20, "guardian.runtime.startup-stalled", "no-progress", build_id="build-c7a9e1", waited_ms="704836",
              quiet_ms="420441", last_sample="guest_logs=136:1794611997 15653687:1794611478 launch_log=778"),
    _guardian(30, "guardian.runtime.exited", "clean", build_id="build-c7a9e1", exit_code="0"),
    _guardian(40, "guardian.wsl-replacement.blocked", "blocked", error=SECRET_TEXT, reason="distro-busy"),
    _guardian(50, "guardian.safe-mode.entered", "entered", reason="three startup kills in a row"),
    _guardian(60, "guardian.application-source.result", "completed",
              request_id="startup-629d0c-1794718715854900966", source_revision="2b98d0fc41"),
    _guardian(70, "guardian.backups.pruned", "completed", log="C:\\AgentRocko\\guardian-state\\backups\\old.log"),
    _guardian(80, "guardian.runtime.ready", "passed", build_id="build-c7a9e1"),
]


def _write_guardian(folder, rows, tail=b""):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "operations.jsonl"
    path.write_bytes(b"".join(json.dumps(row).encode() + b"\n" for row in rows) + tail)
    return path


def _main_log(root, rows=()):
    root.mkdir(parents=True, exist_ok=True)
    with open(root / "operations.jsonl", "w", encoding="utf-8") as out:
        for event_id, occurred in rows:
            out.write(json.dumps({"event_id": event_id, "occurred_at_ns": occurred, "level": "INFO",
                                  "component": "t", "event_type": "main.row", "message": "a row",
                                  "correlation": {"workflow_id": "wf-main"}, "details": {}}) + "\n")
    return OperationDebugLog(root)


def _handler(tmp_path, guardian_path, main_rows=(("m1", BASE + 15), ("m2", BASE + 65)), index=None):
    main = _main_log(tmp_path / "logs", main_rows)
    return build_log_application_service_binding(main, index=index, guardian_log_of=lambda: guardian_path).handler


@pytest.fixture
def sample(tmp_path):
    path = _write_guardian(tmp_path / "guardian-state", SAMPLES)
    return path, _handler(tmp_path, path)


# --- What a row says, and what it never copies ------------------------------------------------------------------------

def test_guardian_rows_read_in_the_model_s_shape_with_typed_values_only(sample):
    path, handler = sample
    before = (path.read_bytes(), os.stat(path).st_mtime_ns, sorted(os.listdir(path.parent)))
    result = handler(_Context(), {"stores": ["guardian"], "limit": 100})
    rows = {row["event_type"]: row for row in result["records"]}
    assert [row["occurred_at_ns"] for row in result["records"]] == [BASE + n for n in range(10, 90, 10)]
    assert all(row["component"] == "guardian" and row["occurred_at"].endswith("Z") for row in result["records"])
    assert rows["guardian.runtime.startup-stalled"] == {
        "occurred_at": rows["guardian.runtime.startup-stalled"]["occurred_at"], "occurred_at_ns": BASE + 20,
        "component": "guardian", "event_type": "guardian.runtime.startup-stalled", "outcome": "no-progress",
        "details": {"build_id": "build-c7a9e1", "waited_ms": "704836", "quiet_ms": "420441",
                    "withheld": ["details.last_sample"]}}
    assert rows["guardian.runtime.exited"]["details"] == {"build_id": "build-c7a9e1", "exit_code": "0"}
    assert rows["guardian.wsl-replacement.blocked"]["details"] == {"reason": "distro-busy",
                                                                  "withheld": ["details.error"]}
    assert rows["guardian.safe-mode.entered"]["details"] == {"withheld": ["details.reason"]}
    assert rows["guardian.application-source.result"]["details"] == {
        "request_id": "startup-629d0c-1794718715854900966", "source_revision": "2b98d0fc41"}
    assert rows["guardian.backups.pruned"]["details"] == {"withheld": ["details.log"]}
    text = json.dumps(result)
    for never in (SECRET_TEXT, "Access is denied", "three startup kills", "guest_logs", "old.log", GUARDIAN_ID):
        assert never not in text, never
    store = result["searched"]["stores"]["guardian"]
    assert store["searched"] is True and store["rows_read"] == 8 and store["cut_by_limit"] is False
    assert (store["covered_from_ns"], store["covered_to_ns"]) == (BASE + 10, BASE + 80)
    assert result["searched"]["not_searched"] == {"main": "not asked (add it to stores)",
                                                  "reads": "not asked (add it to stores)"}
    assert result["searched"]["index"]["state"] == "not_used"
    assert before == (path.read_bytes(), os.stat(path).st_mtime_ns, sorted(os.listdir(path.parent)))  # Read-only.


def test_a_value_is_kept_whole_or_named_never_cut_or_copied(tmp_path):
    row = _guardian(5, "Guardian Event With Spaces", "an outcome with spaces", **{
        "token": "sk-ant-api03-" + "a" * 40, "prompt": "plain", "count": 3, "ratio": 0.5, "flag": True, "nan": float("nan"),
        "a key with spaces": "x", "empty": None, "nested": {"a": 1}, "long_id": "i" * 513})
    row["extra_field"] = "anything"
    path = _write_guardian(tmp_path / "g", [row])
    result = _handler(tmp_path, path)(_Context(), {"stores": ["guardian"]})
    got, = result["records"]
    assert "event_type" not in got and "outcome" not in got
    assert got["details"] == {"count": 3, "ratio": 0.5, "flag": True, "withheld": [
        "event_type", "outcome", "details.token", "details.prompt", "details.nan", "details", "details.nested", "details.long_id",
        "extra_field"]}
    assert "sk-ant" not in json.dumps(result)


# --- Searched only when named; otherwise exactly as before -------------------------------------------------------------

def _strip_timing_ms(value):
    if isinstance(value, dict):
        return {k: _strip_timing_ms(v) for k, v in value.items() if not k.endswith("_ms")}
    if isinstance(value, list):
        return [_strip_timing_ms(item) for item in value]
    return value


@pytest.mark.parametrize("payload", [{}, {"limit": 1}, {"stores": ["main", "reads"]}, {"action": "event_types"},
                                     {"task_id": "wf-main"}, {"since_ns": BASE + 20}, {"stores": ["reads"]},
                                     {"stores": ["reads"], "action": "event_types"}])
def test_a_search_that_does_not_name_the_guardian_is_answered_as_before(tmp_path, payload):
    path = _write_guardian(tmp_path / "g", SAMPLES)
    with_file = _handler(tmp_path / "a", path)(_Context(), dict(payload))
    without = _handler(tmp_path / "b", None)(_Context(), dict(payload))
    assert "guardian" not in json.dumps(with_file["searched"])
    assert with_file["searched"]["index"]["state"] == "off"  # Fix G4: what _index_ready says (no index here).
    assert json.dumps(_strip_timing_ms(with_file), sort_keys=True) == json.dumps(
        _strip_timing_ms(without), sort_keys=True
    )


def test_the_guardian_answers_beside_main_and_both_page_by_time(sample):
    _, handler = sample
    result = handler(_Context(), {"stores": ["main", "guardian"], "limit": 3})
    assert [row.get("event_id") or row["event_type"] for row in result["records"]] == [
        "m2", "guardian.backups.pruned", "guardian.runtime.ready"]
    assert result["has_more"] and result["next_until_ns"] == BASE + 64
    assert result["searched"]["cut_by_limit"] is True


def test_filters_apply_to_guardian_rows(sample):
    _, handler = sample
    ask = lambda **payload: [row["occurred_at_ns"] - BASE for row in handler(_Context(), {"stores": ["guardian"],
                                                                                          **payload})["records"]]
    assert ask(event_type="guardian.runtime.exited") == [30]
    assert ask(event_type_prefix="guardian.runtime.") == [10, 20, 30, 80]
    assert ask(outcome="completed") == [60, 70]
    assert ask(since_ns=BASE + 30, until_ns=BASE + 60) == [30, 40, 50, 60]
    assert ask(component="guardian", limit=2) == [70, 80]
    assert ask(level="ERROR") == [] and ask(contains="stalled") == []  # Guardian rows have no level or message.


def test_task_ids_and_correlation_leave_the_guardian_unsearched_and_said(sample):
    _, handler = sample
    for payload in ({"task_id": "wf-main"}, {"correlation": {"workflow_id": "wf-main"}}):
        result = handler(_Context(), {"stores": ["main", "guardian"], **payload})
        assert "search it by time" in result["searched"]["not_searched"]["guardian"]
        assert [row["event_id"] for row in result["records"]] == ["m1", "m2"]


def test_event_types_count_the_guardian_s_types_beside_main(sample):
    _, handler = sample
    result = handler(_Context(), {"action": "event_types", "stores": ["main", "guardian"]})
    counts = {row["event_type"]: (row["count"], row["first_ns"] - BASE, row["last_ns"] - BASE)
              for row in result["event_types"]}
    assert counts["main.row"] == (2, 15, 65) and counts["guardian.runtime.exited"] == (1, 30, 30)
    assert len(counts) == 9 and result["has_more"] is False
    alone = handler(_Context(), {"action": "event_types", "stores": ["guardian"], "event_type_prefix": "guardian.r",
                                 "limit": 2})
    assert [row["event_type"] for row in alone["event_types"]] == ["guardian.runtime.exited",
                                                                    "guardian.runtime.ready"]
    assert alone["has_more"] is True and alone["searched"]["stores"]["guardian"]["searched"] is True


# --- Nothing about the file can fail a read ---------------------------------------------------------------------------

def test_no_guardian_variable_or_no_file_or_not_a_file_is_said_and_main_answers(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENT_ROCKO_SOURCE_UPDATE_ROOT", raising=False)
    assert guardian_log_path() is None
    monkeypatch.setenv("AGENT_ROCKO_SOURCE_UPDATE_ROOT", str(tmp_path / "guardian-state" / "application-source"))
    assert guardian_log_path() == tmp_path / "guardian-state" / "operations.jsonl"
    main = _main_log(tmp_path / "logs", (("m1", BASE + 1),))
    default = build_log_application_service_binding(main).handler  # The variable's path: no file there yet.
    cases = [(default, "the guardian log file is not there"),
             (build_log_application_service_binding(main, guardian_log_of=lambda: None).handler,
              "this AR has no Windows guardian log"),
             (build_log_application_service_binding(main, guardian_log_of=lambda: tmp_path).handler,
              "the guardian log is not a plain file"),
             (build_log_application_service_binding(main, guardian_log_of=lambda: 1 / 0).handler,
              "could not be read: ZeroDivisionError")]
    for handler, reason in cases:
        for action in ("records", "event_types"):
            result = handler(_Context(), {"stores": ["main", "guardian"], "action": action})
            assert result["searched"]["not_searched"]["guardian"] == reason
            assert result["searched"]["stores"]["main"]["searched"] is True
        assert [row["event_id"] for row in handler(_Context(), {"stores": ["main", "guardian"]})["records"]] == ["m1"]


def test_a_half_written_line_a_long_line_and_rows_of_other_shapes_are_counted(tmp_path, monkeypatch):
    monkeypatch.setattr(las, "GUARDIAN_MAX_LINE_BYTES", 2048)
    long_row = _guardian(25, "guardian.runtime.started", "started", note="x" * 4000)
    lines = [json.dumps(SAMPLES[0]), json.dumps(long_row), "not json", "[1, 2]", json.dumps({"observed_at_ns": "1"}),
             json.dumps({"event_type": "guardian.x"}), "", "\xff\xfe broken", json.dumps(SAMPLES[2])]
    path = tmp_path / "g" / "operations.jsonl"
    path.parent.mkdir()
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8", "surrogateescape") + b'{"observed_at_ns": 17947')
    result = _handler(tmp_path, path)(_Context(), {"stores": ["guardian"]})
    assert [row["occurred_at_ns"] - BASE for row in result["records"]] == [10, 30]
    store = result["searched"]["stores"]["guardian"]
    assert store["partial_last_line"] is True and store["lines_too_long"] == 1
    assert store["rows_of_another_shape"] == 5 and store["rows_read"] == 2


def test_only_the_newest_part_of_a_large_file_is_read_and_said(tmp_path, monkeypatch):
    rows = [_guardian(n, "guardian.runtime.ready", "passed", build_id=f"build-{n}") for n in range(1, 401)]
    path = _write_guardian(tmp_path / "g", rows)
    monkeypatch.setattr(las, "GUARDIAN_MAX_BYTES", path.stat().st_size // 4)
    result = _handler(tmp_path, path)(_Context(), {"stores": ["guardian"], "limit": 1000})
    store = result["searched"]["stores"]["guardian"]
    got = [row["occurred_at_ns"] - BASE for row in result["records"]]
    assert store["older_rows_not_read"] is True and "newest" in store["note"]
    assert got == list(range(401 - len(got), 401)) and 90 < len(got) < 110  # Whole rows only, the newest ones.


def test_g1_a_guardian_read_cut_by_time_gives_nothing_and_the_rest_is_as_without_it(tmp_path, monkeypatch):
    """Fix G1: rows of a part-read guardian file would move next_until_ns past rows never read. The clock jumps
    past the request's deadline just as the guardian's path is asked for: the main rows are read whole first."""
    clock = [0]
    monkeypatch.setattr(las, "time", types.SimpleNamespace(monotonic_ns=lambda: clock[0]))
    rows = [_guardian(n, "guardian.runtime.ready", "passed") for n in range(1, 1001)]
    path = _write_guardian(tmp_path / "g", rows)
    main = _main_log(tmp_path / "logs", [(f"m{n}", BASE + 2 * n) for n in range(1, 400)])

    def guardian_path():
        clock[0] = 10**15
        return path
    handler = build_log_application_service_binding(main, guardian_log_of=guardian_path).handler
    for payload in ({"limit": 50}, {"limit": 50, "until_ns": BASE + 401}, {"action": "event_types"}):
        clock[0] = 0
        cut = handler(_Context(deadline_ns=10**12), {**payload, "stores": ["main", "guardian"], "allow_partial": True})
        clock[0] = 0
        alone = handler(_Context(deadline_ns=10**12), {**payload, "stores": ["main"]})
        assert cut["searched"]["not_searched"]["guardian"].startswith("the request's time ran out before the guardian")
        # cut1 (K2): the guardian's cut is a cut (state partial; without allow_partial the 408), said left out.
        assert "guardian" not in cut["searched"]["stores"] and cut["searched"]["cut_by_time"] is True
        assert cut["state"] == "partial" and cut["searched"]["left_out"] == {"guardian": las.NONE_WHOLE}
        assert cut["searched"]["read"]["guardian"] == {"state": "none_whole", "why": "time"}
        if payload.get("action") == "event_types":  # cut1 (C1): the main log's counts, at least.
            assert cut["event_types"] == alone["event_types"] and cut["lower_bound"] is True and cut["has_more"] is True
        else:  # The main log's newest rows; after a cut the page's older edge is not known, so rows of its one time
            # there may be held back for the next page (Source342a), never others.
            assert cut["records"] and cut["records"] == alone["records"][-len(cut["records"]):], payload
        with pytest.raises(ApplicationServiceError) as refused:
            clock[0] = 0
            handler(_Context(deadline_ns=10**12), {**payload, "stores": ["main", "guardian"]})
        assert refused.value.status == 408


def test_g2_a_time_no_date_can_hold_is_one_row_of_another_shape(tmp_path):
    odd = {**SAMPLES[1], "observed_at_ns": 999999999999999999999999999999}
    path = _write_guardian(tmp_path / "g", [SAMPLES[0], odd, SAMPLES[2]])
    handler = _handler(tmp_path, path)
    result = handler(_Context(), {"stores": ["guardian"]})
    assert [row["occurred_at_ns"] - BASE for row in result["records"]] == [10, 30]
    assert result["searched"]["stores"]["guardian"]["rows_of_another_shape"] == 1
    types = handler(_Context(), {"stores": ["guardian"], "action": "event_types"})
    assert sum(row["count"] for row in types["event_types"]) == 2


def test_g3_event_types_are_one_row_per_name_across_main_and_guardian(tmp_path):
    path = _write_guardian(tmp_path / "g", [_guardian(5, "main.row", "passed"), _guardian(90, "main.row", "passed"),
                                            SAMPLES[0]])
    result = _handler(tmp_path, path)(_Context(), {"action": "event_types", "stores": ["main", "guardian"]})
    assert [(row["event_type"], row["count"], row["first_ns"] - BASE, row["last_ns"] - BASE)
            for row in result["event_types"]] == [("main.row", 4, 5, 90), ("guardian.runtime.started", 1, 10, 10)]
    assert result["type_count"] == 2


# --- Paging main and guardian together by time -------------------------------------------------------------------------

def _paging_world(root, seed):
    rng = random.Random(seed)
    now, main, guardian = BASE, [], []
    for n in range(300):
        now += rng.choice((0, 0, 1, 7, 300))  # Many shared times: within main, within guardian and across them.
        if rng.random() < 0.6:
            main.append((f"m{n}", now))
        else:
            guardian.append(_guardian(now - BASE, "guardian.runtime.ready", "passed", build_id=f"build-{n}"))
    rng.shuffle(guardian)  # The guardian's file order need not be time order.
    path = _write_guardian(root / "guardian-state", guardian)
    expected = {name for name, _ in main} | {row["details"]["build_id"] for row in guardian}
    return main, path, expected


def _key(row):
    return row.get("event_id") or row["details"]["build_id"]


@pytest.mark.parametrize("seed", [3471, 3472])
@pytest.mark.parametrize("path", ["scan", "index"])
def test_paging_main_and_guardian_together_gives_every_row_exactly_once(tmp_path, seed, path):
    main_rows, guardian, expected = _paging_world(tmp_path, seed)
    main = _main_log(tmp_path / "logs", main_rows)
    index = None
    if path == "index":
        index = LogIndex(tmp_path / "logs")
        index.start()
        deadline = time.monotonic() + 30
        while not index.status()["caught_up"] and time.monotonic() < deadline:
            time.sleep(0.02)
        assert index.catch_up(10)
    handler = build_log_application_service_binding(main, index=index, guardian_log_of=lambda: guardian).handler
    report = {}
    try:
        for limit in (1, 2, 7, 40):
            seen, pages, exact = collections.Counter(), 0, 0
            payload = {"stores": ["main", "guardian"], "limit": limit}
            while True:
                result = handler(_Context(), payload)
                assert result["searched"]["source"] == path
                pages += 1
                records = result["records"]
                if result.get("same_time_rows_left"):
                    tied = records[0]["occurred_at_ns"]
                    whole = handler(_Context(), {"stores": ["main", "guardian"], "since_ns": tied, "until_ns": tied,
                                                 "limit": 1000})
                    assert not whole["has_more"]
                    exact += 1
                    seen.update(_key(row) for row in whole["records"])
                    seen.update(_key(row) for row in records if row["occurred_at_ns"] != tied)
                else:
                    seen.update(_key(row) for row in records)
                if not result["has_more"]:
                    break
                payload = {"stores": ["main", "guardian"], "limit": limit, "until_ns": result["next_until_ns"]}
                assert pages < 2000
            report[limit] = {"pages": pages, "exact": exact, "rows": sum(seen.values())}
            assert set(seen) == expected and max(seen.values()) == 1, (limit, report[limit])
    finally:
        if index is not None:
            index.stop()
    import warnings
    warnings.warn(f"Source347a paging main+guardian {path} seed {seed}: " + json.dumps(report))


# --- What the model is told -------------------------------------------------------------------------------------------

def test_the_contract_and_the_tool_description_name_the_guardian_store():
    from agent_rocko.api_contracts import _OPENAPI_QUERY_PARAMETER_SCHEMAS as schemas
    from agent_rocko.mediated_application_services import application_service_tool_catalog
    from agent_rocko.mediated_tool_registry import MediatedToolRegistry
    from .test_mediated_application_services import _specialist_service
    stores = schemas[("logs.read", "stores")]
    assert stores["items"]["enum"] == ["main", "reads", "guardian"] and stores["maxItems"] == 3
    assert stores["default"] == ["main"]
    registry = MediatedToolRegistry()  # Each tool is built here; a description over the tool text bound refuses.
    application_service_tool_catalog(_specialist_service("logs.read", []), principal_id="system",
                                     discovery_version=121).register_into(registry)
    registry.seal()
    told = [entry.definition.description for entry in registry._entries.values()
            if "Search AR's own logs" in entry.definition.description]
    assert told and all('"guardian" for the Windows guardian' in text and "search it by time and event type" in text
                        for text in told)


class _Unfitted(_Context):
    tool_result_bytes = None


def test_at_limit_1000_the_scan_s_own_edge_stays_unknown_with_guardian_rows_on_the_page(tmp_path):
    """A scan at limit 1000 reads 1000 rows (the query cap), so whether a main row was left out at the page's edge is
    not known; guardian rows making the page longer must not hide that (the rows at the edge's time wait whole). On a
    read with no tool fit (the page's HTTP read): the model's fit would end the page sooner."""
    main_rows = [(f"m{n}", BASE + 10**6 + 10 * (n // 3)) for n in range(1200)]  # Three to a time: 1000 cuts one.
    guardian = [_guardian(n, "guardian.runtime.ready", "passed", build_id=f"build-{n}") for n in range(1, 40)]
    # All older than main: the 1001st row of the merge is a guardian row, while the scan left out a main row at the
    # page's oldest time.
    path = _write_guardian(tmp_path / "g", guardian)
    handler = build_log_application_service_binding(_main_log(tmp_path / "logs", main_rows),
                                                    guardian_log_of=lambda: path).handler
    seen, payload = collections.Counter(), {"stores": ["main", "guardian"], "limit": 1000}
    for _ in range(5):
        result = handler(_Unfitted(), payload)
        seen.update(_key(row) for row in result["records"])
        if not result["has_more"]:
            break
        payload = {**payload, "until_ns": result["next_until_ns"]}
    assert set(seen) == {name for name, _ in main_rows} | {row["details"]["build_id"] for row in guardian}
    assert max(seen.values()) == 1
