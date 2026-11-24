"""Source252: a tool proposal closed before the terminal result keeps its own response's usage and cache counts."""
import json
import sys

import pytest

from .test_claude_host_proposal import event, rows, schema
from .test_claude_sdk_provider import worker

START = {'input_tokens': 12, 'cache_read_input_tokens': 70000, 'cache_creation_input_tokens': 500, 'output_tokens': 1}


def _with_usage(start=START, delta=None):
    result = rows()
    result[1].event['message']['usage'] = dict(start)
    result[-1].event['usage'] = {'output_tokens': 42} if delta is None else delta
    return result


def test_the_proposal_carries_its_stream_usage_and_cache_counts():
    value, _ = worker(_with_usage(), response_schema=schema())
    assert value['sdk_terminal_received'] is False and value['usage_basis'] == 'stream_message'
    assert value['usage'] == {'prompt_tokens': 70512, 'completion_tokens': 42, 'total_tokens': 70554}
    assert value['cached_prompt_tokens'] == 70000 and value['cache_written_prompt_tokens'] == 500


def test_an_earlier_response_usage_is_not_carried_into_the_proposal():
    own = {key: count for key, count in START.items() if key != 'cache_creation_input_tokens'}
    result = _with_usage(start=own)
    result.insert(1, event({'type': 'message_start', 'message': {'id': 'msg_earlier', 'usage': dict(START, cache_creation_input_tokens=999)}}))
    value, _ = worker(result, response_schema=schema())
    assert value['usage']['prompt_tokens'] == 70012 and value['cache_written_prompt_tokens'] == 0


def test_no_stream_usage_leaves_usage_unknown():
    value, _ = worker(rows(), response_schema=schema())
    assert value['usage'] is None and 'usage_basis' not in value


def test_bad_stream_counts_are_refused():
    with pytest.raises(ValueError):
        worker(_with_usage(delta={'output_tokens': -1}), response_schema=schema())


def test_the_provider_records_it_and_refuses_untagged_no_terminal_usage(tmp_path):
    from agent_rocko.claude_sdk_provider import ClaudeSdkModelAdapter
    from agent_rocko.operation_debug_log import OperationDebugLog
    from .test_native_cli_provider import _captured
    adapter = ClaudeSdkModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path,
                                    operation_log=OperationDebugLog(tmp_path / 'logs'))
    value, _ = worker(_with_usage(), response_schema=schema())
    parsed = adapter._parse(_captured(json.dumps(value).encode()))
    assert parsed.usage.prompt_tokens == 70512 and parsed.cache_usage == {'input_tokens': 70512, 'cached_input_tokens': 70000}
    assert parsed.provider_observation['usage_basis'] == 'stream_message'
    del value['usage_basis']
    with pytest.raises(Exception, match='invalid'):
        adapter._parse(_captured(json.dumps(value).encode()))
