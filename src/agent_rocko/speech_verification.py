"""Language-aware transcript comparison without loading an ASR engine."""
from __future__ import annotations

from difflib import SequenceMatcher
from functools import lru_cache
import re
import unicodedata

_CHARACTER_LANGUAGES = frozenset({'zh', 'ja', 'ko', 'th', 'cmn', 'yue'})
_UNSPACED_SCRIPT = re.compile('[\u0e00-\u0e7f\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\U00020000-\U0002fa1f]')
_HAN = re.compile('[\u3400-\u9fff\U00020000-\U0002fa1f]')
_KANA_HANGUL = re.compile('[\u3040-\u30ff\uac00-\ud7af]')


class RecognizerChoiceError(ValueError):
    """A supported recognizer cannot perform this user-requested operation."""


def asr_language_for_synthesis(model: str, language: str | None, *, voice: str | None = None) -> str | None:
    """Forward only language choices the synthesis engine actually consumes."""
    from .tts_engine_registry import TTS_ENGINES

    entry = TTS_ENGINES.get(model, {})
    if model == 'kokoro' and voice:
        return {'a': 'en', 'b': 'en', 'e': 'es', 'f': 'fr', 'h': 'hi',
                'i': 'it', 'j': 'ja', 'p': 'pt', 'z': 'zh'}.get(voice[0].casefold())
    if model == 'edge' and voice and re.match(r'^[a-zA-Z]{2,3}-[a-zA-Z]{2,4}-', voice):
        return voice.split('-')[0].casefold()
    if 'language' not in entry.get('ui_fields', {}) and 'language' not in entry.get('params', ()):
        return None
    if not language or language.casefold() == 'auto':
        return None
    return language.casefold().replace('_', '-').split('-')[0]


@lru_cache(maxsize=1)
def _chinese_converter():
    # Small, pinned community pure-Python OpenCC port; no network or model.
    from opencc import OpenCC
    converter = OpenCC('t2s')
    converter.convert('')  # Finish lazy dictionary initialization before sharing.
    return converter


def validate_recognizer_language(recognizer: str, language: str | None, text: str = '',
                                *, task: str = 'transcribe') -> None:
    """Reject known ASR mismatches before generation or transcription starts."""
    from .asr_choices import ASR_CHOICES
    if recognizer not in ASR_CHOICES:
        raise RecognizerChoiceError('Choose a supported speech recognizer')
    if task not in {'transcribe', 'translate'}:
        raise RecognizerChoiceError('Task must be transcribe or translate')
    profile = ASR_CHOICES[recognizer]
    if task == 'translate' and profile.get('translate') is False:
        raise RecognizerChoiceError(f'{recognizer} cannot translate; choose Whisper')
    supported = profile.get('languages')
    if not supported:
        return
    code = (language or '').casefold().replace('_', '-').split('-')[0]
    if code and code != 'auto' and code not in supported:
        raise RecognizerChoiceError(f'{recognizer} supports {", ".join(supported)} only; choose Whisper for this language')
    if supported == ['en'] and _UNSPACED_SCRIPT.search(text):
        raise RecognizerChoiceError(f'{recognizer} recognizes English only; choose Whisper for this script')


def transcript_similarity(expected: str, actual: str, language: str | None = None) -> float:
    """Use characters for unspaced scripts and words for other transcripts.

    This is a verification heuristic, not an assertion of perceptual quality.
    Punctuation and compatibility forms are normalized equally on both sides.
    Empty spoken text never qualifies as a successful synthesis.
    """
    def normalized(text: str) -> str:
        # Combining marks carry vowels/tones in Thai and other writing systems.
        # Python's \w excludes them, so the old Whisper sanitizer loses speech.
        text = unicodedata.normalize('NFKC', text).casefold()
        text = ''.join(c if c.isspace() or c == "'" or unicodedata.category(c)[0] in 'LNM'
                       else ' ' for c in text)
        text = re.sub(r"(?<!\w)'|'(?!\w)", ' ', text)
        return ' '.join(text.split())

    expected = normalized(expected)
    actual = normalized(actual)
    code = (language or '').casefold().replace('_', '-').split('-')[0]
    if code in {'zh', 'cmn', 'yue'} or (code in {'', 'auto'} and _HAN.search(expected)
                                      and not _KANA_HANGUL.search(expected)):
        converter = _chinese_converter()
        expected, actual = converter.convert(expected), converter.convert(actual)
    characters = code in _CHARACTER_LANGUAGES or bool(_UNSPACED_SCRIPT.search(expected))
    left = ''.join(expected.split()) if characters else expected.split()
    right = ''.join(actual.split()) if characters else actual.split()
    if not left or not right:
        return 0.0
    return SequenceMatcher(None, left, right, autojunk=False).ratio()


__all__ = ['asr_language_for_synthesis', 'transcript_similarity', 'validate_recognizer_language']
