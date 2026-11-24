"""Legacy MiniCPM gets current metadata before weights, without repeated init."""
import ast
from contextlib import contextmanager
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest


def _compat(monkeypatch, *, trusted=True, modern=True, broken=False):
    events = []

    class Base:
        def post_init(self):
            events.append(self.name)
            for child in getattr(self, 'children', []):
                assert hasattr(child, 'all_tied_weights_keys')
            self.all_tied_weights_keys = {'head': 'embedding'}

    if modern:
        Base.get_expanded_tied_weights_keys = lambda self: {}

    class Model(Base):
        def __init__(self):
            self.name = 'root'
            self.ready = Base()
            self.ready.name = 'ready'
            self.ready.all_tied_weights_keys = {'already': 'initialized'}
            self.legacy = Base()
            self.legacy.name = 'legacy'
            self.children = [self.ready, self.legacy]
            if broken:
                raise RuntimeError('constructor failed')

        def modules(self):
            return iter([self, self.ready, self.legacy])

    def resolve(*args, **kwargs):
        assert trusted and modern
        assert kwargs == {'local_files_only': True}
        return Model

    def config(*args, **kwargs):
        assert trusted and modern
        assert kwargs == {'trust_remote_code': True, 'local_files_only': True}
        return SimpleNamespace(auto_map={'AutoModel': 'local.Model'})

    monkeypatch.setitem(sys.modules, 'transformers', SimpleNamespace(
        AutoConfig=SimpleNamespace(from_pretrained=config), PreTrainedModel=Base))
    monkeypatch.setitem(sys.modules, 'transformers.dynamic_module_utils', SimpleNamespace(
        get_class_from_dynamic_module=resolve))
    path = Path(__file__).resolve().parents[2] / 'engines/omni/server/omni_worker.py'
    tree = ast.parse(path.read_text(encoding='utf-8'))
    ns = {'contextmanager': contextmanager, 'Path': Path, '_TRUST_REMOTE_CODE': trusted}
    exec(compile(ast.Module(body=[n for n in tree.body if isinstance(n, ast.FunctionDef)
                                 and n.name == '_minicpm_post_init_compat'], type_ignores=[]), str(path), 'exec'), ns)
    return ns['_minicpm_post_init_compat'], Model, events


@pytest.mark.parametrize('failure', [None, 'constructor', 'load'])
def test_missing_hooks_run_child_first_before_checkpoint_and_restore(monkeypatch, failure):
    compat, model, events = _compat(monkeypatch, broken=failure == 'constructor')
    original = model.__init__
    try:
        with compat(Path('local-model')):
            loaded = model()
            assert events == ['legacy', 'root']
            assert loaded.ready.all_tied_weights_keys == {'already': 'initialized'}
            if failure == 'load':
                raise RuntimeError('load failed')
    except RuntimeError as exc:
        assert failure and str(exc) == failure + ' failed'
    assert model.__init__ is original
    if failure == 'constructor':
        assert events == []


@pytest.mark.parametrize('trusted,modern', [(False, True), (True, False)])
def test_no_extra_code_resolution_without_trust_or_on_legacy_transformers(monkeypatch, trusted, modern):
    compat, model, events = _compat(monkeypatch, trusted=trusted, modern=modern)
    original = model.__init__
    with compat(Path('local-model')):
        model()
        assert model.__init__ is original
    assert events == []
