"""Real chat mailbox delivery, artifact integrity, and durable replay coverage."""

import hashlib
import re
import time

import pytest

from agent_rocko.contract_spine.json_value import encoded_json_size
from agent_rocko.harness_artifacts import ImmutableHarnessArtifact
from agent_rocko.orchestrator_fabric import (
    MAX_CHAT_INLINE_MAILBOX_BYTES,
    MAX_CHAT_PROMPT_BYTES,
)
from .test_orchestrator_fabric import _capacity_fabric, _prepare_capacity_message


def mailbox(fabric):
    return next(item for item in fabric.agent_graph.snapshot().mailboxes
                if item.owner_agent_id == "rocko")


def release(fabric, command_id):
    snapshot = fabric.agent_graph.snapshot()
    current = next(item for item in snapshot.mailboxes if item.owner_agent_id == "rocko")
    fabric.agent_graph.release_terminal_mailbox_messages(
        expected_graph_revision=snapshot.revision,
        owner_agent_id="rocko",
        expected_mailbox_revision=current.revision,
        through_sequence=current.messages[-1].sequence,
        command_id=command_id,
    )
    assert not mailbox(fabric).messages


def files(fabric):
    return {path.relative_to(fabric.artifact_store.root).as_posix(): path.read_bytes()
            for path in fabric.artifact_store.root.rglob("*") if path.is_file()}


def assert_delivery(worker, prompt):
    assert len(worker.requests) == 1
    contents = [message.content for message in worker.requests[0].messages if message.role == "user"]
    # The prompt goes once, whole; a fresh master chat without a host-date note also carries the installation's
    # age as one host line after it (504aee6, installation_birth.age_status).
    assert contents[0] == prompt and len(contents) <= 2, contents[1:]
    assert all(re.fullmatch(r"Host status: Installation age is \d+ whole days\.", line) for line in contents[1:])


def test_maximum_prompt_delivery_and_replay_after_release(tmp_path):
    fabric, worker = _capacity_fabric(tmp_path)
    prompt = "x" * MAX_CHAT_PROMPT_BYTES
    fabric.chat(capsule_id="rocko", request_id="maximum", prompt=prompt)
    assert_delivery(worker, prompt)
    retained = mailbox(fabric).messages[0]
    assert retained.message_id == "chat-maximum"
    assert retained.state == "acknowledged"
    assert set(retained.payload) == {"request_id", "prompt_artifact"}
    artifact = ImmutableHarnessArtifact(**dict(retained.payload["prompt_artifact"]))
    assert fabric.artifact_store.read(artifact) == prompt.encode("utf-8")
    before_files = files(fabric)
    transcript = fabric.transcript(capsule_id="rocko", limit=50)
    replay = fabric.chat(capsule_id="rocko", request_id="maximum", prompt=prompt)
    assert replay["replayed"]
    assert replay["result"]["content"] == "capacity replay marker"
    release(fabric, "release-maximum")
    replay = fabric.chat(capsule_id="rocko", request_id="maximum", prompt=prompt)
    assert replay["replayed"]
    assert replay["result"]["content"] == "capacity replay marker"
    assert_delivery(worker, prompt)
    assert fabric.transcript(capsule_id="rocko", limit=50) == transcript
    assert files(fabric) == before_files
    assert not mailbox(fabric).messages


@pytest.mark.parametrize("prompt", [
    '"' * 16000,
    "\\" * 16000,
    'x' + '\n' * 16000,
    "é" * 16000,
    "é" * 14000,
], ids=["quotes", "backslashes", "newlines", "unicode-artifact", "unicode-inline"])
def test_actual_encoded_size_selects_representation(tmp_path, prompt):
    fabric, worker = _capacity_fabric(tmp_path)
    inline = {"request_id": "encoding", "prompt": prompt}
    assert len(prompt.encode("utf-8")) <= MAX_CHAT_PROMPT_BYTES
    fabric.chat(capsule_id="rocko", request_id="encoding", prompt=prompt)
    assert_delivery(worker, prompt)
    retained = mailbox(fabric).messages[0].payload
    if encoded_json_size(inline) <= MAX_CHAT_INLINE_MAILBOX_BYTES:
        assert retained == inline
    else:
        assert set(retained) == {"request_id", "prompt_artifact"}
        assert encoded_json_size(retained) < MAX_CHAT_INLINE_MAILBOX_BYTES
        artifact = ImmutableHarnessArtifact(**dict(retained["prompt_artifact"]))
        assert fabric.artifact_store.read(artifact) == prompt.encode("utf-8")


def test_short_legacy_replay_and_inline_boundary(tmp_path):
    fabric, worker = _capacity_fabric(tmp_path)
    prompt = "Short legacy chat"
    fabric.chat(capsule_id="rocko", request_id="short", prompt=prompt)
    assert mailbox(fabric).messages[0].payload == {"request_id": "short", "prompt": prompt}
    assert fabric.chat(capsule_id="rocko", request_id="short", prompt=prompt)["replayed"]
    release(fabric, "release-short")
    assert fabric.chat(capsule_id="rocko", request_id="short", prompt=prompt)["replayed"]
    assert_delivery(worker, prompt)
    overhead = encoded_json_size({"request_id": "boundary", "prompt": ""})
    boundary = "x" * (MAX_CHAT_INLINE_MAILBOX_BYTES - overhead)
    assert encoded_json_size({"request_id": "boundary", "prompt": boundary}) == MAX_CHAT_INLINE_MAILBOX_BYTES
    _prepare_capacity_message(fabric, "boundary", boundary)
    assert mailbox(fabric).messages[0].payload == {"request_id": "boundary", "prompt": boundary}


@pytest.mark.parametrize("released", [False, True])
def test_identity_conflict_never_publishes_new_blob(tmp_path, released):
    fabric, worker = _capacity_fabric(tmp_path)
    prompt = "x" * MAX_CHAT_PROMPT_BYTES
    fabric.chat(capsule_id="rocko", request_id="conflict", prompt=prompt)
    if released:
        release(fabric, "release-conflict")
    before = files(fabric)
    with pytest.raises(RuntimeError, match="conflicts with durable mailbox input"):
        fabric.chat(capsule_id="rocko", request_id="conflict", prompt="y" * MAX_CHAT_PROMPT_BYTES)
    assert files(fabric) == before
    assert_delivery(worker, prompt)
    _prepare_capacity_message(fabric, "rejected", prompt, terminal="rejected")
    if released:
        release(fabric, "release-rejected")
    before = files(fabric)
    with pytest.raises(RuntimeError, match="terminal failure"):
        fabric.chat(capsule_id="rocko", request_id="rejected", prompt=prompt)
    assert files(fabric) == before
    assert len(worker.requests) == 1


@pytest.mark.parametrize("released", [False, True])
@pytest.mark.parametrize("damage", ["missing", "tampered"])
def test_damaged_artifact_fails_without_republication(tmp_path, released, damage):
    fabric, worker = _capacity_fabric(tmp_path)
    prompt = "x" * MAX_CHAT_PROMPT_BYTES
    fabric.chat(capsule_id="rocko", request_id="damage", prompt=prompt)
    reference = mailbox(fabric).messages[0].payload["prompt_artifact"]
    target = fabric.artifact_store.root / reference["relative_path"]
    if released:
        release(fabric, "release-damage")
    if damage == "missing":
        target.unlink()
    else:
        target.write_bytes(b"y" * len(prompt))
    before = files(fabric)
    with pytest.raises(RuntimeError, match="artifact failed integrity verification"):
        fabric.chat(capsule_id="rocko", request_id="damage", prompt=prompt)
    assert files(fabric) == before
    assert_delivery(worker, prompt)


@pytest.mark.parametrize("malformation", ["extra", "request", "reference", "both", "boolean_size"])
def test_malformed_retained_payload_fails_before_provider(tmp_path, malformation):
    fabric, worker = _capacity_fabric(tmp_path)
    prompt = "x" * MAX_CHAT_PROMPT_BYTES
    reference = fabric.artifact_store.put_text(prompt).as_dict()
    payload = {"request_id": "malformed", "prompt_artifact": reference}
    if malformation == "extra":
        payload["extra"] = True
    elif malformation == "request":
        payload["request_id"] = "other"
    elif malformation == "reference":
        del reference["sha256"]
    elif malformation == "both":
        payload["prompt"] = "unsupported mixed representation"
    else:
        reference["size_bytes"] = True
    snapshot = fabric.agent_graph.snapshot()
    current = next(item for item in snapshot.mailboxes if item.owner_agent_id == "rocko")
    token = hashlib.sha256("rocko\0malformed".encode("utf-8")).hexdigest()
    fabric.agent_graph.enqueue_message(
        expected_graph_revision=snapshot.revision,
        expected_mailbox_revision=current.revision,
        message_id="chat-malformed", sender_agent_id="user", recipient_agent_id="rocko",
        message_type="assignment", visibility="private", created_at_ns=max(time.time_ns(), 1),
        deadline_at_ns=None, payload=payload, command_id=f"chat-enqueue-{token}",
    )
    before = files(fabric)
    with pytest.raises(RuntimeError, match="conflicts with durable mailbox input"):
        fabric.chat(capsule_id="rocko", request_id="malformed", prompt=prompt)
    assert worker.requests == []
    assert files(fabric) == before


def test_inline_byte_pressure_and_active_prefix_retention(tmp_path, monkeypatch):
    fabric, worker = _capacity_fabric(tmp_path)
    for index in range(8):
        _prepare_capacity_message(fabric, f"large-{index}", "x" * 30000)
    assert len(mailbox(fabric).messages) == 8
    assert all("prompt" in message.payload for message in mailbox(fabric).messages)
    _prepare_capacity_message(fabric, "large-new", "y" * 30000)
    assert [message.message_id for message in mailbox(fabric).messages] == ["chat-large-new"]
    assert mailbox(fabric).next_sequence == 10
    release(fabric, "release-pressure")
    from agent_rocko import retained_agent_authority
    monkeypatch.setattr(retained_agent_authority, "MAX_AGENT_MAILBOX_MESSAGES", 3)
    _prepare_capacity_message(fabric, "active", "Still running", terminal=None)
    _prepare_capacity_message(fabric, "finished-one", "Finished")
    _prepare_capacity_message(fabric, "finished-two", "Finished")
    before = fabric.capsule("rocko")["mailbox"]
    with pytest.raises(RuntimeError, match="no terminal mailbox prefix"):
        fabric.chat(capsule_id="rocko", request_id="new", prompt="Do not discard active work")
    assert fabric.capsule("rocko")["mailbox"] == before
    assert worker.requests == []
