"""TADA's actual language assets and qualified precision must match public choices."""
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agent_rocko.speech_verification import asr_language_for_synthesis
from agent_rocko.tts_engine_registry import TTS_ENGINES


@pytest.mark.parametrize('engine',['tada','tada3b'])
def test_every_advertised_language_requires_its_managed_aligner(engine):
    entry=TTS_ENGINES[engine]
    languages=entry['catalog_field_overrides']['language']['values']
    assert languages==[code for code,_label in entry['ui_fields']['language']['options']]
    pack=json.loads(Path(f'config/product/component-packs/tts.{engine}.json').read_bytes())
    files={row['relative_path'] for row in pack['files']}
    for language in languages:
        assert asr_language_for_synthesis(engine,language)==language
        folder='aligner' if language=='en' else 'aligner-'+('ch' if language=='zh' else language)
        for name in ['config.json','model.safetensors']:
            path=f'tada-codec/{folder}/{name}'
            assert path in files and path in entry['additional_files']


def test_tada_auto_uses_qualified_bf16_and_keeps_codec_fp32(monkeypatch,tmp_path):
    spec=importlib.util.spec_from_file_location('test_tada_adapter','engines/tts_server/server/speech_adapters/tada.py')
    module=importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules,spec.name,module)
    spec.loader.exec_module(module)
    torch=SimpleNamespace(bfloat16=object(),float32=object())
    monkeypatch.setitem(sys.modules,'torch',torch)
    model,encoder=Mock(),Mock()
    load_model,load_encoder=Mock(return_value=model),Mock(return_value=encoder)
    monkeypatch.setitem(sys.modules,'tada.modules.tada',SimpleNamespace(
        TadaForCausalLM=SimpleNamespace(from_pretrained=load_model)))
    monkeypatch.setitem(sys.modules,'tada.modules.encoder',SimpleNamespace(
        Encoder=SimpleNamespace(from_pretrained=load_encoder)))
    placement={'model':'cuda:1','encoder':'cuda:0','decoder':'cuda:0'}
    ctx=SimpleNamespace(models_dir=tmp_path,device_for=placement.__getitem__)
    module.ADAPTER.load(ctx)
    assert load_model.call_args.kwargs['dtype'] is torch.bfloat16
    assert load_model.call_args.kwargs['decoder_device']=='cuda:0'
    assert load_encoder.call_args.kwargs['dtype'] is torch.float32
    assert load_encoder.call_args.kwargs['local_files_only'] is True
