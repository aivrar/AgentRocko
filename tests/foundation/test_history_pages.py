"""Conversation history through the registered model tools and their real result guard."""
import hashlib
import json
import sqlite3
import time

import pytest

from agent_rocko.application_services import ApplicationServiceError, ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.historical_archive import default_chat_history_binding
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import tool_discovery_version_for_binding
from agent_rocko.mediated_tool_contracts import MediatedToolContext, MAX_MEDIATED_TOOL_RESULT_BYTES
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from .test_historical_archive import _append
from .test_orchestrator_fabric import _capacity_fabric


@pytest.fixture
def history(tmp_path):
    fabric, provider = _capacity_fabric(tmp_path)
    services = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    binding = fabric.harness.runtime.routing_policy.bind("chat", provider.route, core_system_prompt="Core")
    catalog = application_service_tool_catalog(services, principal_id="capsule/rocko",
        allowed_capability_ids=("history.read", "orchestrators.read"),
        discovery_version=tool_discovery_version_for_binding(binding))
    tools = MediatedToolRegistry()
    catalog.register_into(tools)
    tools.seal()
    context = MediatedToolContext(workspace_root=tmp_path, operation_id="read-history", workload_id="turn",
        invocation_id="read", lease_id="lease", fencing_token=1, started_at_ns=time.time_ns(), routing_binding=binding)

    def read(action, **kwargs):
        tool = "application.orchestrators.read" if action == "transcript" else "application.history.read"
        entry = tools.resolve(tool, tools.schema(tool, binding)["version"])
        args = entry.definition.validate_arguments({"payload": {"action": action, **kwargs}})
        result = entry.handler(context, args)
        assert result["ok"], result
        assert len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()) <= MAX_MEDIATED_TOOL_RESULT_BYTES
        return result["result"]

    return fabric, provider, read, fabric._chat_capsule("rocko").session


def read_all(read, stream_id, sequence, expected, source, **args):
    result = bytearray()
    digest = hashlib.sha256(expected).hexdigest()
    while True:
        page = read("recall", stream_id=stream_id, sequence=sequence, **args)
        assert page["source"] == source and page["total_bytes"] == len(expected)
        assert page["source_sha256"] == digest
        assert page["offset"] == len(result)
        result.extend(page["content"].encode())
        if page["complete"]:
            assert page["next_offset"] is None
            break
        assert page["next_offset"] == len(result) > page["offset"]
        args["offset"] = page["next_offset"]
        if "next_read" in page:
            args["source"] = page["next_read"]["source"]
    assert result == expected


def test_kept_reply_reads_provider_bytes_and_falls_back_on_damage(history):
    fabric, provider, read, session = history
    provider.output = "orchid " + "\U0001f331\u00e9\n" * 18000
    fitted = fabric.chat(capsule_id="rocko", request_id="large", prompt="Answer.")["result"]["content"]
    hit, = read("search", query="orchid")["hits"]
    denied = build_application_service_registry(build_orchestrator_application_service_bindings(fabric)).invoke(
        "history.read", ApplicationServiceContext("unrelated", ApplicationPrincipal.internal("capsule/other", ("history:read",))),
        {"action": "recall", "stream_id": hit["stream_id"], "sequence": hit["sequence"]})
    assert denied.status == 403
    read_all(read, hit["stream_id"], hit["sequence"], provider.output.encode(), "full_reply_artifact")
    assert "application_history_read" in fitted and "sequence" in fitted
    transcript = read("transcript", capsule_id="rocko")
    assert transcript["stream_id"] == hit["stream_id"]
    assistant = transcript["turns"][0]["assistant"]
    assert assistant["sequence"] == hit["sequence"]
    assert read(**assistant["recall"])["source"] == "full_reply_artifact"
    assert "recall" not in fabric.transcript(capsule_id="rocko")["turns"][0]["assistant"]
    event = fabric.event_store.read_stream_page(hit["stream_id"], after_sequence=hit["sequence"] - 1, limit=1).events[0]
    blob = fabric.artifact_store.root / event.payload["full_reply_artifact"]["relative_path"]
    blob.write_bytes(b"x" * len(provider.output.encode()))
    for reason in ("verification", "missing"):
        with pytest.raises(ApplicationServiceError, match="full copy is no longer available.*offset 0"):
            read("recall", stream_id=hit["stream_id"], sequence=hit["sequence"], offset=4096)
        page = read("recall", stream_id=hit["stream_id"], sequence=hit["sequence"])
        assert reason in page["artifact_error"]
        read_all(read, hit["stream_id"], hit["sequence"], fitted.encode(), "event")
        if blob.exists():
            blob.unlink()


def test_200kb_user_event(history, monkeypatch):
    fabric, _, read, session = history
    # Current ingestion caps an event at 64 KiB. Exercise a larger retained event
    # with the same canonical append, hashing, read, index and model service.
    monkeypatch.setattr("agent_rocko.harness_event_store.MAX_HARNESS_EVENT_PAYLOAD_BYTES", 2_000_000)
    original = ("\x01" * 15 + "\U0001f331" + "z") * 10000
    event = _append(fabric.event_store, session, 1, original)
    read("refresh", capsule_id="rocko")
    read_all(read, event.stream_id, event.sequence, original.encode(), "event", limit=16000)
    end = read("recall", stream_id=event.stream_id, sequence=event.sequence, offset=200000)
    assert end["content"] == "" and end["next_offset"] is None and end["complete"]


def test_default_search_pages_long_excerpts(history):
    fabric, _, read, session = history
    expected = [_append(fabric.event_store, session, i, "orchid " + "\n" * 3000).sequence for i in range(55)]
    read("refresh", capsule_id="rocko")
    found = []
    args = {}
    while True:
        page = read("search", query="orchid", **args)
        assert page["hits"]
        found.extend(hit["sequence"] for hit in page["hits"])
        if not page["next_cursor"]:
            break
        args["cursor"] = page["next_cursor"]
    assert found == expected


def test_full_transcript_pages_in_both_directions_with_working_recall(history):
    fabric, _, read, session = history
    for i in range(3):
        user = ("u\U0001f331" * 7800) + str(i)
        assistant = ("a\u00e9" * 13000) + str(i)
        fabric.event_store.append_command(command_id=f"turn-{i}", command={"i": i}, stream_id=session_stream_id(session),
            stream_kind="session", session=session, operation_id=None, correlation_id=f"turn-{i}",
            events=(HarnessEventSpec("chat.user.message", {"content": user}),
                    HarnessEventSpec("chat.assistant.message", {"content": assistant})))
    notice = {"schema_version": 1, "kind": "vme.render", "operation_id": "render", "state": "failed",
              "project_revision": 1, "output_artifact_id": None, "receipt_artifact_id": None,
              "failure_code": "cancelled", "instruction_authority": False, "review_status": "not_verified_by_this_notice"}
    fabric.event_store.append_command(command_id="late-media", command={}, stream_id=session_stream_id(session),
        stream_kind="session", session=session, operation_id=None, correlation_id="turn-0",
        events=(HarnessEventSpec("chat.media.result", {"content": json.dumps(notice)}),))
    for direction in ("older", "newer"):
        found = []
        args = {} if direction == "older" else {"after_sequence": 0}
        while True:
            page = read("transcript", capsule_id="rocko", view="full", **args)
            turn, = page["turns"]
            assert turn["request_id"] not in found
            found.append(turn["request_id"])
            if turn["request_id"] == "turn-0":
                assert json.loads(turn["media_results"][0]["content"]) == notice
            for role in ("user", "assistant"):
                msg = turn[role]
                if "recall" in msg:
                    call = msg["recall"]
                    tail = read(**call)["content"]
                    original = fabric.event_store.read_stream_page(page["stream_id"],
                        after_sequence=msg["sequence"] - 1, limit=1).events[0].payload["content"]
                    assert original.startswith(msg["content"] + tail) and tail
            assert any("recall" in turn[role] for role in ("user", "assistant"))
            if not page["has_" + direction]:
                break
            key = "before_sequence" if direction == "older" else "after_sequence"
            args[key] = page[direction + "_" + key]
        assert found == (["turn-2", "turn-1", "turn-0"] if direction == "older" else ["turn-0", "turn-1", "turn-2"])


@pytest.mark.parametrize("broken", [False, True])
def test_index_loss_during_chat_keeps_reply_and_search_recovers(history, monkeypatch, broken):
    fabric, provider, read, _ = history
    index = fabric.historical_archive.database_path
    execute = provider.execute

    def lose_index(*args, **kwargs):
        if broken:
            index.write_bytes(b"damaged index")
        else:
            index.unlink()
        return execute(*args, **kwargs)

    monkeypatch.setattr(provider, "execute", lose_index)
    outcome = fabric.chat(capsule_id="rocko", request_id="loss", prompt="Remember amethyst.")
    assert outcome["status"] == "completed"
    errors = [json.loads(line) for line in fabric.operation_log.path.read_text(encoding="utf-8").splitlines()]
    failures = [row for row in errors if row["event_type"] == "awareness.history.index_recovered"]
    assert len(failures) == int(broken)
    if broken:
        saved, = index.parent.glob("history.sqlite3.corrupt-*")
        assert saved.read_bytes() == b"damaged index"
    assert len(read("search", query="amethyst")["hits"]) == 1
    assert read("refresh_execution")["schema_version"]


def test_lagging_index_search_reports_remaining_work(history, monkeypatch):
    fabric, _, read, session = history
    index = fabric.historical_archive
    _append(fabric.event_store, session, 1, "old")
    index.refresh(default_chat_history_binding(session_stream_id(session), "rocko"))
    _append(fabric.event_store, session, 2, "another")
    _append(fabric.event_store, session, 3, "amethyst")
    refresh = index.refresh
    monkeypatch.setattr(index, "refresh", lambda binding, **kw: refresh(binding, max_events=1))
    page = read("search", query="amethyst", capsule_id="rocko")
    assert page["hits"] == [] and page["index_behind"] and page["next_read"]["action"] == "refresh"
    read(**page["next_read"])
    assert len(read("search", query="amethyst", capsule_id="rocko")["hits"]) == 1


def test_partial_schema_loss_rebuilds_search_from_canonical_events(history):
    fabric, _, read, session = history
    event = _append(fabric.event_store, session, 1, "amethyst")
    read("refresh", capsule_id="rocko")
    with sqlite3.connect(fabric.historical_archive.database_path) as db:
        db.execute("DROP TABLE historical_fts")
        db.execute("DROP TABLE execution_archive_records")
    assert [hit["sequence"] for hit in read("search", query="amethyst")["hits"]] == [event.sequence]
    assert read("search_execution")["hits"] == []


def test_current_history_recipe_and_exact_previous_definition():
    from .test_mediated_discovery_versions import _registry
    previous = _registry(132).resolve("application.history.read", "1.1.0").definition
    assert previous.definition_sha256 == "e949f6575af1750ac6db7aca3bc94eec784eb3d9de3c72f925846d3b1b97fedf"
    current = _registry(133).resolve("application.history.read", "1.2.0").definition
    for term in ('"action":"recall"', "next_offset", "literally", "beginning", "empty", "next_cursor"):
        assert term in current.description


@pytest.mark.parametrize("first_reader", ["restart", "recall", "execution"])
def test_garbage_index_preserved_once_and_readers_recover(history, tmp_path, first_reader):
    fabric, _, read, session = history
    event = _append(fabric.event_store, session, 1, "amethyst")
    index = fabric.historical_archive.database_path
    index.write_bytes(b"damaged at rest")
    if first_reader == "restart":
        fabric, _ = _capacity_fabric(tmp_path)
        services = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
        ctx = ApplicationServiceContext("restart", ApplicationPrincipal.internal("capsule/rocko", ("history:read",)))
        found = services.invoke("history.read", ctx, {"action": "search", "query": "amethyst"})
        assert found.ok and found.result["hits"][0]["sequence"] == event.sequence
    elif first_reader == "execution":
        assert read("refresh_execution")["schema_version"]
    else:
        assert read("recall", stream_id=event.stream_id, sequence=event.sequence)["content"] == "amethyst"
    assert len(read("search", query="amethyst")["hits"]) == 1
    assert read("search_execution")["hits"] == []
    saved, = index.parent.glob("history.sqlite3.corrupt-*")
    assert saved.read_bytes() == b"damaged at rest"


def test_continuation_keeps_generation(history, monkeypatch):
    fabric, _, read, session = history
    index = fabric.historical_archive
    for i in range(3):
        _append(fabric.event_store, session, i, f"orchid {i}")
    first = read("search", query="orchid", limit=1)
    _append(fabric.event_store, session, 3, "orchid new")
    with monkeypatch.context() as m:
        m.setattr(index, "refresh", lambda *a, **k: pytest.fail("cursor attempted refresh"))
        second = read("search", query="orchid", limit=1, cursor=first["next_cursor"])
        assert second["generation"] == first["generation"] and second["hits"][0]["sequence"] == 2


def test_invalid_search_never_opens_index(history, monkeypatch):
    fabric, _, read, session = history
    _append(fabric.event_store, session, 1, "pending")
    index = fabric.historical_archive
    with monkeypatch.context() as m:
        m.setattr(index, "_connect", lambda: pytest.fail("invalid arguments opened the index"))
        for args in ({"query": "..."}, {"query": "x", "event_types": ["bad type"]},
                     {"query": "x", "limit": 0}, {"query": "x", "cursor": "not-a-cursor"}):
            with pytest.raises(ApplicationServiceError) as refused:
                read("search", **args)
            assert refused.value.status == 400


def test_current_first_page_search_needs_no_write_lock(history):
    fabric, _, read, session = history
    _append(fabric.event_store, session, 1, "orchid")
    read("refresh", capsule_id="rocko")
    with sqlite3.connect(fabric.historical_archive.database_path) as holder:
        holder.execute("BEGIN IMMEDIATE")
        fabric.historical_archive.busy_timeout_ms = 50
        assert len(read("search", query="orchid")["hits"]) == 1


def test_first_page_shares_one_catchup_budget_between_streams(tmp_path, monkeypatch):
    from .test_conversation_branches import setup, request, invoke
    fabric, _, registry, creator = setup(tmp_path)
    invoke(registry, creator, request("fresh"))
    fabric.refresh_history()
    for owner in ("rocko", "branch"):
        for i in range(2):
            _append(fabric.event_store, fabric._capsule_session(owner), i, "orchid")
    index = fabric.historical_archive
    refresh = index.refresh
    monkeypatch.setattr("agent_rocko.historical_archive.MAX_HISTORICAL_REFRESH_EVENTS", 3)
    monkeypatch.setattr(index, "refresh", lambda binding, max_events=3: refresh(binding, max_events=max_events))
    context = ApplicationServiceContext("budget", ApplicationPrincipal.internal("system", ("history:read",)))
    query = {"action": "search", "query": "orchid"}
    first = registry.invoke("history.read", context, query)
    assert first.ok and len(first.result["hits"]) == 3
    assert first.result["next_cursor"] is None and first.result["index_behind"]
    assert first.result["next_read"]["action"] == "refresh"
    second = registry.invoke("history.read", context, query)
    assert second.ok and len(second.result["hits"]) == 4 and "index_behind" not in second.result


@pytest.mark.parametrize("action", ["recall", "unavailable_copy", "search", "behind"])
def test_revocation_while_reading_blocks_final_disclosure(history, monkeypatch, action):
    fabric, provider, read, session = history
    archive = fabric.historical_archive
    granted = fabric.history_authority("capsule/rocko")
    revoked = type(granted)(granted.caller_id, (), ())
    if action in {"recall", "unavailable_copy"}:
        provider.output = "orchid " * 10000
        fabric.chat(capsule_id="rocko", request_id="long", prompt="answer")
        hit, = read("search", query="orchid")["hits"]
        original = archive._read_full_reply
        def revoke_after_verify(event):
            data = original(event)
            monkeypatch.setattr(fabric, "history_authority", lambda _: revoked)
            if action == "unavailable_copy":
                raise FileNotFoundError
            return data
        monkeypatch.setattr(archive, "_read_full_reply", revoke_after_verify)
        args = {"action": "recall", "stream_id": hit["stream_id"], "sequence": hit["sequence"], "offset": 4}
    else:
        _append(fabric.event_store, session, 1, "orchid")
        _append(fabric.event_store, session, 2, "another")
        original = archive.refresh
        def revoke_after_refresh(binding, **kwargs):
            result = original(binding, max_events=1 if action == "behind" else 10)
            monkeypatch.setattr(fabric, "history_authority", lambda _: revoked)
            return result
        monkeypatch.setattr(archive, "refresh", revoke_after_refresh)
        args = {"action": "search", "query": "absent" if action == "behind" else "orchid"}
    with pytest.raises(ApplicationServiceError) as denied:
        read(**args)
    assert denied.value.status == 403


def test_cursor_rejected_after_rebuild_even_at_same_generation(history):
    fabric, _, read, session = history
    for i in range(2):
        _append(fabric.event_store, session, i, f"orchid {i}")
    first = read("search", query="orchid", limit=1)
    fabric.historical_archive.database_path.unlink()
    _append(fabric.event_store, session, 2, "orchid")
    replacement = read("search", query="orchid", limit=1)
    assert replacement["generation"] == first["generation"]
    with pytest.raises(ApplicationServiceError, match="generation"):
        read("search", query="orchid", limit=1, cursor=first["next_cursor"])


def test_two_archives_preserve_one_malformed_database(history):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    fabric, _, read, session = history
    event = _append(fabric.event_store, session, 1, "orchid")
    index = fabric.historical_archive.database_path
    damaged = bytearray(index.read_bytes())
    damaged[100] = 0  # Invalid SQLite schema B-tree page type, with the database header still intact.
    index.write_bytes(damaged)
    ready = Barrier(2)

    def open_archive(action, **args):
        ready.wait(timeout=10)
        return read(action, **args)

    with ThreadPoolExecutor(max_workers=2) as pool:
        chat = pool.submit(open_archive, "recall", stream_id=event.stream_id, sequence=event.sequence)
        execution = pool.submit(open_archive, "search_execution")
        assert chat.result()["content"] == "orchid"
        assert execution.result()["hits"] == []
    saved, = index.parent.glob("history.sqlite3.corrupt-*")
    assert saved.read_bytes() == damaged
    entries = [json.loads(line) for line in fabric.operation_log.path.read_text(encoding="utf-8").splitlines()]
    assert sum(entry["event_type"] == "awareness.history.index_recovered" for entry in entries) == 1
