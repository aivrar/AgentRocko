import pytest

from agent_rocko.tqllm_tool_ids import PATCH_SHA256, apply_tool_id_patch


def source(tmp_path):
    serve=tmp_path/'tools/serve';serve.mkdir(parents=True)
    header=serve/'session.hpp'
    header.write_text('#include <vector>\n// JSON response\njstr(out, "call_" + std::to_string(i));\n'
                      '// Streaming response\njstr(out, "call_" + std::to_string(i));\n')
    (serve/'api_adapters.hpp').write_text('std::string unique_call(std::string value);\n')
    return header


def test_both_chat_paths_use_the_existing_unique_id_helper_and_already_fixed_source_is_unchanged(tmp_path):
    header=source(tmp_path)
    first=apply_tool_id_patch(tmp_path)
    fixed=header.read_bytes()
    assert first['changed'] and first['sha256']==PATCH_SHA256
    assert b'"call_"'not in fixed
    assert fixed.count(b'adapt::unique_call(std::to_string(i))')==2
    assert b'#include "api_adapters.hpp"'in fixed
    second=apply_tool_id_patch(tmp_path)
    assert not second['changed'] and second['source_sha256']==first['source_sha256']
    assert header.read_bytes()==fixed


@pytest.mark.parametrize('case',['missing-helper','changed-serializer','changed-includes'])
def test_unknown_upstream_layout_fails_before_mutating_source(tmp_path,case):
    header=source(tmp_path)
    if case=='missing-helper':(header.parent/'api_adapters.hpp').write_text('new upstream adapter\n')
    elif case=='changed-serializer':header.write_text(header.read_text().replace('std::to_string(i)','other_identifier'))
    else:header.write_text(header.read_text().replace('#include <vector>','#include <map>'))
    before=header.read_bytes()
    with pytest.raises(ValueError):apply_tool_id_patch(tmp_path)
    assert header.read_bytes()==before
