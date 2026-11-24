"""A refused load releases traceback-held candidates before cache cleanup."""
import ast
import gc
import logging
import os
import re
import shutil
import sys
import threading
import traceback
import weakref
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize('phase', ['validation', 'loader', 'wrapped', 'group'])
def test_failed_load_collects_candidate_before_emptying_cache(tmp_path, monkeypatch, phase):
    path = Path('engines/omni/server/omni_worker.py')
    names = {'_worker_offload_dir', '_release_loaded_model_state', '_load_model',
             '_clear_failed_load_frames'}
    nodes = [n for n in ast.parse(path.read_text(encoding='utf-8')).body
             if isinstance(n, ast.FunctionDef) and n.name in names]
    references = []
    observed = []
    lock = threading.Lock()

    class Candidate:
        def __init__(self):
            self.cycle = self
            references.append(weakref.ref(self))

    def native_load(device):
        candidate = Candidate()
        if phase != 'validation':
            raise ValueError('native load failed')
        return candidate

    def load(device):
        try:
            return native_load(device)
        except ValueError as error:
            if phase == 'wrapped':
                raise RuntimeError('wrapped native failure') from error
            if phase == 'group':
                group = ExceptionGroup('load failures', [error])
                # Traversal must tolerate a cyclic exception graph.
                error.__context__ = group
                raise group from None
            raise

    def validate(candidate):
        raise ValueError('placement refused')

    def collect():
        assert lock.locked()
        gc.collect()
        observed.append([reference() is None for reference in references])

    monkeypatch.setitem(sys.modules, 'torch', SimpleNamespace(
        cuda=SimpleNamespace(is_available=lambda: False)))
    monkeypatch.setitem(sys.modules, 'ctypes', SimpleNamespace(CDLL=lambda _: object()))
    monkeypatch.delenv('AR_OMNI_OFFLOAD_DIR', raising=False)
    ns = dict(os=os, re=re, Path=Path, gc=SimpleNamespace(collect=collect),
              traceback=traceback, shutil=shutil, logger=logging.getLogger(__name__),
              CACHE_DIR=tmp_path, _model_name='test', _device='cpu', _loaded=False,
              _model_obj=None, _loaded_placement=None, _load_lock=lock,
              _LOADERS={'test': load}, _validate_loaded_placement=validate)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), 'exec'), ns)
    expected = {'validation': (ValueError, 'placement refused'),
                'loader': (ValueError, 'native load failed'),
                'wrapped': (RuntimeError, 'wrapped native failure'),
                'group': (ExceptionGroup, 'load failures')}[phase]
    with pytest.raises(expected[0], match=expected[1]):
        ns['_load_model']()
    assert observed == [[True]], 'Candidate must be unreachable during the cleanup collection'
    assert not lock.locked()
    assert ns['_model_obj'] is None and ns['_loaded_placement'] is None
    assert ns['_loaded'] is False
