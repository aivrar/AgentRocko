"""Cycle 4b SA1: tool-call-only replies must not be recorded as inference failures."""
import unittest

from agent_rocko.model_harness_runtime import (
    MAX_HARNESS_MODEL_OUTPUT_CHARS,
    ModelHarnessRuntimeError,
    _bounded_inference_output,
)


class _Result:
    def __init__(self, content, tool_calls=()):
        self.content = content
        self.tool_calls = tool_calls


class _Request:
    def __init__(self, tools=()):
        self.tools = tools


class ToolCallOnlyInferenceOutput(unittest.TestCase):
    def test_empty_content_with_tool_calls_and_request_tools_is_accepted(self):
        result = _Result("", tool_calls=("call",))
        request = _Request(tools=("tool",))
        self.assertEqual(_bounded_inference_output(result, request), "")

    def test_empty_content_without_tool_calls_raises(self):
        result = _Result("", tool_calls=())
        request = _Request(tools=("tool",))
        with self.assertRaises(ModelHarnessRuntimeError):
            _bounded_inference_output(result, request)

    def test_empty_content_with_tool_calls_but_no_request_tools_raises(self):
        result = _Result("", tool_calls=("call",))
        request = _Request(tools=())
        with self.assertRaises(ModelHarnessRuntimeError):
            _bounded_inference_output(result, request)

    def test_oversized_content_raises(self):
        result = _Result("x" * (MAX_HARNESS_MODEL_OUTPUT_CHARS + 1))
        request = _Request(tools=("tool",))
        with self.assertRaises(ModelHarnessRuntimeError):
            _bounded_inference_output(result, request)


if __name__ == "__main__":
    unittest.main()
