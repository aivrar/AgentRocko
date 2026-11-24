"""Failed native loads and exact stopped workers relinquish owned staging."""
import ast
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import traceback
from pathlib import Path
from types import SimpleNamespace

import pytest

from .test_omni_private_worker import _ace_configuration, _manager


@pytest.mark.parametrize('phase', ['loader', 'validation', 'unload'])
def test_cleanup_does_not_reenter_load_lock_or_delete_neighbor(tmp_path, monkeypatch, phase):
    path = Path('engines/omni/server/omni_worker.py')
    names = {'_worker_offload_dir', '_release_loaded_model_state', '_load_model', '_unload_model',
             '_clear_failed_load_frames'}
    nodes = [n for n in ast.parse(path.read_text(encoding='utf-8')).body
             if isinstance(n, ast.FunctionDef) and n.name in names]
    folder = tmp_path / 'run/engines/omni/generic/test-worker/offload'
    folder.mkdir(parents=True)
    (folder / 'staged.dat').write_bytes(b'owned')
    neighbor = folder.parent / 'keep.dat'
    neighbor.write_bytes(b'not staging')
    monkeypatch.setenv('AR_RUN_ROOT', str(tmp_path / 'run'))
    monkeypatch.setenv('AR_OMNI_OFFLOAD_DIR', str(folder))
    monkeypatch.setitem(sys.modules, 'torch', SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: False)))
    lock = threading.Lock()
    calls = []

    def fail():
        assert lock.locked()
        raise RuntimeError('simulated model failure')

    ns = dict(os=os, re=re, Path=Path, traceback=traceback, gc=SimpleNamespace(collect=lambda: calls.append('gc')),
              shutil=shutil, logger=logging.getLogger(__name__), CACHE_DIR=tmp_path / 'cache',
              _model_name='test', _device='cpu', _loaded=False, _model_obj=None,
              _loaded_placement=None, _load_lock=lock,
              _LOADERS={'test': lambda device: fail() if phase == 'loader' else {'model': object()}},
              _validate_loaded_placement=lambda model: fail() if phase == 'validation' else None)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), 'exec'), ns)
    if phase == 'unload':
        ns['_load_model']()
        ns['_unload_model']()
    else:
        with pytest.raises(RuntimeError, match='simulated'):
            ns['_load_model']()
    assert not folder.exists()
    assert neighbor.read_bytes() == b'not staging'
    assert calls == ['gc']
    assert ns['_loaded'] is False and ns['_model_obj'] is None
    assert not lock.locked()


def test_process_stop_cleans_only_its_private_staging(tmp_path):
    manager, _, _, broker = _manager(tmp_path)
    configuration = _ace_configuration()
    manager.start(configuration)
    worker = manager._require_worker(configuration.worker_id)
    folder = worker.worker_run_root / 'offload'
    try:
        assert worker._environment()['AR_OMNI_OFFLOAD_DIR'] == str(folder)
        folder.mkdir()
        (folder / 'partial.dat').write_bytes(b'failed loader scratch')
        neighbor = folder.parent / 'keep.dat'
        neighbor.write_bytes(b'keep')
        receipt = manager.stop(configuration.worker_id)
        assert receipt['clean']
        # Exercise the actual browser client's strict DTO validator using the
        # supervisor receipt, rather than another handwritten JSON fixture.
        client = (Path(__file__).resolve().parents[2] / 'src/agent_rocko/ui/omni-client.js').as_uri()
        script = '''
import fs from 'node:fs';
const {OmniClient} = await import(process.argv[1]);
const receipt = JSON.parse(fs.readFileSync(0, 'utf8'));
const client = new OmniClient({async invoke() { return receipt; }});
await client.stopWorker(receipt.worker_id, {confirmation:`stop:${receipt.worker_id}`});
'''
        checked = subprocess.run(['node', '--input-type=module', '-e', script, client],
                                 input=json.dumps(receipt), text=True, capture_output=True, timeout=10)
        assert checked.returncode == 0, checked.stderr
        assert not folder.exists() and neighbor.read_bytes() == b'keep'
        assert broker.snapshot()['active_count'] == 0
    finally:
        manager.stop_all()


def test_redirected_staging_is_refused_before_deletion(tmp_path, monkeypatch):
    from agent_rocko.omni_private_worker import OmniPrivateWorkerConflict, OmniPrivateWorkerSupervisor
    root = tmp_path / 'run'
    folder = root / 'engines/omni/generic/test/offload'
    elsewhere = tmp_path / 'elsewhere'
    elsewhere.mkdir()
    keep = elsewhere / 'keep'
    keep.write_bytes(b'keep')
    actual_resolve = Path.resolve
    monkeypatch.setattr(Path, 'resolve', lambda p, *a, **kw:
                        elsewhere if p == folder else actual_resolve(p, *a, **kw))
    worker = SimpleNamespace(worker_run_root=folder.parent, run_root=root, worker_id='test')
    with pytest.raises(OmniPrivateWorkerConflict, match='redirected'):
        OmniPrivateWorkerSupervisor._cleanup_stopped_offload(worker)
    assert keep.read_bytes() == b'keep'
