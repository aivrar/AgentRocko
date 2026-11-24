"""tool1 (Step 1, Records): the logs.read hint keeps its word. From discovery 72 the tool takes {"payload": {...}}: every
{...} in that hint is a whole tool call, parsed as JSON, passed through the tool's real argument check (the one the
executor runs before any card) with a budget, and run by the real tool on a small real log, by scan and by index:
none is refused. Below 72 (payload_json) the old hint stays byte for byte. The service's refusal of fields it does not
take lists the fields it takes, naming none of the caller's (the message reaches a log row as it is). A store whose read
the request's deadline ended mid-way is cut by time, never an error; the stores after it not reached."""
from __future__ import annotations

import hashlib
import json
import time

import pytest

import agent_rocko.log_application_services as las
from agent_rocko import mediated_application_services as mas
from agent_rocko.application_services import ApplicationServiceError, build_application_service_registry
from agent_rocko.log_application_services import build_log_application_service_binding
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_cut1_scan_cut_counts_and_read_row import _reads, _rotated, _rows
from .test_log_failures_lf1 import _Context, _emit, made  # noqa: F401 (made: the fixture)

TOOL = "application.logs.read"
OLD_SHA256 = "7096f15a2f4b440fb24625dadf37ed2ad4d209519fe719cdc0b5df7a97fb62d6"  # The hint as it was before tool1.


def _examples(text: str) -> list[str]:
    """Every outermost {...} in the text, in order."""
    found, depth, start = [], 0, 0
    for at, char in enumerate(text):
        if char == "{":
            start = at if depth == 0 else start
            depth += 1
        elif char == "}":
            depth -= 1
            assert depth >= 0, "a } with no {"
            if depth == 0:
                found.append(text[start:at + 1])
    assert depth == 0, "a { with no }"
    return found


def _tool(binding, tmp_path, version=121):
    mediated = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        build_application_service_registry((binding,)), principal_id="operator-one", discovery_version=version))
    definition = mediated._entries[TOOL].definition
    context = MediatedToolContext(workspace_root=tmp_path, operation_id="op-tool", workload_id="work",
                                  invocation_id="call-1", lease_id="lease", fencing_token=1,
                                  started_at_ns=time.time_ns())
    return definition, mediated.resolve(definition.tool_id, definition.version), context


def test_below_72_the_old_hint_byte_for_byte_and_from_72_the_new(tmp_path):
    binding = build_log_application_service_binding(OperationDebugLog(tmp_path / "logs"))
    assert hashlib.sha256(mas._LOGS_HINT_BEFORE_72.encode("utf-8")).hexdigest() == OLD_SHA256
    old, _, _ = _tool(binding, tmp_path, 71)
    new, _, _ = _tool(binding, tmp_path, 72)
    assert mas._LOGS_HINT_BEFORE_72 in old.description and mas._LOGS_HINT_FROM_72 not in old.description
    assert mas._LOGS_HINT_FROM_72 in new.description and mas._LOGS_HINT_BEFORE_72 not in new.description


def test_every_example_in_the_logs_hint_is_a_whole_call_the_tool_takes_and_runs_with_a_budget(made, tmp_path):
    hint = mas._LOGS_HINT_FROM_72
    examples = _examples(hint)
    assert len(examples) == 3 and '"last_minutes":1440,"allow_partial":true' in hint, "the 24-hour example"
    world = made("hint", lambda log: [_emit(log, "job.failed", "failed", level="ERROR"),
                                      _emit(log, "cli_job.started", "started"), _emit(log, "job.done", "completed")],
                 [{"observed_at_ns": time.time_ns(), "event_type": "guardian.runtime.exited", "outcome": "failed"}])
    for source, index in (("scan", None), ("index", world.index)):
        binding = build_log_application_service_binding(world.main, index=index, guardian_log_of=lambda: world.guardian)
        definition, tool, context = _tool(binding, tmp_path)
        assert hint in definition.description, "the hint the model is given"
        for text in examples:
            arguments = json.loads(text)  # Each is JSON as written: no placeholder outside a string.
            assert list(arguments) == ["payload"] and isinstance(arguments["payload"], dict), text
            checked = tool.validate_arguments({**arguments, "deadline_seconds": 30})  # A budget, as a run has one.
            shown = tool.handler(context, checked)
            assert shown["ok"] is True, (source, text, shown)
            result = shown["result"]
            assert result["schema_version"] == 1 and result["searched"]["source"] == source, (source, text)


def test_a_query_with_fields_it_does_not_take_is_told_the_fields_it_takes_and_none_of_its_own(tmp_path):
    handler = build_log_application_service_binding(OperationDebugLog(tmp_path / "logs")).handler
    stray = ["span", "hours", "window", "search_text", "from_time", "to_time", "range"]
    said = []
    for fields in (stray[:1], stray):
        with pytest.raises(ApplicationServiceError) as refused:
            handler(_Context(), {"action": "failures", **{name: 1 for name in fields}})
        assert refused.value.code == "logs.invalid_request"
        said.append(refused.value.message)
    assert said[0] == said[1], "one stray field or seven: the same words"
    assert said[0] == ("Log query contains unsupported fields. It takes only: action, allow_partial, component, "
                       "contains, correlation, event_type, event_type_prefix, failed, failure_code, failure_kind, "
                       "include, include_archives, last_minutes, level, limit, maximum_bytes, outcome, since_ns, "
                       "stores, task_id, until_ns")
    taken = said[0].split(": ", 1)[1].split(", ")
    assert not set(stray) & set(taken) and all(name not in said[0] for name in stray)
    for name in taken:  # Every field it lists, it takes (a value it may still refuse, never the field).
        try:
            handler(_Context(), {name: None})
        except ApplicationServiceError as error:
            assert not error.message.startswith("Log query contains unsupported fields"), name


class _Late(_Context):
    """The request's deadline passes when `late` is set (no deadline number: no stop point, so tail()'s cancel check
    raises the 408 at its next look)."""
    late = False

    def deadline_expired(self):
        return self.late


def test_a_store_under_way_when_the_deadline_passed_is_cut_by_time_and_the_rest_not_reached(made, monkeypatch):
    world, active = _rotated(made)
    reads = _reads(world)
    late = _Late()
    added, real_add = [0], las._FailureTally.add

    def add(self, record):  # Inside the main log's second file: its live file was read whole.
        added[0] += 1
        if added[0] == active + 5:
            late.late = True
        real_add(self, record)
    monkeypatch.setattr(las._FailureTally, "add", add)
    handler = build_log_application_service_binding(world.main, read_log=reads,
                                                    guardian_log_of=lambda: world.guardian).handler
    with pytest.raises(ApplicationServiceError) as ended:
        handler(late, {"action": "failures", "stores": ["main", "reads", "guardian"], "allow_partial": True})
    assert ended.value.status == 408
    files = _rows(reads)[-1]["details"]["files"]
    assert {store: (entry["state"], entry.get("why"), entry.get("read_whole")) for store, entry in files.items()} == {
        "main": ("older_not_read", "time", 1), "reads": ("not_reached", "time", None),
        "guardian": ("not_reached", "time", None)}
    before, real_tail = len(_rows(reads)), world.main.tail
    late.late = False

    def tail(*args, **kwargs):  # Records: the time is gone as the main log's read begins: no file read whole.
        late.late = True
        return real_tail(*args, **kwargs)
    monkeypatch.setattr(world.main, "tail", tail)
    with pytest.raises(ApplicationServiceError):
        handler(late, {"stores": ["main", "guardian"], "allow_partial": True})
    assert len(_rows(reads)) == before + 1, "the cut read leaves its own row"
    files = _rows(reads)[-1]["details"]["files"]
    assert {store: (entry["state"], entry.get("why")) for store, entry in files.items()} == {
        "main": ("none_whole", "time"), "guardian": ("not_reached", "time")}
