"""Use the native decode contract only where the legacy argument disappeared."""
import ast
from pathlib import Path
from types import MethodType, SimpleNamespace

import pytest


@pytest.mark.parametrize('modern,overridden', [(True, True), (False, True), (True, False)])
def test_native_generation_contract_preserves_inputs_and_legacy_versions(modern, overridden):
    class Native:
        def prepare_inputs_for_generation(self, inputs, **kwargs):
            return {'inputs': inputs, **kwargs}

    if not modern:
        def old_native(self, inputs, cache_position=None, **kwargs):
            return {'inputs': inputs, 'cache_position': cache_position, **kwargs}
        Native.prepare_inputs_for_generation = old_native

    model = SimpleNamespace(llm=Native())
    def legacy(self, inputs, cache_position=None, **kwargs):
        return cache_position[0]
    if overridden:
        model.llm.prepare_inputs_for_generation = MethodType(legacy, model.llm)
    original = model.llm.prepare_inputs_for_generation
    path = Path(__file__).resolve().parents[2] / 'engines/omni/server/omni_worker.py'
    tree = ast.parse(path.read_text(encoding='utf-8'))
    ns = {}
    exec(compile(ast.Module(body=[n for n in tree.body if isinstance(n, ast.FunctionDef)
                                 and n.name == '_ensure_minicpm_generation_inputs_compat'], type_ignores=[]), str(path), 'exec'), ns)
    changed = ns['_ensure_minicpm_generation_inputs_compat'](model)
    assert changed is (modern and overridden)
    if changed:
        embeds, cache, mask = object(), object(), object()
        assert model.llm.prepare_inputs_for_generation(embeds, past_key_values=cache, attention_mask=mask) == {
            'inputs': embeds, 'past_key_values': cache, 'attention_mask': mask}
        assert not ns['_ensure_minicpm_generation_inputs_compat'](model)
    else:
        assert model.llm.prepare_inputs_for_generation == original
