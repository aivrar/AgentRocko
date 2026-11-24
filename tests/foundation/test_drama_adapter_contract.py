"""Native speech ownership, CPU accounting, chunking and managed code boundaries."""
import json
from pathlib import Path
import os
import subprocess
import sys

import pytest

from agent_rocko.tts_placement import worker_cpu_millicores
from agent_rocko.tts_static_planning import chunk_text_for_model
from agent_rocko.qualified_native_component import load_qualified_native_component_lock


@pytest.mark.parametrize('text', ['A clear voice. ', '<|speaker:0|>[whispering] ' + 'a' * 175,
                               '<|speaker:0|>' + '\U0001f600' * 70])
def test_drama_chunk_budget_reserves_prompt_and_disables_internal_rechunking(text):
    import importlib.util
    spec = importlib.util.spec_from_file_location('drama_budget_test',
        Path('engines/tts_server/server/speech_adapters/drama.py'))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        limits = module.request_limits(text)
        assert limits['max_tokens'] + len(text.encode('utf-8')) + 128 <= module.CONTEXT_LENGTH
        assert limits['text_chunk_size'] > len(text)
        with pytest.raises(ValueError):
            module.request_limits('x' * 1200)
        module.check_generated_take(json.dumps({'vq_codes': [[1] * 3] * 10}), 4)
        with pytest.raises(RuntimeError, match='generation limit'):
            module.check_generated_take(json.dumps({'vq_codes': [[1] * 4] * 10}), 4)
        with pytest.raises(RuntimeError, match='invalid acoustic'):
            module.check_generated_take(json.dumps({'vq_codes': [[1], []]}), 4)
    finally:
        sys.modules.pop(spec.name, None)


def test_cpu_experts_receive_the_same_adaptive_budget_as_cpu_parts():
    assert worker_cpu_millicores({'model': 'cuda:0'}, cpu_count=12, model='drama3') == 3000
    assert worker_cpu_millicores({'model': 'cuda:0'}, cpu_count=64, model='drama3') == 8000
    assert worker_cpu_millicores({'model': 'cuda:0'}, cpu_count=2, model='drama3') == 1000
    assert worker_cpu_millicores({'model': 'cuda:0'}, cpu_count=12, model='audex') == 1000


def test_drama_chunks_keep_speaker_turns():
    text = '<|speaker:2|> ' + 'The lantern glows. ' * 25
    chunks = chunk_text_for_model(text, 'drama3')
    assert len(chunks) > 1
    assert all(chunk.startswith('<|speaker:2|>') and len(chunk) <= 200 for chunk in chunks)
    assert '<|speaker:0|>' in chunk_text_for_model('Hello there.', 'drama3')[0]


def test_drama_models_and_native_runtime_have_distinct_managed_owners():
    catalog = json.loads(Path('config/product/optional-components.json').read_bytes())
    entries = {row['id']: row for row in catalog['components']}
    assert entries['tts.audiocpp']['install_method'] == 'native_archive'
    assert entries['tts.drama3']['depends_on'] == ['tts.core', 'tts.audiocpp']
    lock = load_qualified_native_component_lock('config/product/component-locks/tts.audiocpp-linux-x86_64.json')
    paths = {row.install_path for row in lock.payloads}
    assert 'lib/libaudiocpp.so.0' in paths
    assert not any('cudart' in path or path.endswith('.gguf') for path in paths)


@pytest.mark.skipif(os.name != 'posix', reason='Linux native code uses process-scoped flock')
def test_native_process_read_lease_blocks_updates_even_after_model_teardown(tmp_path):
    from agent_rocko.speech_native_runtime import _retain_process_read_lease, _process_leases
    from agent_rocko.native_component_usage import native_component_mutation_guard, NativeComponentInUse
    _retain_process_read_lease(tmp_path)
    # A second native worker may read the same immutable library concurrently.
    code = ('from pathlib import Path; from agent_rocko.speech_native_runtime import _retain_process_read_lease; '
            '_retain_process_read_lease(Path(__import__("sys").argv[1]))')
    subprocess.run([sys.executable, '-c', code, str(tmp_path)], check=True, timeout=15)
    with pytest.raises(NativeComponentInUse, match='Stop any Drama workers'):
        with native_component_mutation_guard(tmp_path, 'tts.audiocpp'):
            pytest.fail('a loaded library must fence mutation until process exit')
    # Test-only simulated process exit; production retains it for OS cleanup.
    _process_leases.pop(str(tmp_path.absolute())).__exit__(None, None, None)
    with native_component_mutation_guard(tmp_path, 'tts.audiocpp'):
        pass
