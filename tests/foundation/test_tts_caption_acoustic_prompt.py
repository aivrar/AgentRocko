"""Caption ASR must hear the audio independently of the script it will align."""
import ast
import asyncio
import json
import re
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from .test_tts_caption_prefix_timing import aligner


@pytest.mark.parametrize('route,guided', [('pipeline', True), ('regenerate', True), ('regenerate', False)])
def test_caption_recognition_does_not_feed_the_script_as_prior_speech(tmp_path, route, guided):
    source = 'Opening words stay. Ending words stay.'
    words = [{'word': word, 'start': i * .3, 'end': (i + 1) * .3}
             for i, word in enumerate(source.split())]
    response = SimpleNamespace(raise_for_status=lambda: None,
        json=lambda: {'words': words, 'text': source, 'language': 'en'})
    calls, ready = [], []
    def recognize(url, *, json):
        assert 'initial_prompt' not in json
        assert json['size'] == 'base' and json['word_timestamps'] is True
        calls.append(json)
        return response
    class Client:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        post = staticmethod(recognize)
    class AsyncClient(Client):
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, *args, **kwargs): return recognize(*args, **kwargs)
    worker = SimpleNamespace(port=1234, worker_id='fixture-worker')
    async def ensure_worker(): return worker
    audio = tmp_path / 'clip.flac'
    audio.write_bytes(b'fixture')
    job = {'model': 'kokoro', 'status': 'completed', 'input_text': source, 'final_file': audio.name, 'total_duration_sec': 2}
    committed = []
    caller_thread = threading.get_ident()
    align = aligner()
    def checked_align(*args):
        if route == 'regenerate':
            assert threading.get_ident() != caller_thread
        return align(*args)
    namespace = dict(Path=Path, json=json, re=re, asyncio=asyncio, uuid=uuid, JobSrtRequest=lambda: None,
        _validate_transcription_choice=lambda *a, **k: None,
        require_observed_runtime_content=lambda *a: None,
        _subtitle_source_text=lambda model, text: text,
        _ensure_pipeline_worker_ready_sync=lambda *a: None,
        _reserve_worker=lambda *a: worker, _ensure_whisper_worker_ready=ensure_worker,
        httpx=SimpleNamespace(Client=Client, AsyncClient=AsyncClient, HTTPError=OSError),
        registry=SimpleNamespace(mark_ready=ready.append, mark_busy=lambda *a: None),
        _source_guided_word_timings=checked_align,
        _build_srt=lambda rows, count: '1\n00:00:00,000 --> 00:00:02,000\n' + ' '.join(r['word'] for r in rows),
        _safe_job_file_name=lambda value: value,
        job_manager=SimpleNamespace(get_job=lambda _: job, get_job_dir=lambda _: tmp_path,
            record_caption_result=lambda *args: committed.append(args) or True),
        logger=SimpleNamespace(info=lambda *a: None, warning=lambda *a: None), _ts=lambda: '')
    tree = ast.parse(Path('engines/tts_server/server/tts_api_server.py').read_text(encoding='utf8'))
    nodes = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
             and n.name in {'_generate_srt_in_pipeline', 'generate_job_srt'}]
    for node in nodes:
        node.decorator_list = []
    exec(compile(ast.Module(body=nodes, type_ignores=[]), 'caption-routes', 'exec'), namespace)
    if route == 'pipeline':
        result = namespace['_generate_srt_in_pipeline'](audio, tmp_path, 'clip', 3, 'base', source, 2, 'kokoro')
    else:
        result = asyncio.run(namespace['generate_job_srt']('fixture', SimpleNamespace(size='base', source_guided=guided, words_per_line=3)))
    assert len(calls) == 1 and ready == ['fixture-worker']
    timing_path = tmp_path / 'clip_timing.json' if route == 'pipeline' else Path(result['timing_path'])
    timing = json.loads(timing_path.read_text())
    assert timing['raw_text'] == timing['source_text'] == timing['text'] == source
    assert timing['raw_words'] == words
    assert result['word_count'] == len(words)
    if route == 'regenerate':
        assert len(committed) == 1
        assert committed[0][3]['timing_path'] == str(timing_path)
