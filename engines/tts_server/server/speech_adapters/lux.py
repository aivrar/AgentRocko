"""LuxTTS offline voice cloning; AR owns transcripts, content and placement."""
from __future__ import annotations
from dataclasses import dataclass
import hashlib
import logging
from pathlib import Path
from typing import Any
import numpy as np

logger = logging.getLogger(__name__)


@dataclass
class LuxState:
    engine: Any
    prompt_key: tuple | None = None
    encoded: Any = None


class LuxAdapter:
    parts=('model','vocoder')

    def load(self,ctx):
        from zipvoice.luxvoice import LuxTTS
        return LuxState(LuxTTS(model_path=str(ctx.models_dir/'lux'),device=ctx.device_for('model'),
                      vocoder_device=ctx.device_for('vocoder'),threads=getattr(ctx,'cpu_threads',1)))

    def infer(self,ctx,state,text,params):
        import torch
        if params.get('seed'):
            torch.manual_seed(int(params['seed']))
        reference_text=str(params.get('reference_text') or '').strip()
        if not reference_text: raise ValueError('LuxTTS requires the exact reference transcript')
        with ctx.reference_audio(params,max_seconds=30.0) as reference:
            if not reference: raise ValueError('LuxTTS requires a reference voice recording')
            import soundfile as sf
            info=sf.info(reference)
            if not 0 < info.duration <= 12.0:
                raise ValueError('LuxTTS needs a reference clip of 12 seconds or less and its matching transcript')
            with Path(reference).open('rb') as stream:
                digest=hashlib.file_digest(stream,'sha256').hexdigest()
            key=(digest,reference_text,0.1)
            if state.prompt_key!=key:
                # Keep one prompt only; changing the voice releases its old features.
                encoded=state.engine.encode_prompt(reference,duration=12.0,rms=0.1,reference_text=reference_text)
                state.prompt_key,state.encoded=key,encoded
                logger.info("Lux reference features prepared")
            else:
                logger.info("Lux reference features reused")
            with torch.inference_mode():
                audio=state.engine.generate_speech(text,state.encoded,num_steps=int(params.get('nfe_step') or 4),
                      guidance_scale=float(params.get('cfg_scale') or 3.0),
                      t_shift=float(params.get('t_shift') if params.get('t_shift') is not None else 0.5),
                      speed=1.0)  # AR's common post-processor applies requested speed once.
        return np.asarray(audio,dtype=np.float32).reshape(-1),48000

    def teardown(self,ctx,state):
        state.prompt_key,state.encoded=None,None


ADAPTER=LuxAdapter()
