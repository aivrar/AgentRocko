import pytest
import importlib.util
from pathlib import Path
import sys
import zipfile

from agent_rocko.speech_verification import (
    asr_language_for_synthesis, transcript_similarity, validate_recognizer_language,
)


@pytest.fixture(scope='module', autouse=True)
def pinned_converter_wheel(tmp_path_factory):
    # Exercise the exact image input without installing into development Python.
    if importlib.util.find_spec('opencc') is not None:
        yield
        return
    target = tmp_path_factory.mktemp('opencc-wheel')
    wheel = Path(__file__).resolve().parents[2] / 'config/product/python-wheels/opencc_python_reimplemented-0.1.7-py2.py3-none-any.whl'
    with zipfile.ZipFile(wheel) as archive:
        archive.extractall(target)
    sys.path.insert(0, str(target))
    try:
        yield
    finally:
        sys.path.remove(str(target))


@pytest.mark.parametrize(('language', 'expected', 'actual'), [
    ('zh', '今天我们一起去公园散步。', '今天我们一起去公园散步'),
    ('ja', '今日は公園で散歩しましょう。', '今日は公園で散歩しましょう'),
    ('ko', '오늘은 공원에서 산책해요.', '오늘은공원에서산책해요'),
    ('th', 'วันนี้อากาศดีมาก', 'วันนี้อากาศดีมาก'),
    ('en', 'Ｈｅｌｌｏ, there!', 'Hello there'),
])
def test_script_and_normalization_match(language, expected, actual):
    assert transcript_similarity(expected, actual, language) == 1.0


@pytest.mark.parametrize('language', ['zh', 'zh-TW', 'auto', None])
def test_one_character_error_is_not_a_whole_sentence_error(language):
    assert 0.8 < transcript_similarity('今天我们一起去公园散步', '今天我们一起去公园散走', language) < 1
    assert transcript_similarity('今天我们一起去公园散步', '完全不同的内容', language) < 0.5


def test_long_repeated_scripts_keep_reliable_character_alignment():
    phrase = '今天我们一起去公园散步'
    assert transcript_similarity(phrase * 25, '明天' + (phrase * 25)[2:], 'zh') > 0.98


def test_word_comparison_remains_word_based_for_spaced_languages():
    assert transcript_similarity('one two three four', 'one two three five', 'en') == 0.75


def test_thai_vowel_and_tone_marks_remain_significant():
    assert transcript_similarity('กิ', 'กี', 'th') == 0.5


def test_hallucinated_script_does_not_change_english_scoring():
    expected = 'Please check the timer and return the answer when ready'
    actual = 'Please cheque a time and returns an answers then reading'
    assert transcript_similarity(expected, actual + ' 嗯', 'en') < 0.4


@pytest.mark.parametrize(('model', 'value', 'expected'), [
    ('kokoro', 'en', None), ('breeze', 'en', None), ('xtts', 'zh-cn', 'zh'),
    ('qwen3tts_custom', 'auto', None), ('chatterbox_mtl', 'de-DE', 'de'),
])
def test_only_engine_language_controls_reach_asr(model, value, expected):
    assert asr_language_for_synthesis(model, value) == expected


def test_english_recognizer_mismatch_fails_during_static_preflight():
    from agent_rocko.tts_static_planning import plan_tts_synthesis, TtsStaticPlanningError

    with pytest.raises(TtsStaticPlanningError, match='choose Whisper'):
        plan_tts_synthesis('breeze', {'text': '你好，今天是个好天气',
                                     'verify_whisper': True, 'whisper_model': 'underdog'})
    with pytest.raises(ValueError, match='only'):
        validate_recognizer_language('underdog', 'zh')
    with pytest.raises(ValueError, match='cannot translate'):
        validate_recognizer_language('underdog', 'en', task='translate')
    validate_recognizer_language('underdog', 'en', 'Hello there')


def test_traditional_and_simplified_chinese_are_the_same_spoken_script():
    assert transcript_similarity('這是一個測試，我們說話。', '这是一个测试，我们说话。', 'zh-TW') == 1.0
    assert transcript_similarity('這是一個測試', '这是一个测试', None) == 1.0
    assert transcript_similarity('國', '国', 'ja') == 0  # Do not fold Japanese text.


@pytest.mark.parametrize(('model', 'voice', 'language'), [
    ('kokoro', 'ef_dora', 'es'), ('kokoro', 'ff_siwis', 'fr'),
    ('edge', 'fr-FR-DeniseNeural', 'fr'), ('edge', 'zh-TW-HsiaoChenNeural', 'zh'),
])
def test_known_voice_locales_are_used_for_asr(model, voice, language):
    from agent_rocko.tts_static_planning import plan_tts_synthesis, TtsStaticPlanningError
    assert asr_language_for_synthesis(model, None, voice=voice) == language
    with pytest.raises(TtsStaticPlanningError, match='choose Whisper'):
        plan_tts_synthesis(model, {'text': 'Un texte de test.', 'voice': voice,
                                   'verify_whisper': True, 'whisper_model': 'underdog'})


@pytest.mark.parametrize(('expected', 'actual'), [('', ''), ('...', 'hello'), ('hello', '')])
def test_empty_speech_does_not_pass(expected, actual):
    assert transcript_similarity(expected, actual, 'auto') == 0
