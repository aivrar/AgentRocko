"""Source269 (step 0): a successful Claude SDK result reports its field names and, per model, its usage keys and any
window, context or token integers; bounded; recorded in the provider observation; a malformed one never fails the
call."""
import json
import sys

from .test_claude_sdk_provider import messages, worker
from .test_native_cli_provider import _captured

USAGE = {"claude-sonnet-5-5": {"inputTokens": 12, "outputTokens": 6, "contextWindow": 200000, "costUSD": 0.01,
                               "webSearchRequests": 0}}


def _rows(model_usage=None):
    rows = messages()
    if model_usage is not None:
        rows[-1].model_usage = model_usage
    return rows


def test_the_result_reports_its_fields_and_each_models_window():
    value, _ = worker(_rows(USAGE))
    shape = value["result_shape"]
    assert {"model_usage", "usage", "result", "stop_reason"} <= set(shape["fields"])
    assert shape["model_usage"] == [{"model": "claude-sonnet-5-5", "keys": sorted(USAGE["claude-sonnet-5-5"]),
                                     "numbers": {"inputTokens": 12, "outputTokens": 6, "contextWindow": 200000}}]


def test_a_result_without_model_usage_still_names_its_fields():
    value, _ = worker(_rows())
    assert value["result_shape"]["model_usage"] == [] and "usage" in value["result_shape"]["fields"]


def test_the_shape_is_bounded():
    many = {("m" * 100) + str(index): {("k" * 80) + str(key): key for key in range(50)} for index in range(9)}
    shape = worker(_rows(many))[0]["result_shape"]
    assert len(shape["model_usage"]) == 4
    assert all(len(row["model"]) <= 80 and len(row["keys"]) <= 32 and all(len(k) <= 64 for k in row["keys"])
               for row in shape["model_usage"])


def test_a_result_whose_usage_raises_still_answers_with_an_invalid_shape(tmp_path):
    class Raising(type(messages()[-1])):
        @property
        def model_usage(self):
            raise RuntimeError("SDK property failed")
    rows = messages()
    rows[-1] = Raising(**vars(rows[-1]))
    value, _ = worker(rows)
    assert value["content"] == "Exact answer" and value["result_shape"] == "invalid"
    parsed = _adapter(tmp_path)._parse(_captured(json.dumps(value).encode()))
    assert parsed.provider_observation["result_shape"] == "invalid" and parsed.content == "Exact answer"


def test_a_slots_dataclass_result_still_names_its_fields():
    from dataclasses import dataclass
    from agent_rocko.claude_sdk_worker import _result_shape

    @dataclass(slots=True)
    class Slotted:
        result: str
        usage: dict
        model_usage: dict
    shape = _result_shape(Slotted("x", {}, {"m": {"contextWindow": 5}}))
    assert shape == {"fields": ["model_usage", "result", "usage"],
                     "model_usage": [{"model": "m", "keys": ["contextWindow"], "numbers": {"contextWindow": 5}}]}


def _adapter(tmp_path):
    from agent_rocko.claude_sdk_provider import ClaudeSdkModelAdapter
    from agent_rocko.operation_debug_log import OperationDebugLog
    return ClaudeSdkModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path,
                                 operation_log=OperationDebugLog(tmp_path / "logs"))


def test_the_provider_records_the_shape(tmp_path):
    value, _ = worker(_rows(USAGE))
    parsed = _adapter(tmp_path)._parse(_captured(json.dumps(value).encode()))
    assert parsed.provider_observation["result_shape"] == value["result_shape"]
    assert parsed.content == "Exact answer"


def test_a_malformed_shape_is_recorded_as_invalid_and_the_call_still_succeeds(tmp_path):
    value, _ = worker(_rows(USAGE))
    value["result_shape"]["model_usage"][0]["numbers"]["contextWindow"] = "200k"
    parsed = _adapter(tmp_path)._parse(_captured(json.dumps(value).encode()))
    assert parsed.provider_observation["result_shape"] == "invalid" and parsed.content == "Exact answer"
