"""Omitted opening words must not displace observed speech anchors."""
import ast
from difflib import SequenceMatcher
from pathlib import Path
import re

import pytest


def aligner():
    path = Path('engines/tts_server/server/tts_api_server.py')
    names = {'_subtitle_token_key', '_spread_source_tokens', '_source_guided_word_timings'}
    nodes = [n for n in ast.parse(path.read_text(encoding='utf-8')).body
             if isinstance(n, ast.FunctionDef) and n.name in names]
    assert len(nodes) == len(names)
    scope = dict(re=re, SequenceMatcher=SequenceMatcher)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), 'exec'), scope)
    return scope['_source_guided_word_timings']


@pytest.mark.parametrize('source, observed, duration', [
    ('Missing opening. Known ending.', [
        {'word':'Known', 'start':2.0, 'end':2.6},
        {'word':'ending.', 'start':2.6, 'end':3.2}], 3.5),
    ('Following the melody, it found a blue star blinking like a lighthouse. The signal was no distress call.', [
        {'word':'The', 'start':4.16, 'end':4.68},
        {'word':'signal', 'start':4.68, 'end':5.2},
        {'word':'was', 'start':5.2, 'end':5.44},
        {'word':'no', 'start':5.44, 'end':5.68},
        {'word':'distress', 'start':5.68, 'end':6.08},
        {'word':'call.', 'start':6.08, 'end':6.54}], 6.6),
])
def test_omitted_prefix_uses_available_leading_span_without_shifting_observed_words(source, observed, duration):
    words, meta = aligner()(source, observed, duration)
    prefix = len(source.split()) - len(observed)
    assert ' '.join(w['word'] for w in words) == source
    assert words[0]['start'] == 0
    assert words[prefix - 1]['end'] == pytest.approx(observed[0]['start'], abs=.001)
    assert words[prefix:] == observed
    assert meta['mode'] == 'source_guided'  # Interpolation is not acoustic proof.


def test_observed_initial_silence_and_internal_gap_are_preserved():
    words, _ = aligner()('One missing word. Last.', [
        {'word':'One', 'start':.4, 'end':.8},
        {'word':'Last.', 'start':2.2, 'end':2.6}], 3.0)
    assert words[0] == {'word':'One', 'start':.4, 'end':.8}
    assert words[-1] == {'word':'Last.', 'start':2.2, 'end':2.6}
    assert words[1]['start'] == .8 and words[2]['end'] == 2.2
