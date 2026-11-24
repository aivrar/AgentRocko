import importlib.util
from pathlib import Path

from agent_rocko.asr_choices import (
    ASR_CHOICES, SELECTABLE_ASR_SIZES, RECEIPT_ASR_SIZES, recognizer_component_model,
)
from agent_rocko.speech_verification import validate_recognizer_language
import pytest


def test_browser_choices_are_generated_from_runtime_authority():
    path=Path('packaging/linux/generate_asr_ui_choices.py')
    spec=importlib.util.spec_from_file_location('generate_asr_ui_choices',path)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert Path('src/agent_rocko/ui/asr-choices.js').read_text(encoding='utf8') == module.rendered()


def test_old_receipt_sizes_remain_replayable_without_becoming_new_choices():
    assert {'large-v2','large-v3'} <= RECEIPT_ASR_SIZES
    assert not {'large-v2','large-v3'} & set(SELECTABLE_ASR_SIZES)
    assert {'underdog','turbo'} <= set(SELECTABLE_ASR_SIZES)
    assert recognizer_component_model('base') == 'whisper'
    assert recognizer_component_model('turbo') == 'whisper_turbo'
    assert len({row['component_id'] for row in ASR_CHOICES.values()}) == len(ASR_CHOICES)


def test_translation_refused_before_turbo_or_english_only_backend_loads():
    for size in ('turbo','underdog'):
        with pytest.raises(ValueError,match='cannot translate'):
            validate_recognizer_language(size,'en',task='translate')
    validate_recognizer_language('base','zh',task='translate')
