"""Audex speech with shared Transformers and managed, reviewed local modules."""
from __future__ import annotations
from dataclasses import dataclass
import json
import re
from typing import Any
import numpy as np

SYSTEM_PROMPT='You are a helpful and harmless assistant.\n\nYou are not allowed to use any tools.'


def speech_prompt(text: str) -> str:
    return (f'<|im_start|>system\n{SYSTEM_PROMPT}<|im_end|>\n'
            f'<|im_start|>user\n<|text to speech|> Generate speech for this transcription. '
            f'{text}<|im_end|>\n<|im_start|>assistant\n<think></think><speechgen_start>')


@dataclass
class AudexState:
    model: Any
    tokenizer: Any
    decoder: Any
    speech_codes: dict[int,int]
    stop_token: int


class AudexAdapter:
    parts=('model','decoder')

    def load(self,ctx):
        import torch
        from transformers import PreTrainedTokenizerFast
        from audex_ar.dense.modeling_nemotron_dense import NemotronDenseConfig,NemotronDenseForCausalLM
        from audex_ar.codec.modeling_audex_causal_speech_decoder import AudexCausalSpeechDecoderModel
        root=ctx.models_dir/'audex'
        # Speech generation uses the same trained dense weights, without
        # allocating the audio-input tower that only recognition needs.
        config=NemotronDenseConfig.from_dict(json.loads((root/'checkpoint_folder_full/config.json').read_text()))
        model,loading=NemotronDenseForCausalLM.from_pretrained(root/'checkpoint_folder_full',config=config,
            dtype=torch.bfloat16,local_files_only=True,device_map=ctx.device_for('model'),output_loading_info=True)
        unexpected=[name for name in loading['unexpected_keys'] if not name.startswith(('audio_encoder.','audio_projector.'))]
        if loading['missing_keys'] or loading.get('mismatched_keys') or unexpected:
            raise RuntimeError('Audex speech weights do not match the reviewed dense model')
        model.eval()
        tokenizer=PreTrainedTokenizerFast.from_pretrained(root/'checkpoint_folder_full',local_files_only=True)
        decoder=AudexCausalSpeechDecoderModel.from_pretrained(root/'audex_causal_speech_decoder',
            dtype=torch.float32,local_files_only=True,device_map=ctx.device_for('decoder')).eval()
        codes={value:int(match.group(1)) for name,value in tokenizer.get_vocab().items()
               if (match:=re.fullmatch(r'<speechcodec_(\d+)>',name))}
        if len(codes)!=65536:raise RuntimeError('Audex speech vocabulary is incomplete')
        stop=tokenizer.convert_tokens_to_ids('<speechgen_end>')
        if stop is None or stop==tokenizer.unk_token_id:raise RuntimeError('Audex speech end token is missing')
        return AudexState(model,tokenizer,decoder,codes,stop)

    def infer(self,ctx,state,text,params):
        import torch
        if params.get('seed'):torch.manual_seed(int(params['seed']))
        tokens=state.tokenizer(speech_prompt(text),return_tensors='pt',add_special_tokens=False)
        tokens={name:value.to(ctx.device_for('model')) for name,value in tokens.items()}
        temperature=float(params.get('temperature') if params.get('temperature') is not None else 0.8)
        cfg=float(params.get('cfg_scale') if params.get('cfg_scale') is not None else 1.0)
        if not 1<=cfg<=3:raise ValueError('Audex guidance must be between 1 and 3')
        options={'max_new_tokens':min(1500,max(128,len(text)*10+128)),
                 'min_new_tokens':50,'eos_token_id':state.stop_token,
                 'pad_token_id':state.tokenizer.pad_token_id or state.tokenizer.eos_token_id,
                 'do_sample':temperature>0,'use_cache':True}
        if temperature>0:options.update(temperature=temperature,
            top_p=float(params.get('top_p') if params.get('top_p') is not None else 1.0),
            top_k=int(params.get('top_k') or 0))
        if cfg>1:
            negative=state.tokenizer(speech_prompt(''),return_tensors='pt',add_special_tokens=False)
            options.update(guidance_scale=cfg,
                negative_prompt_ids=negative['input_ids'].to(ctx.device_for('model')),
                negative_prompt_attention_mask=negative['attention_mask'].to(ctx.device_for('model')))
        with torch.inference_mode():
            output=state.model.generate(**tokens,**options)
        generated=output[0,tokens['input_ids'].shape[-1]:].tolist()
        codes=[]
        for token in generated:
            if token==state.stop_token:break
            if token in state.speech_codes:codes.append(state.speech_codes[token])
        if not codes:raise RuntimeError('Audex generated no speech tokens')
        session=state.decoder.create_session(chunk_frames=5)
        chunks=[]
        with torch.inference_mode():
            for rate,chunk in session.push([[value] for value in codes]):
                if rate!=16000:raise RuntimeError('Audex decoder sample rate differs from its speech profile')
                chunks.append(np.asarray(chunk).reshape(-1))
            for rate,chunk in session.flush():
                if rate!=16000:raise RuntimeError('Audex decoder sample rate differs from its speech profile')
                chunks.append(np.asarray(chunk).reshape(-1))
        if not chunks:raise RuntimeError('Audex decoded no speech')
        audio=np.concatenate(chunks).astype(np.float32,copy=False)
        if not len(audio) or not np.isfinite(audio).all():raise RuntimeError('Audex produced invalid audio')
        return audio,16000

    def teardown(self,ctx,state):
        pass


ADAPTER=AudexAdapter()


