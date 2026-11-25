"""Keep audio finishing bounded without serializing inference or control paths."""
import ast
import logging
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
import uuid

import pytest

from agent_rocko import runtime_limits
from agent_rocko.runtime_supervisor import AgentRockoRuntimeSupervisor
from agent_rocko.speech_postprocessing import speech_postprocessing_scope, SpeechPostprocessingUnavailable
from .test_tts_application_services import _Runtime, _resource_registry, _context, tts_server  # noqa: F401


def test_gateway_pools_are_capped_without_parent_affinity_change(tmp_path, monkeypatch):
    monkeypatch.setenv('OMP_NUM_THREADS', '32')
    monkeypatch.setenv('OPENBLAS_NUM_THREADS', '64')
    supervisor = AgentRockoRuntimeSupervisor(source_root=tmp_path,
        state_root=tmp_path / 'state', cache_root=tmp_path / 'cache',
        run_root=tmp_path / 'run', log_root=tmp_path / 'log')
    env = supervisor._environment()
    assert env['OMP_NUM_THREADS'] == env['OPENBLAS_NUM_THREADS'] == env['OMP_THREAD_LIMIT'] == '1'
    assert runtime_limits.os.environ['OMP_NUM_THREADS'] == '32'


def test_thread_fence_restores_original_set_after_failure(monkeypatch):
    current = set(range(8))
    calls = []
    def set_affinity(pid, cpus):
        assert pid == 0  # Linux calling thread, not another gateway thread.
        current.clear()
        current.update(cpus)
        calls.append(set(cpus))
    monkeypatch.setattr(runtime_limits, 'sys', SimpleNamespace(platform='linux'))
    monkeypatch.setattr(runtime_limits, 'os', SimpleNamespace(
        sched_getaffinity=lambda _: set(current), sched_setaffinity=set_affinity))
    with pytest.raises(RuntimeError, match='processing failed'):
        with runtime_limits.bounded_native_cpu_thread(cpu_millicores=1000, operation_id='speech-job'):
            assert len(current) == 1
            raise RuntimeError('processing failed')
    assert current == set(range(8)) and len(calls) == 2


def test_cancelled_lane_waiter_never_processes_or_keeps_lock():
    lock = threading.Lock()
    lock.acquire()
    cancelled = threading.Event()
    started = threading.Event()
    result = []
    def wait():
        started.set()
        try:
            with speech_postprocessing_scope('cancelled-job', lock, cancelled.is_set):
                result.append('unexpected processing')
        except InterruptedError:
            result.append('cancelled')
    worker = threading.Thread(target=wait)
    worker.start()
    assert started.wait(2)
    cancelled.set()
    worker.join(2)
    assert not worker.is_alive() and result == ['cancelled']
    assert lock.locked()  # This waiter never releases somebody else's lane.
    lock.release()
    assert lock.acquire(timeout=0.1)
    lock.release()


@pytest.mark.parametrize('processing_fails', [False, True])
def test_parallel_inference_keeps_one_finishing_lane_and_drains(tmp_path, processing_fails, monkeypatch):
    tree = ast.parse(Path('engines/tts_server/server/tts_api_server.py').read_bytes())
    names = {'_process_single_chunk', '_run_chunks_parallel', 'SpeechVerificationUnavailable'}
    nodes = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name in names]
    barrier = threading.Barrier(2)
    guard = threading.Lock()
    counts = {'active': 0, 'peak': 0, 'inferences': 0, 'processed': 0}
    cancelled = threading.Event()
    failures = []
    def infer(*args, **kwargs):
        with guard:
            counts['inferences'] += 1
        barrier.wait(timeout=3)  # Would fail if synthesis itself were serialized.
        return [0.1] * 20, 20
    def process(*args):
        with guard:
            counts['active'] += 1
            counts['peak'] = max(counts['peak'], counts['active'])
        time.sleep(0.02)
        with guard:
            counts['active'] -= 1
            counts['processed'] += 1
        if processing_fails:
            raise OSError('CPU finishing probe failed')
    job_dir = tmp_path / 'job'
    job_dir.mkdir()
    monkeypatch.setitem(sys.modules, 'numpy', SimpleNamespace())
    monkeypatch.setitem(sys.modules, 'audio_processing', SimpleNamespace(post_process=process))
    monkeypatch.setitem(sys.modules, 'soundfile', SimpleNamespace(
        write=lambda name, *a, **k: Path(name).write_bytes(b'audio'), read=lambda _: ([0.1] * 20, 20)))
    namespace = dict(Path=Path, httpx=SimpleNamespace(Client=object), uuid=uuid, time=time,
        threading=threading, logger=logging.getLogger(__name__), _ts=lambda: 'test',
        OUTPUT_DIR=tmp_path, _infer_via_worker=infer,
        speech_postprocessing_scope=speech_postprocessing_scope,
        SpeechPostprocessingUnavailable=SpeechPostprocessingUnavailable,
        job_manager=SimpleNamespace(is_cancelled=lambda _: cancelled.is_set(),
            update_chunk=lambda *a, **k: None, request_cancel=lambda _: cancelled.set(),
            fail_job=lambda *a: failures.append(a)))
    exec(compile(ast.Module(nodes, []), 'actual-speech-chunks', 'exec'), namespace)
    result = namespace['_run_chunks_parallel']('kokoro', 'job', ['one', 'two'], 0,
        {}, {}, job_dir, 20, 1., 0., 0., 90, False, False, 3, object(), 2)
    if processing_fails:
        assert result['error'] == 'postprocessing_unavailable'
        assert counts['inferences'] == 2  # No three model retries for a finishing error.
        assert counts['active'] == 0 and counts['peak'] == 1
        assert failures and not list(job_dir.iterdir())
    else:
        assert result is None and not failures
        assert counts == {'active': 0, 'peak': 1, 'inferences': 2, 'processed': 2}
        assert sorted(p.name for p in job_dir.iterdir()) == ['chunk_000.wav', 'chunk_001.wav']


def test_new_job_booking_covers_finishing_lane(tmp_path, tts_server):  # noqa: F811
    registry, _, _, authority, _ = _resource_registry(tmp_path, _Runtime(tts_server.server_port))
    result = registry.invoke('tts.synthesize', _context(), dict(action='submit', model='speecht5',
        operation_id='cpu-floor-job', idempotency_key='cpu-floor-request', request={'text':'hello'}))
    assert result.ok, result
    assert authority.get('cpu-floor-job').request.requested.cpu_millicores == 1000


@pytest.mark.skipif(sys.platform != 'linux', reason='Linux per-thread affinity')
def test_real_thread_fence_does_not_constrain_gateway_or_next_worker():
    before = runtime_limits.os.sched_getaffinity(0)
    entered, release = threading.Event(), threading.Event()
    observed = []
    def work():
        original = runtime_limits.os.sched_getaffinity(0)
        with speech_postprocessing_scope('actual-thread', None, lambda: False):
            observed.append(runtime_limits.os.sched_getaffinity(0))
            entered.set()
            assert release.wait(3)
        observed.append(runtime_limits.os.sched_getaffinity(0))
        assert observed[-1] == original
    thread = threading.Thread(target=work)
    thread.start()
    try:
        assert entered.wait(3)
        assert runtime_limits.os.sched_getaffinity(0) == before
    finally:
        release.set()
        thread.join(3)
    assert not thread.is_alive() and len(observed[0]) == 1 and observed[-1] == before
