"""Verify the final chunks delivered by a streaming ACP prompt."""

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from agent_rocko.acp_server import AgentRockoAcpServer
from agent_rocko.chat_reply import HOST_RECORD_PREFIX, fit_message


class StreamedHostLineTests(unittest.TestCase):
    def check_chunks(self, chunks, final, expected):
        server = Mock()
        server.connection_id = "test"
        server._resolve.return_value = SimpleNamespace(session_id="session", session=None)
        server._prompt_text.return_value = "hello"
        server._request_material.return_value = b"request"
        server._closed = False
        server._active = {}
        server._active_lock = threading.Lock()
        server.runtime.worker = None

        def chat(session, *, on_stream_event, **kwargs):
            for chunk in chunks:
                on_stream_event(SimpleNamespace(delta=chunk))
            result = SimpleNamespace(content=final, response_sha256="digest")
            return SimpleNamespace(result=result, replayed=False)

        server.runtime.chat = chat
        AgentRockoAcpServer._prompt(server, {"prompt": "hello"}, 1)
        updates = server._message_update.call_args_list
        self.assertEqual([update.kwargs["text"] for update in updates], expected)
        self.assertTrue(all(update.kwargs["role"] == "agent" for update in updates))
        self.assertEqual(len({update.kwargs["message_id"] for update in updates}), 1)

    def test_streamed(self):
        self.check_chunks(["one", " two"], "one two", ["one", " two"])

    def test_cut(self):
        line = '\n\nHost record for this turn: The model stopped at its output limit of 512 tokens. You can say "continue".'
        self.check_chunks(["one", " two"], "one two" + line, ["one", " two", line])

    def check_long(self, archive, **kwargs):
        chunks = ["x" * 32768, "y" * 32768]
        final, omitted = fit_message("".join(chunks), archive_note=archive, **kwargs)
        self.assertTrue(omitted)
        marker = "\n\n" + HOST_RECORD_PREFIX
        line = final[final.index(marker):]
        self.check_chunks(chunks, final, [*chunks, line])

    def test_overlong(self):
        self.check_long("Full text: art-1.")

    def test_cut_and_overlong(self):
        self.check_long("Full text: art-2.", limit_tokens=512)

    def test_nonstreamed(self):
        self.check_chunks([], "complete", ["complete"])

    def test_existing_line(self):
        line = "\n\n" + HOST_RECORD_PREFIX + "already present"
        self.check_chunks(["one", line], "one" + line, ["one", line])


def test_acp_streamed_host_line():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(StreamedHostLineTests)
    result = suite.run(unittest.TestResult())
    if not result.wasSuccessful():
        raise AssertionError(result.failures + result.errors)
