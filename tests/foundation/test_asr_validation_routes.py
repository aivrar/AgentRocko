import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace
from fastapi import HTTPException
import pytest


def test_gateway_rejects_bad_choice_before_path_read_or_worker_admission():
    tree=ast.parse(Path('engines/tts_server/server/tts_api_server.py').read_text(encoding='utf8'))
    definitions=[node for node in tree.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef))
                 and node.name in {'_validate_transcription_choice','transcribe_generic'}]
    for node in definitions: node.decorator_list=[]
    def forbidden(*args,**kwargs): raise AssertionError('Validation must precede effects')
    namespace={'HTTPException':HTTPException,'TranscribeRequestBody':SimpleNamespace,
               '_resolve_audio_source':forbidden,'_ensure_whisper_worker_ready':forbidden}
    exec(compile(ast.Module(body=definitions,type_ignores=[]),'gateway-asr-validation','exec'),namespace)
    for size,task,language in [('turbo','translate','en'),('underdog','transcribe','zh'),('unknown','transcribe','en')]:
        with pytest.raises(HTTPException) as failure:
            asyncio.run(namespace['transcribe_generic'](SimpleNamespace(size=size,task=task,language=language,source={})))
        assert failure.value.status_code==422


def test_every_gateway_entry_validates_before_worker_acquisition():
    tree=ast.parse(Path('engines/tts_server/server/tts_api_server.py').read_text(encoding='utf8'))
    names={'transcribe_generic','transcribe_upload','transcribe_voice','generate_job_srt','_generate_srt_in_pipeline'}
    for node in tree.body:
        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name in names:
            if node.name == 'transcribe_upload':
                calls=[part for part in node.body if isinstance(part,ast.Expr) and isinstance(part.value,ast.Call)]
                first=calls[0]
            else:
                first=next(part for part in node.body if not (isinstance(part,ast.Expr) and isinstance(part.value,ast.Constant)))
            assert isinstance(first,ast.Expr) and isinstance(first.value,ast.Call)
            assert first.value.func.id=='_validate_transcription_choice'
