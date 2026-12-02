"""CLI2: after a turn changes Rocko's own chat model, the Chat header and next provisional line follow it.

The Chat header model pill and the fallback model shown on a live turn's provisional metadata line both come from
``loadedChat``, which ``readChatSelection`` fills from ``/orchestrators?action=model_selection``. Before this fix the
selection was read only on open, Refresh, resume, tab focus and the user's own model dialog, so a model Rocko chose
with ``orchestrators.select_model`` during a turn stayed hidden until a reload. These checks pin the contract in
``ui/app.js`` without needing node (the qualification sandbox may not have it).
"""

import re
import unittest
from pathlib import Path

APP_JS = Path(__file__).resolve().parent.parent / "ui" / "app.js"


def _source():
    return APP_JS.read_text(encoding="utf-8").replace("\r\n", "\n")


def _slice(source, start_marker, end_marker):
    start = source.find(start_marker)
    assert start >= 0, f"marker not found: {start_marker!r}"
    end = source.find(end_marker, start + len(start_marker))
    assert end > start, f"end marker not found after {start_marker!r}: {end_marker!r}"
    return source[start:end]


def _update_transcript():
    return _slice(_source(), "const updateTranscript = (snapshot) => {", "const updateConnectionControls = () => {")


def _read_chat_selection():
    return _slice(_source(), "const readChatSelection = async () => {", 'refresh.addEventListener("click"')


def test_turn_end_rereads_chat_model_selection():
    body = _update_transcript()
    guard = re.search(r"const (\w+) = activeChanged && activeId === null && renderedActiveRequestId !== null;", body)
    assert guard, "updateTranscript does not detect the end of the active turn"
    name = guard.group(1)
    call = re.search(rf"if \({name}\) readChatSelection\(\);", body)
    assert call, "a turn that ends does not read the chat model selection again"
    # The end is detected before this render records the new (idle) active id, and the read starts after it.
    recorded = body.find("renderedActiveRequestId = activeId;")
    assert recorded > 0, "updateTranscript no longer records the rendered active request"
    assert guard.start() < recorded < call.start(), "turn end must be detected before, and read after, recording"


def test_selection_read_updates_header_pill_from_new_selection():
    body = _read_chat_selection()
    assigned = body.find("loadedChat = conversationSelectedModel(result);")
    pill = body.find("loadedModel.textContent =")
    assert assigned >= 0 and pill > assigned, "the header pill is not rendered from the newly read selection"


def test_turn_sent_during_selection_read_uses_new_selection():
    body = _read_chat_selection()
    idle = re.search(r"const (\w+) = renderedActiveRequestId === null;", body)
    assert idle, "the selection read does not note whether a turn was active when it started"
    assigned = body.find("loadedChat = conversationSelectedModel(result);")
    update = re.search(rf"if \({idle.group(1)} && renderedActiveRequestId !== null\) activeStartModel = loadedChat;", body)
    assert update, "a turn sent while the selection read was in flight keeps the previous model on its provisional line"
    assert idle.start() < body.find("await applicationClient.invoke") < assigned < update.start()


def test_provisional_line_falls_back_to_turn_start_model():
    body = _update_transcript()
    assert "if (activeChanged) activeStartModel = activeId === null ? null : loadedChat;" in body
    assert "conversationModelMetadata(snapshot, activeStartModel)" in body


class TestCli2ChatModelPillRefresh(unittest.TestCase):
    def test_turn_end_rereads_chat_model_selection(self):
        test_turn_end_rereads_chat_model_selection()

    def test_selection_read_updates_header_pill_from_new_selection(self):
        test_selection_read_updates_header_pill_from_new_selection()

    def test_turn_sent_during_selection_read_uses_new_selection(self):
        test_turn_sent_during_selection_read_uses_new_selection()

    def test_provisional_line_falls_back_to_turn_start_model(self):
        test_provisional_line_falls_back_to_turn_start_model()


if __name__ == "__main__":
    unittest.main()
