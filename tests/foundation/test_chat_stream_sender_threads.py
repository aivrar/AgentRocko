"""Small fixes: the chat's page stream is sent to from two threads in an own-tools turn (the tool server's row sender
and the turn's own thread). Numbering and delivery are one step, so the stream never sees an event out of order."""
from __future__ import annotations

import threading
import time

from agent_rocko.chat_activity import activity_event
from agent_rocko.model_provider import ModelStreamEvent
from agent_rocko.orchestrator_application_services import _chat_stream_sender


class _Receiver:
    """The registry's rule for a stream (application_services bounded_emit): each event's sequence follows the last."""

    def __init__(self):
        self.last, self.seen, self.faults, self.events = 0, [], [], []

    def __call__(self, event):
        if event.sequence != self.last + 1:
            self.faults.append(event.sequence)
            raise ValueError("stream event sequence is not contiguous")
        time.sleep(0.0005)  # A socket write takes time: another thread may number its event meanwhile.
        self.seen.append(event.sequence)
        self.events.append(event)
        self.last = event.sequence
        return True


def test_two_threads_sending_through_the_chat_stream_never_break_its_order():
    receiver = _Receiver()
    send = _chat_stream_sender(receiver)
    errors = []

    def rows():
        for index in range(200):
            try:
                send(activity_event(f"call-{index}", "tool", "running", "models.fleet"))
            except ValueError as error:
                errors.append(error)

    def text():
        for index in range(200):
            try:
                send(ModelStreamEvent(index + 1, "content.delta", delta="x"))
            except ValueError as error:
                errors.append(error)
    threads = [threading.Thread(target=rows), threading.Thread(target=text)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    send(ModelStreamEvent(201, "content.delta", delta="", finish_reason="stop"))
    assert errors == [] and receiver.faults == []
    assert receiver.seen == list(range(1, len(receiver.seen) + 1))
    activity_ids = [e.data["activity"]["activity_id"] for e in receiver.events if e.event_type == "activity.progress"]
    assert activity_ids == [f"call-{index}" for index in range(200)]
    reconstructed = "".join(e.data.get("delta", "") for e in receiver.events if e.event_type == "content.delta")
    assert reconstructed == "x" * 200


def test_after_the_page_went_away_nothing_more_is_sent():
    sent = []
    send = _chat_stream_sender(lambda event: sent.append(event.sequence) or False)
    send(ModelStreamEvent(1, "content.delta", delta="x"))
    send(ModelStreamEvent(2, "content.delta", delta="y"))
    assert sent == [1]


def test_single_buffered_cli_answer_is_sent_in_bounded_ordered_chunks():
    chunks = []
    send = _chat_stream_sender(lambda event: chunks.append(event) or True)
    text = chr(0x1f680) * 600000
    send(ModelStreamEvent(1, "content.delta", delta=text, finish_reason="stop"))
    assert "".join(event.data["delta"] for event in chunks) == text
    assert len(chunks) > 1 and [e.sequence for e in chunks] == list(range(1, len(chunks) + 1))
