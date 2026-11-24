"""TADA reference-conditioned speech using only managed local assets."""
from __future__ import annotations
from dataclasses import dataclass,fields,replace
import hashlib
from pathlib import Path
from typing import Any
import numpy as np


def generation_options(params: dict) -> dict:
    temperature=float(params.get('temperature') if params.get('temperature') is not None else 0.6)
    return {
        'text_do_sample':temperature>0,
        'text_temperature':temperature if temperature>0 else 1.0,
        'text_top_p':float(params.get('top_p') if params.get('top_p') is not None else 0.9),
        'text_top_k':int(params.get('top_k') or 0),
        'text_repetition_penalty':float(params.get('repetition_penalty') or 1.1),
        'acoustic_cfg_scale':float(params.get('cfg_scale') if params.get('cfg_scale') is not None else 1.6),
        'num_flow_matching_steps':int(params.get('nfe_step') or 10),
    }


@dataclass
class TadaState:
    model: Any
    encoder: Any
    prompt_key: tuple | None = None
    prompt: Any = None
    aligner_language: str | None = 'en'


class TadaAdapter:
    parts=('model','encoder','decoder')

    def load(self,ctx):
        import torch
        from tada.modules.tada import TadaForCausalLM
        from tada.modules.encoder import Encoder
        # This adapter manages precision (the UI exposes auto only). Upstream
        # inference and the weighted qualification use BF16, not the generic
        # worker's FP16 auto default. Codec/aligner stay FP32 independently.
        dtype=torch.bfloat16
        root=ctx.models_dir
        model=TadaForCausalLM.from_pretrained(
            root/'tada-model',codec_path=root/'tada-codec',tokenizer_path=root/'tada-tokenizer',
            decoder_device=ctx.device_for('decoder'),device_map=ctx.device_for('model'),
            dtype=dtype,attn_implementation='eager',local_files_only=True)
        model.eval()
        encoder=Encoder.from_pretrained(
            root/'tada-codec',subfolder='encoder',tokenizer_path=root/'tada-tokenizer',
            base_model_config_path=root/'tada-aligner-base',device_map=ctx.device_for('encoder'),
            aligner_device=ctx.device_for('encoder'),dtype=torch.float32,local_files_only=True)
        encoder.eval()
        return TadaState(model,encoder)

    def infer(self,ctx,state,text,params):
        import soundfile as sf
        import torch
        from tada.modules.tada import InferenceOptions
        language=params.get('language') or 'en'
        from agent_rocko.tts_engine_registry import TTS_ENGINES
        supported=TTS_ENGINES[ctx.model]['catalog_field_overrides']['language']['values']
        if language not in supported:
            raise ValueError('Choose a language supported by this TADA variant')
        transcript=str(params.get('reference_text') or '').strip()
        if not transcript:
            raise ValueError('TADA requires the exact reference transcript')
        if params.get('seed'):
            torch.manual_seed(int(params['seed']))
        if state.aligner_language!=language:
            from tada.modules.aligner import Aligner
            # Release the old GPU aligner before loading its replacement. Keep
            # the worker's reservation, and never double its live GPU allocation.
            state.prompt_key,state.prompt=None,None
            if hasattr(state.encoder,'_aligner'):
                del state.encoder._aligner
            state.aligner_language=None
            import gc
            gc.collect()
            if ctx.device_for('encoder').startswith('cuda'):
                torch.cuda.empty_cache()
            subfolder='aligner' if language=='en' else 'aligner-'+('ch' if language=='zh' else language)
            aligner=Aligner.from_pretrained(ctx.models_dir/'tada-codec',subfolder=subfolder,
                tokenizer_path=ctx.models_dir/'tada-tokenizer',base_model_config_path=ctx.models_dir/'tada-aligner-base',
                device_map=ctx.device_for('encoder'),dtype=torch.float32,local_files_only=True)
            state.encoder._aligner=aligner.eval()
            state.aligner_language=language
        with ctx.reference_audio(params,max_seconds=30.0) as reference:
            if not reference:
                raise ValueError('TADA requires a reference voice recording')
            info=sf.info(reference)
            if not 0 < info.duration <=12.0:
                raise ValueError('TADA needs a reference clip of 12 seconds or less and its matching transcript')
            with Path(reference).open('rb') as stream:
                digest=hashlib.file_digest(stream,'sha256').hexdigest()
            key=(digest,transcript,language)
            if state.prompt_key!=key:
                audio,rate=sf.read(reference,dtype='float32',always_2d=True)
                audio=torch.from_numpy(audio.mean(axis=1,keepdims=True).T.copy()).to(ctx.device_for('encoder'))
                with torch.inference_mode():
                    prompt=state.encoder(audio,text=[transcript],sample_rate=rate)
                prompt=replace(prompt,**{field.name:getattr(prompt,field.name).to(ctx.device_for('model'))
                                      for field in fields(prompt) if isinstance(getattr(prompt,field.name),torch.Tensor)})
                state.prompt_key,state.prompt=key,prompt
            options=InferenceOptions(**generation_options(params))
            with torch.inference_mode():
                result=state.model.generate(prompt=state.prompt,text=text,inference_options=options)
        if not result.audio:
            raise RuntimeError('TADA produced no audio')
        audio=result.audio[0].detach().float().cpu().numpy().reshape(-1)
        if not len(audio) or not np.isfinite(audio).all():
            raise RuntimeError('TADA produced invalid audio')
        return audio,24000

    def teardown(self,ctx,state):
        state.prompt_key,state.prompt=None,None


ADAPTER=TadaAdapter()
