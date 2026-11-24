from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.runtime_limits import source_library_path_for_engine
from agent_rocko.runtime_supervisor import AgentRockoRuntimeSupervisor
from agent_rocko.omni_runtime_supervisor import MiniMaxMusic3Supervisor


def test_only_same_checkout_engine_gets_source_library(tmp_path):
    library = tmp_path / 'checkout/src/agent_rocko/runtime_limits.py'
    library.parent.mkdir(parents=True)
    library.write_text('# library')
    engine = tmp_path / 'checkout/engines/tts/server.py'
    engine.parent.mkdir(parents=True)
    engine.write_text('# engine')
    assert source_library_path_for_engine(engine, library_file=library) == str(library.parent.parent)
    assert source_library_path_for_engine(tmp_path / 'other/engine.py', library_file=library) is None
    assert source_library_path_for_engine(engine, library_file=tmp_path / 'site-packages/agent_rocko/runtime_limits.py') is None


@pytest.mark.parametrize('kind', ['tts', 'minimax'])
def test_real_source_supervisors_forward_only_their_own_library(monkeypatch, tmp_path, kind):
    root = Path(__file__).resolve().parents[2]
    monkeypatch.setenv('PYTHONPATH', str(tmp_path / 'untrusted'))
    supervisor = SimpleNamespace(
        engine_script=root / 'engines/tts_server/server/tts_api_server.py',
        worker_script=root / 'engines/omni/server/minimax_music3_worker.py',
        source_root=root, state_root=tmp_path, cache_root=tmp_path, run_root=tmp_path,
        log_root=tmp_path, public_port=10218, tts_port=10228, minimax_port=10229, _token='fixture',
    )
    if kind == 'tts':
        environment = AgentRockoRuntimeSupervisor._environment(supervisor)
    else:
        environment = MiniMaxMusic3Supervisor._environment(supervisor, 'GPU-fixture')
    assert environment['PYTHONPATH'] == str(root / 'src')
    assert environment['PYTHONNOUSERSITE'] == '1'
    supervisor.engine_script = supervisor.worker_script = tmp_path / 'external.py'
    supervisor.engine_script.write_text('# external')
    if kind == 'tts':
        environment = AgentRockoRuntimeSupervisor._environment(supervisor)
    else:
        environment = MiniMaxMusic3Supervisor._environment(supervisor, 'GPU-fixture')
    assert 'PYTHONPATH' not in environment
