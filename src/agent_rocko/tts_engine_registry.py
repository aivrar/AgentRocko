"""Agent Rocko's single per-engine authority for the private speech runtime.

Each speech engine is one entry. Planning, the private gateway, workers,
capacity review, precision policy and content readiness derive their per-model
views from this table, so adding an engine means adding one entry here plus its
adapter, wheels and component pack -- never editing parallel tables.

Entry fields (optional unless noted):

* ``kind`` (required): ``synthesis_engine`` or ``auxiliary_transcription``.
* ``setup`` (required): UI/installation metadata (display, weights layout,
  reference-audio/text and style-tag support).
* ``vram_gb`` (required): conservative planning estimate; load rechecks live.
* ``host_ram_gb``: independent host load-peak estimate when the GPU envelope
  includes substantial cache space; otherwise host staging uses twice VRAM.
* ``text_limit``, ``infer_timeout_sec``, ``defaults``, ``params``,
  ``audio_profile``: required for synthesis engines.
* ``install_timeout_sec``, ``explicit_precision``, ``network_backed``,
  ``voice_extras``, ``voice_note``, ``static_voices``, ``sentinel_files``,
  ``additional_files``, ``ui_fields``, ``param_overrides``,
  ``catalog_field_overrides``, ``catalog_required_fields``,
  ``gateway_required_inputs``.
* ``subtitle_strip_patterns``: regexes for inline engine controls (event or
  style tags) removed from the script before source-guided subtitles.
* ``adapter``: module under ``engines/tts_server/server/speech_adapters`` that
  owns load/infer/teardown. Required for new engines; legacy engines without
  it use the worker's built-in dispatch.
* ``parts``: placeable parts with planning memory, e.g.
  ``{"backbone": {"vram_gb": 6.0}, "codec": {"vram_gb": 0.6, "cpu_ok": True}}``.
  The worker manager may place parts on different devices.
* ``weights_gb``: total on-disk weight size; scales load timeouts on slow disks.
* ``family`` / ``variant``: groups precision/quantization variants of one
  engine (each variant is its own engine id with its own component pack).
* ``min_compute_capability``, ``requires_gpu``, ``cpu_fallback``: machine
  feasibility and placement policy.

This module is pure data plus read-only projections; it never imports the
gateway, starts processes or touches the filesystem.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any


SYNTHESIS_ENGINE = "synthesis_engine"
AUXILIARY_TRANSCRIPTION = "auxiliary_transcription"
DEFAULT_TEXT_LIMIT = 300
# Fallback profile for models without their own (kept for gateway lookups).
DEFAULT_AUDIO_PROFILE: dict[str, float | int] = {
    'clipping': 0.95, 'lufs': -23.0, 'trim_db': -35, 'min_silence_ms': 400,
    'front_protect_ms': 100, 'end_protect_ms': 800, 'inter_pause_sec': 0.25,
    'front_pad_sec': 0.0, 'padding_sec': 0.5, 'sample_rate': 24000, 'crossfade_sec': 0.0,
}

TTS_ENGINES: dict[str, dict[str, Any]] = {
    'bark': {
        'kind': 'synthesis_engine',
        'setup': {
            'display': 'Bark',
            'desc': 'Expressive TTS - laughter, music, emotions',
            'weights_repo': 'erogol/bark',
            'weights_dir': 'coqui/tts/tts_models--multilingual--multi-dataset--bark',
            'extra_weights_dirs': ['bark-voices'],
            'weights_size': '~12GB + voice prompts',
            'ref_audio': False,
            'ref_text': False,
            'style_tags': True,
            'builtin_voices': True,
        },
        'vram_gb': 6,
        'text_limit': 200,
        'infer_timeout_sec': 600.0,
        'defaults': {'temperature': 0.7, 'waveform_temperature': 0.7},
        'params': ['temperature', 'waveform_temperature', 'speed'],
        'audio_profile': {
            'clipping': 0.95,
            'lufs': -23.0,
            'trim_db': -35,
            'min_silence_ms': 500,
            'front_protect_ms': 100,
            'end_protect_ms': 800,
            'inter_pause_sec': 0.2,
            'front_pad_sec': 0.0,
            'padding_sec': 0.5,
            'sample_rate': 24000,
            'history_reset_every': 5,
        },
        'explicit_precision': True,
        'voice_extras': {'default_voice': 'v2/en_speaker_6', 'example': '[laughs] That was fun!'},
        'voice_note': (
            'Bundled v2 presets cover en, de, es, fr, hi, it, ja, ko, pl, pt, ru, tr, zh with '
            'speakers 0-9. Default: v2/en_speaker_6. Voice is kept consistent across chunks '
            'via history prompt chaining.'
        ),
        'sentinel_files': ['config.json', 'coarse_2.pt', 'fine_2.pt', 'text_2.pt', 'tokenizer.pth'],
        'additional_files': [
            'bark-voices/speaker_embeddings/v2/en_speaker_6_semantic_prompt.npy',
            'bark-voices/speaker_embeddings/v2/en_speaker_6_coarse_prompt.npy',
            'bark-voices/speaker_embeddings/v2/en_speaker_6_fine_prompt.npy',
        ],
    },
    'chatterbox': {
        'kind': 'synthesis_engine',
        'setup': {
            'display': 'Chatterbox',
            'desc': 'Emotion control, voice cloning, voice conversion',
            'weights_repo': 'ResembleAI/chatterbox',
            'weights_dir': 'chatterbox',
            'required_weight_files': [
                've.safetensors',
                't3_cfg.safetensors',
                's3gen.safetensors',
                'tokenizer.json',
                'conds.pt',
            ],
            'weights_size': 'English runtime assets only',
            'ref_audio': True,
            'ref_text': False,
            'style_tags': False,
            'builtin_voices': False,
        },
        'vram_gb': 4,
        'text_limit': 250,
        'infer_timeout_sec': 600.0,
        'defaults': {'temperature': 0.8, 'repetition_penalty': 1.2, 'exaggeration': 0.5, 'cfg_weight': 0.5},
        'catalog_field_overrides': {
            'temperature': {'exclusive_minimum': 0.0},
            'mode': {'values': ['tts', 'voice_conversion'], 'label': 'Mode'},
        },
        'params': ['temperature', 'speed', 'repetition_penalty', 'exaggeration', 'cfg_weight', 'mode'],
        'audio_profile': {
            'clipping': 0.95,
            'lufs': -23.0,
            'trim_db': -35,
            'min_silence_ms': 400,
            'front_protect_ms': 100,
            'end_protect_ms': 800,
            'inter_pause_sec': 0.25,
            'front_pad_sec': 0.0,
            'padding_sec': 0.5,
            'sample_rate': 24000,
        },
        'voice_note': (
            'Chatterbox uses reference audio for voice cloning and audio-to-audio voice conversion '
            '(mode="voice_conversion" with reference_artifact_ids=[source_audio] + voice, or '
            '[source_audio, target_voice]). Upload WAV files via the Voices tab. Adjustable '
            'parameters: exaggeration (0-2, default 0.5), cfg_weight (0-1, default 0.5).'
        ),
    },
    'dia': {
        'kind': 'synthesis_engine',
        'setup': {
            'display': 'Dia 1.6B',
            'desc': 'Dialogue TTS with [S1]/[S2] speaker tags',
            'weights_repo': 'nari-labs/Dia-1.6B-0626',
            'weights_dir': 'dia',
            'required_weight_files': ['config.json', 'dia-v1.pth'],
            'extra_weights_dirs': ['dia-dac'],
            'weights_size': '~6.45GB selected checkpoint + local DAC decoder',
            'ref_audio': True,
            'ref_text': False,
            'style_tags': True,
            'builtin_voices': False,
        },
        'vram_gb': 8,
        'text_limit': 400,
        'infer_timeout_sec': 180.0,
        'defaults': {'temperature': 1.8, 'cfg_scale': 3.0, 'top_p': 0.9, 'top_k': 50},
        'params': ['temperature', 'cfg_scale', 'speed', 'top_p', 'top_k'],
        'audio_profile': {
            'clipping': 0.95,
            'lufs': -23.0,
            'trim_db': -35,
            'min_silence_ms': 400,
            'front_protect_ms': 100,
            'end_protect_ms': 800,
            'inter_pause_sec': 0.25,
            'front_pad_sec': 0.0,
            'padding_sec': 0.5,
            'sample_rate': 44100,
        },
        'install_timeout_sec': 10800,
        'explicit_precision': True,
        'voice_extras': {'example': '[S1] Hello there! (laughs) [S2] Hey, how are you?'},
        'voice_note': (
            'Dia uses [S1] and [S2] speaker tags inline in text for dialogue. Upload '
            'reference audio via the Voices tab for voice cloning. Supports non-verbal '
            'expressions: (laughs), (sighs), (clears throat), etc.'
        ),
        'additional_files': ['dia-dac/weights_44khz_8kbps_0.0.1.pth'],
    },
    'f5': {
        'kind': 'synthesis_engine',
        'setup': {
            'display': 'F5-TTS',
            'desc': 'Diffusion TTS, reference audio cloning',
            'weights_repo': 'SWivid/F5-TTS',
            'weights_dir': 'f5-tts',
            'required_weight_files': ['F5TTS_v1_Base/model_1250000.safetensors', 'F5TTS_v1_Base/vocab.txt'],
            'weights_size': '~1.35GB selected checkpoint',
            'ref_audio': True,
            'ref_text': True,
            'style_tags': False,
            'builtin_voices': False,
        },
        'vram_gb': 3,
        'text_limit': 250,
        'infer_timeout_sec': 600.0,
        'defaults': {'nfe_step': 32, 'cfg_scale': 2.0, 'seed': 0},
        'params': ['nfe_step', 'cfg_scale', 'speed', 'seed'],
        'audio_profile': {
            'clipping': 0.95,
            'lufs': -23.0,
            'trim_db': -40,
            'min_silence_ms': 400,
            'front_protect_ms': 80,
            'end_protect_ms': 600,
            'inter_pause_sec': 0.15,
            'front_pad_sec': 0.0,
            'padding_sec': 0.5,
            'sample_rate': 24000,
        },
        'voice_note': (
            'F5-TTS requires reference audio + transcript for voice cloning. Upload WAV files '
            "via the Voices tab and set 'reference_text' to the transcript of that audio."
        ),
        'additional_files': ['f5-vocos/config.yaml', 'f5-vocos/pytorch_model.bin'],
        'catalog_required_fields': ['text', 'voice', 'reference_text'],
        'gateway_required_inputs': ['reference_audio', 'reference_text'],
    },
    'fish': {
        'kind': 'synthesis_engine',
        'setup': {
            'display': 'Fish Speech',
            'desc': 'Fast TTS with voice cloning (OpenAudio S1-mini)',
            'weights_repo': 'fishaudio/openaudio-s1-mini',
            'weights_dir': 'fish-speech',
            'required_weight_files': [
                'model.pth',
                'codec.pth',
                'config.json',
                'tokenizer.tiktoken',
                'special_tokens.json',
            ],
            'weights_size': '~3.4GB model + codec',
            'ref_audio': True,
            'ref_text': True,
            'style_tags': True,
            'builtin_voices': False,
        },
        'vram_gb': 5,
        'text_limit': 250,
        'infer_timeout_sec': 180.0,
        'defaults': {'temperature': 0.8, 'repetition_penalty': 1.1, 'top_p': 0.8, 'seed': 0},
        'params': ['temperature', 'speed', 'repetition_penalty', 'top_p', 'seed'],
        'audio_profile': {
            'clipping': 0.95,
            'lufs': -23.0,
            'trim_db': -40,
            'min_silence_ms': 400,
            'front_protect_ms': 80,
            'end_protect_ms': 600,
            'inter_pause_sec': 0.2,
            'front_pad_sec': 0.0,
            'padding_sec': 0.5,
            'sample_rate': 24000,
        },
        'explicit_precision': True,
        'voice_extras': {'example': 'The silver river flows quietly.'},
        'voice_note': (
            'Fish Speech works without a reference, or clones from a short, clean, dry WAV. '
            "For cloning, set 'voice' to an uploaded voice and 'reference_text' to its exact "
            'transcript. Prefer a 5-15 second single-speaker sample; long audiobook excerpts '
            'reduced intelligibility in the guarded probe.'
        ),
        'param_overrides': {'temperature': (0.0, 1.0, 0.05)},
    },
    'higgs': {
        'kind': 'synthesis_engine',
        'setup': {
            'display': 'Higgs Audio 3B',
            'desc': 'Expressive speech and voice cloning (CPU supported)',
            'weights_repo': 'bosonai/higgs-tts-2-3b-base',
            'weights_dir': 'higgs-audio',
            'required_weight_files': [
                'config.json',
                'model.safetensors',
                'tokenizer.json',
                'tokenizer_config.json',
                'processor_config.json',
                'chat_template.jinja',
            ],
            'extra_weights_dirs': ['higgs-audio-tokenizer'],
            'weights_size': '~12GB speech model + audio codec',
            'ref_audio': True,
            'ref_text': True,
            'style_tags': False,
            'builtin_voices': False,
        },
        'vram_gb': 16,
        'text_limit': 500,
        'infer_timeout_sec': 180.0,
        'defaults': {'temperature': 0.3, 'top_p': 0.95, 'top_k': 50, 'seed': 0},
        'params': ['temperature', 'speed', 'top_p', 'top_k', 'seed'],
        'audio_profile': {
            'clipping': 0.95,
            'lufs': -23.0,
            'trim_db': -35,
            'min_silence_ms': 400,
            'front_protect_ms': 100,
            'end_protect_ms': 800,
            'inter_pause_sec': 0.25,
            'front_pad_sec': 0.0,
            'padding_sec': 0.5,
            'sample_rate': 24000,
        },
        'install_timeout_sec': 14400,
        'explicit_precision': True,
        'voice_extras': {'example': 'The lantern glows beside us.'},
        'voice_note': (
            'Higgs works without a reference, accepts a natural-language scene/speaker '
            'description, or clones from reference audio plus its exact transcript. It is '
            'best for long-form and dialogue-style prosody; cold load is expensive, so batch '
            'related lines while the worker is warm.'
        ),
        'additional_files': ['higgs-audio-tokenizer/config.json', 'higgs-audio-tokenizer/model.safetensors'],
        'ui_fields': {
            'voice_description': {
                'label': 'Scene / Speaker Description',
                'type': 'text',
                'default': '',
                'placeholder': 'e.g. SPEAKER0: warm mature voice; moderate pace; quiet studio',
            },
        },
        'catalog_field_overrides': {
            'voice_description': {
                'label': 'Scene / speaker description',
                'placeholder': 'SPEAKER0: warm mature voice; moderate pace; quiet studio',
            },
        },
    },
    'kokoro': {
        'kind': 'synthesis_engine',
        'setup': {
            'display': 'Kokoro 82M',
            'desc': 'Lightweight, fast, 54 built-in voices',
            'weights_repo': 'hexgrad/Kokoro-82M',
            'weights_dir': 'kokoro',
            'weights_size': '~300MB',
            'ref_audio': False,
            'ref_text': False,
            'style_tags': False,
            'builtin_voices': True,
        },
        'vram_gb': 1,
        'text_limit': 500,
        'infer_timeout_sec': 120.0,
        'defaults': {},
        'params': ['speed'],
        'audio_profile': {
            'clipping': 0.95,
            'lufs': -23.0,
            'trim_db': -40,
            'min_silence_ms': 300,
            'front_protect_ms': 250,
            'end_protect_ms': 1100,
            'inter_pause_sec': 0.3,
            'front_pad_sec': 0.15,
            'padding_sec': 0.5,
            'sample_rate': 24000,
        },
        'voice_note': (
            'Prefix meanings: a=American, b=British, j=Japanese, z=Mandarin, e=Spanish, '
            'f=French, h=Hindi, i=Italian, p=Portuguese. f/m after prefix = female/male.'
        ),
        'sentinel_files': ['config.json', 'kokoro-v1_0.pth', 'voices/af_heart.pt'],
        'additional_files': [
            'kokoro-en/config.cfg',
            'kokoro-en/meta.json',
            'kokoro-en/tokenizer',
            'kokoro-en/tok2vec/model',
            'kokoro-en/tagger/model',
        ],
    },
    'qwen': {
        'kind': 'synthesis_engine',
        'setup': {
            'display': 'Qwen Omni 7B',
            'desc': 'Two-voice speech output from Qwen Omni',
            'weights_repo': 'Qwen/Qwen2.5-Omni-7B',
            'weights_dir': 'qwen-omni',
            'required_weight_files': [
                'config.json',
                'model.safetensors.index.json',
                'model-00001-of-00005.safetensors',
                'model-00002-of-00005.safetensors',
                'model-00003-of-00005.safetensors',
                'model-00004-of-00005.safetensors',
                'model-00005-of-00005.safetensors',
                'spk_dict.pt',
                'tokenizer.json',
            ],
            'weights_size': '~21GB selected runtime snapshot',
            'ref_audio': False,
            'ref_text': False,
            'style_tags': False,
            'builtin_voices': True,
        },
        'vram_gb': 16,
        'text_limit': 500,
        'infer_timeout_sec': 180.0,
        'defaults': {'temperature': 0.9, 'top_p': 0.8, 'top_k': 40, 'seed': 0},
        'params': ['temperature', 'speed', 'top_p', 'top_k', 'seed'],
        'audio_profile': {
            'clipping': 0.95,
            'lufs': -23.0,
            'trim_db': -35,
            'min_silence_ms': 400,
            'front_protect_ms': 100,
            'end_protect_ms': 800,
            'inter_pause_sec': 0.25,
            'front_pad_sec': 0.0,
            'padding_sec': 0.5,
            'sample_rate': 24000,
        },
        'install_timeout_sec': 14400,
        'voice_extras': {'default_voice': 'Chelsie', 'example': 'The lantern glows beside us.'},
        'voice_note': (
            'Two pinned built-in voices: Chelsie is warm and clear (default); Ethan is bright '
            'and energetic. Qwen Omni does not clone uploaded voices through this API.'
        ),
        'static_voices': ['Chelsie', 'Ethan'],
    },
    'vibevoice': {
        'kind': 'synthesis_engine',
        'setup': {
            'display': 'VibeVoice',
            'desc': 'Long-form turn-based TTS with up to four voices',
            'weights_repo': 'microsoft/VibeVoice-1.5B',
            'weights_dir': 'vibevoice',
            'required_weight_files': [
                'config.json',
                'preprocessor_config.json',
                'model.safetensors.index.json',
                'model-00001-of-00003.safetensors',
                'model-00002-of-00003.safetensors',
                'model-00003-of-00003.safetensors',
            ],
            'extra_weights_dirs': ['vibevoice-qwen-tokenizer'],
            'weights_size': '~5.41GB checkpoint + local Qwen tokenizer',
            'ref_audio': True,
            'ref_text': False,
            'style_tags': False,
            'builtin_voices': False,
        },
        'vram_gb': 7,
        'text_limit': 800,
        'infer_timeout_sec': 300.0,
        'defaults': {'cfg_scale': 1.3, 'seed': 0},
        'params': ['cfg_scale', 'speed', 'seed'],
        'audio_profile': {
            'clipping': 0.95,
            'lufs': -23.0,
            'trim_db': -35,
            'min_silence_ms': 400,
            'front_protect_ms': 100,
            'end_protect_ms': 800,
            'inter_pause_sec': 0.25,
            'front_pad_sec': 0.0,
            'padding_sec': 0.5,
            'sample_rate': 24000,
        },
        'explicit_precision': True,
        'voice_extras': {'example': 'Speaker 1: Welcome.\nSpeaker 2: Glad to be here.'},
        'voice_note': (
            'VibeVoice is designed for long-form natural turn-taking (not overlapping '
            "speech). Use 'Speaker N:' lines and pass one to four voice paths in JSON "
            "'reference_audios' in speaker order; singular 'voice' or 'reference_audio' also "
            'works.'
        ),
        'additional_files': ['vibevoice-qwen-tokenizer/tokenizer.json'],
        'gateway_required_inputs': ['reference_audio'],
    },
    'whisper': {
        'worker_base_vram_gb': 1.0,
        'kind': 'auxiliary_transcription',
        'setup': {
            'display': 'Whisper',
            'desc': 'Speech recognition for verification',
            'weights_repo': 'openai/whisper-base',
            'weights_dir': 'whisper',
            'required_weight_files': ['base.pt'],
            'weights_size': '~145MB base model; other sizes optional',
            'ref_audio': False,
            'ref_text': False,
            'style_tags': False,
            'builtin_voices': False,
        },
        'vram_gb': 10,
    },
    'underdog': {
        'kind': 'auxiliary_transcription',
        'setup': {
            'display': 'Underdog ASR',
            'desc': 'Disfluency-removing English speech recognition (Parakeet-TDT 0.6B)',
            'weights_repo': 'ConwayResearch/Underdog-Bark-3.0-Clean',
            'weights_dir': 'underdog',
            'required_weight_files': ['model.bark'],
            'extra_weights_dirs': ['underdog-processor'],
            'weights_size': '~180MB entropy-coded weights + Parakeet processor',
            'ref_audio': False,
            'ref_text': False,
            'style_tags': False,
            'builtin_voices': False,
        },
        'vram_gb': 3,
        'weights_gb': 0.2,
        'adapter': 'underdog',
        'asr_backend': True,
        'asr_profile': {
            'params': '600M', 'vram': '~3GB', 'speed': '~20x',
            'note': 'English only; removes fillers and false starts; word timings for subtitles',
            'languages': ['en'], 'translate': False,
        },
        'additional_files': [
            'underdog-processor/config.json',
            'underdog-processor/generation_config.json',
            'underdog-processor/processor_config.json',
            'underdog-processor/tokenizer.json',
            'underdog-processor/tokenizer_config.json',
        ],
    },
    'xtts': {
        'kind': 'synthesis_engine',
        'setup': {
            'display': 'XTTS v2',
            'desc': 'Multilingual voice cloning, 58 built-in voices',
            'weights_repo': 'coqui/XTTS-v2',
            'weights_dir': 'xtts-v2',
            'weights_size': '~1.8GB',
            'ref_audio': True,
            'ref_text': False,
            'style_tags': False,
            'builtin_voices': True,
        },
        'vram_gb': 3,
        'text_limit': 250,
        'infer_timeout_sec': 600.0,
        'defaults': {'temperature': 0.65, 'repetition_penalty': 2.0, 'top_k': 50, 'top_p': 0.85},
        'params': ['temperature', 'speed', 'repetition_penalty', 'top_p', 'top_k'],
        'audio_profile': {
            'clipping': 0.95,
            'lufs': -23.0,
            'trim_db': -35,
            'min_silence_ms': 500,
            'front_protect_ms': 100,
            'end_protect_ms': 800,
            'inter_pause_sec': 0.25,
            'front_pad_sec': 0.0,
            'padding_sec': 0.5,
            'sample_rate': 24000,
        },
        'voice_note': (
            "Built-in voices: set 'voice' to a speaker name and 'mode' to 'built-in'. For "
            "voice cloning: set 'voice' to a WAV file path and 'mode' to 'cloned' (default)."
        ),
        'sentinel_files': ['config.json', 'model.pth', 'speakers_xtts.pth', 'vocab.json'],
        'ui_fields': {
            'language': {
                'label': 'Language',
                'type': 'select',
                'default': 'en',
                'options': [
                    ['en', 'English'],
                    ['es', 'Spanish'],
                    ['fr', 'French'],
                    ['de', 'German'],
                    ['it', 'Italian'],
                    ['pt', 'Portuguese'],
                    ['pl', 'Polish'],
                    ['tr', 'Turkish'],
                    ['ru', 'Russian'],
                    ['nl', 'Dutch'],
                    ['cs', 'Czech'],
                    ['ar', 'Arabic'],
                    ['zh-cn', 'Chinese'],
                    ['ja', 'Japanese'],
                    ['ko', 'Korean'],
                    ['hu', 'Hungarian'],
                    ['hi', 'Hindi'],
                ],
            },
        },
        'catalog_field_overrides': {
            'language': {
                'values': [
                    'en',
                    'es',
                    'fr',
                    'de',
                    'it',
                    'pt',
                    'pl',
                    'tr',
                    'ru',
                    'nl',
                    'cs',
                    'ar',
                    'zh-cn',
                    'ja',
                    'ko',
                    'hu',
                    'hi',
                ],
                'value_labels': {
                    'en': 'English',
                    'es': 'Spanish',
                    'fr': 'French',
                    'de': 'German',
                    'it': 'Italian',
                    'pt': 'Portuguese',
                    'pl': 'Polish',
                    'tr': 'Turkish',
                    'ru': 'Russian',
                    'nl': 'Dutch',
                    'cs': 'Czech',
                    'ar': 'Arabic',
                    'zh-cn': 'Chinese',
                    'ja': 'Japanese',
                    'ko': 'Korean',
                    'hu': 'Hungarian',
                    'hi': 'Hindi',
                },
            },
        },
    },
    'qwen3tts_base': {   'kind': 'synthesis_engine',
        'setup': {   'display': 'Qwen3-TTS 1.7B Base',
                     'desc': '10-language voice cloning from a short reference clip',
                     'weights_repo': 'Qwen/Qwen3-TTS-12Hz-1.7B-Base',
                     'weights_dir': 'qwen3-tts-1.7b-base',
                     'required_weight_files': [   'config.json',
                                                  'generation_config.json',
                                                  'model.safetensors',
                                                  'vocab.json',
                                                  'merges.txt',
                                                  'tokenizer_config.json',
                                                  'preprocessor_config.json',
                                                  'speech_tokenizer/model.safetensors',
                                                  'speech_tokenizer/config.json',
                                                  'speech_tokenizer/preprocessor_config.json'],
                     'weights_size': '~4.5GB checkpoint + 12Hz speech tokenizer',
                     'ref_audio': True,
                     'ref_text': True,
                     'style_tags': False,
                     'builtin_voices': False},
        'vram_gb': 6,
        'weights_gb': 4.5,
        'adapter': 'qwen3_tts',
        'qwen3_mode': 'base',
        'catalog_required_fields': ['text', 'voice'],
        'gateway_required_inputs': ['reference_audio'],
        'family': 'qwen3_tts',
        'variant': '1.7b',
        'catalog_excluded_fields': ['voice_description'],
        'text_limit': 300,
        'infer_timeout_sec': 300.0,
        'defaults': {   'temperature': 0.9,
                        'top_p': 1.0,
                        'top_k': 50,
                        'repetition_penalty': 1.05,
                        'seed': 0},
        'params': ['temperature', 'speed', 'top_p', 'top_k', 'repetition_penalty', 'seed'],
        'audio_profile': {   'clipping': 0.95,
                             'lufs': -23.0,
                             'trim_db': -40,
                             'min_silence_ms': 400,
                             'front_protect_ms': 100,
                             'end_protect_ms': 800,
                             'inter_pause_sec': 0.25,
                             'front_pad_sec': 0.0,
                             'padding_sec': 0.5,
                             'sample_rate': 24000},
        'voice_note': 'Qwen3-TTS Base clones the selected reference voice. Give reference_text (the '
                      'exact words spoken in the reference) for the closest match; without it only the '
                      'speaker timbre is used. Languages: en, zh, ja, ko, de, fr, ru, pt, es, it or '
                      'auto.',
        'ui_fields': {   'language': {   'label': 'Language',
                                         'type': 'select',
                                         'default': 'auto',
                                         'options': [   ['auto', 'Auto-detect'],
                                                        ['en', 'English'],
                                                        ['zh', 'Chinese'],
                                                        ['ja', 'Japanese'],
                                                        ['ko', 'Korean'],
                                                        ['de', 'German'],
                                                        ['fr', 'French'],
                                                        ['ru', 'Russian'],
                                                        ['pt', 'Portuguese'],
                                                        ['es', 'Spanish'],
                                                        ['it', 'Italian']]}},
        'catalog_field_overrides': {   'language': {   'values': [   'auto',
                                                                     'en',
                                                                     'zh',
                                                                     'ja',
                                                                     'ko',
                                                                     'de',
                                                                     'fr',
                                                                     'ru',
                                                                     'pt',
                                                                     'es',
                                                                     'it']}},
        'voice_extras': {'example': 'The lantern glows beside us.'}},
    'qwen3tts_base_small': {   'kind': 'synthesis_engine',
        'setup': {   'display': 'Qwen3-TTS 0.6B Base',
                     'desc': '10-language voice cloning from a short reference clip',
                     'weights_repo': 'Qwen/Qwen3-TTS-12Hz-0.6B-Base',
                     'weights_dir': 'qwen3-tts-0.6b-base',
                     'required_weight_files': [   'config.json',
                                                  'generation_config.json',
                                                  'model.safetensors',
                                                  'vocab.json',
                                                  'merges.txt',
                                                  'tokenizer_config.json',
                                                  'preprocessor_config.json',
                                                  'speech_tokenizer/model.safetensors',
                                                  'speech_tokenizer/config.json',
                                                  'speech_tokenizer/preprocessor_config.json'],
                     'weights_size': '~2.5GB checkpoint + 12Hz speech tokenizer',
                     'ref_audio': True,
                     'ref_text': True,
                     'style_tags': False,
                     'builtin_voices': False},
        'vram_gb': 4,
        'weights_gb': 2.5,
        'adapter': 'qwen3_tts',
        'qwen3_mode': 'base',
        'catalog_required_fields': ['text', 'voice'],
        'gateway_required_inputs': ['reference_audio'],
        'family': 'qwen3_tts',
        'variant': '0.6b',
        'catalog_excluded_fields': ['voice_description'],
        'text_limit': 300,
        'infer_timeout_sec': 300.0,
        'defaults': {   'temperature': 0.9,
                        'top_p': 1.0,
                        'top_k': 50,
                        'repetition_penalty': 1.05,
                        'seed': 0},
        'params': ['temperature', 'speed', 'top_p', 'top_k', 'repetition_penalty', 'seed'],
        'audio_profile': {   'clipping': 0.95,
                             'lufs': -23.0,
                             'trim_db': -40,
                             'min_silence_ms': 400,
                             'front_protect_ms': 100,
                             'end_protect_ms': 800,
                             'inter_pause_sec': 0.25,
                             'front_pad_sec': 0.0,
                             'padding_sec': 0.5,
                             'sample_rate': 24000},
        'voice_note': 'Qwen3-TTS Base clones the selected reference voice. Give reference_text (the '
                      'exact words spoken in the reference) for the closest match; without it only the '
                      'speaker timbre is used. Languages: en, zh, ja, ko, de, fr, ru, pt, es, it or '
                      'auto.',
        'ui_fields': {   'language': {   'label': 'Language',
                                         'type': 'select',
                                         'default': 'auto',
                                         'options': [   ['auto', 'Auto-detect'],
                                                        ['en', 'English'],
                                                        ['zh', 'Chinese'],
                                                        ['ja', 'Japanese'],
                                                        ['ko', 'Korean'],
                                                        ['de', 'German'],
                                                        ['fr', 'French'],
                                                        ['ru', 'Russian'],
                                                        ['pt', 'Portuguese'],
                                                        ['es', 'Spanish'],
                                                        ['it', 'Italian']]}},
        'catalog_field_overrides': {   'language': {   'values': [   'auto',
                                                                     'en',
                                                                     'zh',
                                                                     'ja',
                                                                     'ko',
                                                                     'de',
                                                                     'fr',
                                                                     'ru',
                                                                     'pt',
                                                                     'es',
                                                                     'it']}},
        'voice_extras': {'example': 'The lantern glows beside us.'}},
    'qwen3tts_custom': {   'kind': 'synthesis_engine',
        'setup': {   'display': 'Qwen3-TTS 1.7B CustomVoice',
                     'desc': 'Nine built-in voices with optional style instructions, 10 languages',
                     'weights_repo': 'Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice',
                     'weights_dir': 'qwen3-tts-1.7b-custom',
                     'required_weight_files': [   'config.json',
                                                  'generation_config.json',
                                                  'model.safetensors',
                                                  'vocab.json',
                                                  'merges.txt',
                                                  'tokenizer_config.json',
                                                  'preprocessor_config.json',
                                                  'speech_tokenizer/model.safetensors',
                                                  'speech_tokenizer/config.json',
                                                  'speech_tokenizer/preprocessor_config.json'],
                     'weights_size': '~4.5GB checkpoint + 12Hz speech tokenizer',
                     'ref_audio': False,
                     'ref_text': False,
                     'style_tags': False,
                     'builtin_voices': True},
        'vram_gb': 6,
        'weights_gb': 4.5,
        'adapter': 'qwen3_tts',
        'qwen3_mode': 'custom',
        'family': 'qwen3_tts',
        'variant': '1.7b',
        'static_voices_only': True,
        'text_limit': 300,
        'infer_timeout_sec': 300.0,
        'defaults': {   'temperature': 0.9,
                        'top_p': 1.0,
                        'top_k': 50,
                        'repetition_penalty': 1.05,
                        'seed': 0},
        'params': ['temperature', 'speed', 'top_p', 'top_k', 'repetition_penalty', 'seed'],
        'audio_profile': {   'clipping': 0.95,
                             'lufs': -23.0,
                             'trim_db': -40,
                             'min_silence_ms': 400,
                             'front_protect_ms': 100,
                             'end_protect_ms': 800,
                             'inter_pause_sec': 0.25,
                             'front_pad_sec': 0.0,
                             'padding_sec': 0.5,
                             'sample_rate': 24000},
        'voice_note': 'Qwen3-TTS CustomVoice built-in voices: vivian, serena, uncle_fu, dylan, eric, '
                      'ryan, aiden, ono_anna, sohee. Optionally describe the delivery in Voice '
                      'Description, e.g. "speak slowly and warmly". Languages: en, zh, ja, ko, de, fr, '
                      'ru, pt, es, it or auto.',
        'ui_fields': {   'language': {   'label': 'Language',
                                         'type': 'select',
                                         'default': 'auto',
                                         'options': [   ['auto', 'Auto-detect'],
                                                        ['en', 'English'],
                                                        ['zh', 'Chinese'],
                                                        ['ja', 'Japanese'],
                                                        ['ko', 'Korean'],
                                                        ['de', 'German'],
                                                        ['fr', 'French'],
                                                        ['ru', 'Russian'],
                                                        ['pt', 'Portuguese'],
                                                        ['es', 'Spanish'],
                                                        ['it', 'Italian']]},
                         'voice_description': {   'label': 'Style Instruction',
                                                  'type': 'text',
                                                  'default': '',
                                                  'placeholder': 'speak slowly and warmly'}},
        'catalog_field_overrides': {   'language': {   'values': [   'auto',
                                                                     'en',
                                                                     'zh',
                                                                     'ja',
                                                                     'ko',
                                                                     'de',
                                                                     'fr',
                                                                     'ru',
                                                                     'pt',
                                                                     'es',
                                                                     'it']}},
        'static_voices': [   'vivian',
                             'serena',
                             'uncle_fu',
                             'dylan',
                             'eric',
                             'ryan',
                             'aiden',
                             'ono_anna',
                             'sohee'],
        'voice_extras': {'default_voice': 'vivian', 'example': 'The lantern glows beside us.'}},
    'qwen3tts_custom_small': {   'kind': 'synthesis_engine',
        'setup': {   'display': 'Qwen3-TTS 0.6B CustomVoice',
                     'desc': 'Nine built-in voices, 10 languages; style instructions require the 1.7B variant',
                     'weights_repo': 'Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice',
                     'weights_dir': 'qwen3-tts-0.6b-custom',
                     'required_weight_files': [   'config.json',
                                                  'generation_config.json',
                                                  'model.safetensors',
                                                  'vocab.json',
                                                  'merges.txt',
                                                  'tokenizer_config.json',
                                                  'preprocessor_config.json',
                                                  'speech_tokenizer/model.safetensors',
                                                  'speech_tokenizer/config.json',
                                                  'speech_tokenizer/preprocessor_config.json'],
                     'weights_size': '~2.5GB checkpoint + 12Hz speech tokenizer',
                     'ref_audio': False,
                     'ref_text': False,
                     'style_tags': False,
                     'builtin_voices': True},
        'vram_gb': 4,
        'weights_gb': 2.5,
        'adapter': 'qwen3_tts',
        'qwen3_mode': 'custom',
        'family': 'qwen3_tts',
        'variant': '0.6b',
        'catalog_excluded_fields': ['voice_description'],
        'static_voices_only': True,
        'text_limit': 300,
        'infer_timeout_sec': 300.0,
        'defaults': {   'temperature': 0.9,
                        'top_p': 1.0,
                        'top_k': 50,
                        'repetition_penalty': 1.05,
                        'seed': 0},
        'params': ['temperature', 'speed', 'top_p', 'top_k', 'repetition_penalty', 'seed'],
        'audio_profile': {   'clipping': 0.95,
                             'lufs': -23.0,
                             'trim_db': -40,
                             'min_silence_ms': 400,
                             'front_protect_ms': 100,
                             'end_protect_ms': 800,
                             'inter_pause_sec': 0.25,
                             'front_pad_sec': 0.0,
                             'padding_sec': 0.5,
                             'sample_rate': 24000},
        'voice_note': 'Choose a built-in voice: vivian, serena, uncle_fu, dylan, eric, ryan, aiden, '
                      'ono_anna or sohee. Style instructions require 1.7B CustomVoice. '
                      'Languages: en, zh, ja, ko, de, fr, ru, pt, es, it or auto.',
        'ui_fields': {   'language': {   'label': 'Language',
                                         'type': 'select',
                                         'default': 'auto',
                                         'options': [   ['auto', 'Auto-detect'],
                                                        ['en', 'English'],
                                                        ['zh', 'Chinese'],
                                                        ['ja', 'Japanese'],
                                                        ['ko', 'Korean'],
                                                        ['de', 'German'],
                                                        ['fr', 'French'],
                                                        ['ru', 'Russian'],
                                                        ['pt', 'Portuguese'],
                                                        ['es', 'Spanish'],
                                                        ['it', 'Italian']]}},
        'catalog_field_overrides': {   'language': {   'values': [   'auto',
                                                                     'en',
                                                                     'zh',
                                                                     'ja',
                                                                     'ko',
                                                                     'de',
                                                                     'fr',
                                                                     'ru',
                                                                     'pt',
                                                                     'es',
                                                                     'it']}},
        'static_voices': [   'vivian',
                             'serena',
                             'uncle_fu',
                             'dylan',
                             'eric',
                             'ryan',
                             'aiden',
                             'ono_anna',
                             'sohee'],
        'voice_extras': {'default_voice': 'vivian', 'example': 'The lantern glows beside us.'}},
    'qwen3tts_design': {   'kind': 'synthesis_engine',
        'setup': {   'display': 'Qwen3-TTS 1.7B VoiceDesign',
                     'desc': 'Design a new voice from a text description, 10 languages',
                     'weights_repo': 'Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign',
                     'weights_dir': 'qwen3-tts-1.7b-design',
                     'required_weight_files': [   'config.json',
                                                  'generation_config.json',
                                                  'model.safetensors',
                                                  'vocab.json',
                                                  'merges.txt',
                                                  'tokenizer_config.json',
                                                  'preprocessor_config.json',
                                                  'speech_tokenizer/model.safetensors',
                                                  'speech_tokenizer/config.json',
                                                  'speech_tokenizer/preprocessor_config.json'],
                     'weights_size': '~4.5GB checkpoint + 12Hz speech tokenizer',
                     'ref_audio': False,
                     'ref_text': False,
                     'style_tags': False,
                     'builtin_voices': False},
        'vram_gb': 6,
        'weights_gb': 4.5,
        'adapter': 'qwen3_tts',
        'qwen3_mode': 'design',
        'family': 'qwen3_tts',
        'variant': '1.7b',
        'text_limit': 300,
        'infer_timeout_sec': 300.0,
        'defaults': {   'temperature': 0.9,
                        'top_p': 1.0,
                        'top_k': 50,
                        'repetition_penalty': 1.05,
                        'seed': 0},
        'params': ['temperature', 'speed', 'top_p', 'top_k', 'repetition_penalty', 'seed'],
        'audio_profile': {   'clipping': 0.95,
                             'lufs': -23.0,
                             'trim_db': -40,
                             'min_silence_ms': 400,
                             'front_protect_ms': 100,
                             'end_protect_ms': 800,
                             'inter_pause_sec': 0.25,
                             'front_pad_sec': 0.0,
                             'padding_sec': 0.5,
                             'sample_rate': 24000},
        'voice_note': 'Qwen3-TTS VoiceDesign creates a voice from Voice Description, e.g. "a calm '
                      'older woman with a low, gentle voice". The description is required. Languages: '
                      'en, zh, ja, ko, de, fr, ru, pt, es, it or auto.',
        'ui_fields': {   'language': {   'label': 'Language',
                                         'type': 'select',
                                         'default': 'auto',
                                         'options': [   ['auto', 'Auto-detect'],
                                                        ['en', 'English'],
                                                        ['zh', 'Chinese'],
                                                        ['ja', 'Japanese'],
                                                        ['ko', 'Korean'],
                                                        ['de', 'German'],
                                                        ['fr', 'French'],
                                                        ['ru', 'Russian'],
                                                        ['pt', 'Portuguese'],
                                                        ['es', 'Spanish'],
                                                        ['it', 'Italian']]},
                         'voice_description': {   'label': 'Voice Description',
                                                  'type': 'text',
                                                  'default': '',
                                                  'placeholder': 'a calm older woman with a low, '
                                                                 'gentle voice'}},
        'catalog_field_overrides': {   'language': {   'values': [   'auto',
                                                                     'en',
                                                                     'zh',
                                                                     'ja',
                                                                     'ko',
                                                                     'de',
                                                                     'fr',
                                                                     'ru',
                                                                     'pt',
                                                                     'es',
                                                                     'it']}},
        'voice_extras': {'example': 'The lantern glows beside us.'},
        'catalog_required_fields': ['text', 'voice_description'],
        'gateway_required_inputs': ['voice_description']},
    'speecht5': {
        'kind': 'synthesis_engine',
        'setup': {
            'display': 'SpeechT5',
            'desc': 'Microsoft HF-native, multi-speaker, lightweight',
            'weights_repo': 'microsoft/speecht5_tts',
            'weights_dir': 'speecht5',
            'weights_size': '~250MB',
            'ref_audio': False,
            'ref_text': False,
            'style_tags': False,
            'builtin_voices': True,
        },
        'vram_gb': 1,
        'text_limit': 250,
        'infer_timeout_sec': 120.0,
        'defaults': {},
        'params': ['speed'],
        'audio_profile': {
            'clipping': 0.95,
            'lufs': -23.0,
            'trim_db': -35,
            'min_silence_ms': 400,
            'front_protect_ms': 100,
            'end_protect_ms': 800,
            'inter_pause_sec': 0.25,
            'front_pad_sec': 0.0,
            'padding_sec': 0.5,
            'sample_rate': 16000,
        },
        'voice_note': (
            'Built-in speakers: female_1, male_1, female_2, male_2, female_3, male_3, '
            'neutral. Based on CMU-Arctic xvector embeddings. Output is 16kHz.'
        ),
        'static_voices': ['female_1', 'male_1', 'female_2', 'male_2', 'female_3', 'male_3', 'neutral'],
        'sentinel_files': [
            'config.json',
            'preprocessor_config.json',
            'pytorch_model.bin',
            'spm_char.model',
            'tokenizer_config.json',
            'special_tokens_map.json',
        ],
        'additional_files': [
            'speecht5-hifigan/config.json',
            'speecht5-hifigan/pytorch_model.bin',
            'speecht5-xvectors/speakers.npy',
        ],
    },
    'parler': {
        'kind': 'synthesis_engine',
        'setup': {
            'display': 'Parler-TTS',
            'desc': 'Describe the voice in text — style-prompted TTS',
            'weights_repo': 'parler-tts/parler-tts-mini-v1.1',
            'weights_dir': 'parler-tts',
            'required_weight_files': ['model.safetensors', 'config.json', 'tokenizer.json'],
            'extra_weights_dirs': ['parler-desc-tokenizer'],
            'weights_size': '~3.6GB + tokenizer',
            'ref_audio': False,
            'ref_text': False,
            'style_tags': False,
            'builtin_voices': True,
        },
        'vram_gb': 2,
        'text_limit': 300,
        'infer_timeout_sec': 90.0,
        'defaults': {'temperature': 1.0},
        'params': ['temperature', 'speed'],
        'audio_profile': {
            'clipping': 0.95,
            'lufs': -23.0,
            'trim_db': -35,
            'min_silence_ms': 400,
            'front_protect_ms': 100,
            'end_protect_ms': 800,
            'inter_pause_sec': 0.25,
            'front_pad_sec': 0.0,
            'padding_sec': 0.5,
            'sample_rate': 44100,
        },
        'explicit_precision': True,
        'voice_note': (
            "Describe the voice in natural language! The 'voice' field is a text description "
            "like 'A warm female voice, clear and close up, moderate speed'. Use speaker "
            'names (Jon, Laura, etc.) for consistent voices. Punctuation controls pacing.'
        ),
        'static_voices': [
            'A warm female voice, clear and close up, moderate speed',
            'A deep male voice, slightly slow, very clear recording',
            "Jon's voice is monotone yet slightly fast, very close recording",
            "Laura's voice is expressive and animated, moderate speed, high quality",
        ],
        'additional_files': [
            'parler-tts/tokenizer_config.json',
            'parler-tts/special_tokens_map.json',
            'parler-tts/generation_config.json',
            'parler-desc-tokenizer/config.json',
            'parler-desc-tokenizer/spiece.model',
            'parler-desc-tokenizer/tokenizer_config.json',
            'parler-desc-tokenizer/special_tokens_map.json',
        ],
        'ui_fields': {
            'voice_description': {
                'label': 'Voice Description',
                'type': 'text',
                'default': '',
                'placeholder': 'Describe speaker, recording quality, pace, tone...',
            },
        },
        'catalog_field_overrides': {
            'voice_description': {
                'label': 'Voice description',
                'placeholder': 'Describe speaker, recording quality, pace and tone',
            },
        },
    },
    'outetts': {
        'kind': 'synthesis_engine',
        'setup': {
            'display': 'OuteTTS 1.0 0.6B',
            'desc': '14-language TTS with one bundled voice and reusable cloning profiles',
            'weights_repo': 'OuteAI/OuteTTS-1.0-0.6B',
            'weights_dir': 'outetts-1.0-0.6b',
            'required_weight_files': ['config.json', 'model.safetensors', 'tokenizer.json'],
            'extra_weights_dirs': ['outetts-dac'],
            'weights_size': '~1.22GB model + pinned 24kHz DAC',
            'ref_audio': True,
            'ref_text': True,
            'style_tags': False,
            'builtin_voices': True,
        },
        'vram_gb': 3,
        'text_limit': 250,
        'infer_timeout_sec': 180.0,
        'defaults': {'temperature': 0.4, 'repetition_penalty': 1.1, 'top_p': 0.9, 'top_k': 40, 'seed': 0},
        'params': ['temperature', 'speed', 'repetition_penalty', 'top_p', 'top_k', 'seed'],
        'audio_profile': {
            'clipping': 0.95,
            'lufs': -23.0,
            'trim_db': -35,
            'min_silence_ms': 400,
            'front_protect_ms': 100,
            'end_protect_ms': 800,
            'inter_pause_sec': 0.25,
            'front_pad_sec': 0.0,
            'padding_sec': 0.5,
            'sample_rate': 44100,
        },
        'explicit_precision': True,
        'voice_note': (
            'OuteTTS 1.0 supports 14 languages and one bundled voice: EN-FEMALE-1-NEUTRAL. '
            "For deterministic cloning, set 'voice' to a WAV file from the Voices tab and "
            "provide its exact 'reference_text'; use a clean clip no longer than 15 seconds. "
            'Generation is bounded to the local 0.6B HF model.'
        ),
        'static_voices': ['EN-FEMALE-1-NEUTRAL'],
        'additional_files': ['outetts-dac/weights_24khz_1.5kbps_v1.0.pth'],
    },
    'vits': {
        'kind': 'synthesis_engine',
        'setup': {
            'display': 'VITS',
            'desc': 'Fast lightweight single-speaker (Coqui, no GPU needed)',
            'weights_repo': None,
            'weights_dir': None,
            'weights_size': '~150MB',
            'ref_audio': False,
            'ref_text': False,
            'style_tags': False,
            'builtin_voices': False,
        },
        'vram_gb': 0,
        'text_limit': 250,
        'infer_timeout_sec': 60.0,
        'defaults': {},
        'params': ['speed'],
        'audio_profile': {
            'clipping': 0.95,
            'lufs': -23.0,
            'trim_db': -35,
            'min_silence_ms': 400,
            'front_protect_ms': 100,
            'end_protect_ms': 800,
            'inter_pause_sec': 0.25,
            'front_pad_sec': 0.0,
            'padding_sec': 0.5,
            'sample_rate': 22050,
        },
        'voice_note': (
            'Fast single-speaker English (LJSpeech). No voice cloning — lightweight and '
            'quick. AR must install and verify its local Coqui checkpoint before use.'
        ),
        'additional_files': [
            'coqui/tts/tts_models--en--ljspeech--vits/config.json',
            'coqui/tts/tts_models--en--ljspeech--vits/model_file.pth',
        ],
    },
    'edge': {
        'kind': 'synthesis_engine',
        'setup': {
            'display': 'Edge TTS',
            'desc': 'Microsoft neural voices — cloud, 300+ live-catalog voices, no GPU',
            'weights_repo': None,
            'weights_dir': None,
            'weights_size': 'none',
            'ref_audio': False,
            'ref_text': False,
            'style_tags': False,
            'builtin_voices': True,
        },
        'vram_gb': 0,
        'text_limit': 3000,
        'infer_timeout_sec': 120.0,
        'defaults': {'pitch': 0, 'volume': 0},
        'params': ['speed', 'pitch', 'volume'],
        'audio_profile': {
            'clipping': 0.95,
            'lufs': -23.0,
            'trim_db': -35,
            'min_silence_ms': 400,
            'front_protect_ms': 100,
            'end_protect_ms': 800,
            'inter_pause_sec': 0.2,
            'front_pad_sec': 0.0,
            'padding_sec': 0.5,
            'sample_rate': 24000,
        },
        'network_backed': True,
        'voice_note': (
            'Microsoft Edge neural voices (cloud, requires internet). The API returns the '
            'current live catalog (300+ voices at last verification) with a static fallback. '
            "Format: 'en-US-JennyNeural'. No GPU or model download needed."
        ),
        'static_voices': [
            'en-US-JennyNeural',
            'en-US-GuyNeural',
            'en-US-AriaNeural',
            'en-US-DavisNeural',
            'en-US-SaraNeural',
            'en-US-AndrewNeural',
            'en-GB-SoniaNeural',
            'en-GB-RyanNeural',
            'en-AU-NatashaNeural',
            'en-AU-WilliamNeural',
            'fr-FR-DeniseNeural',
            'fr-FR-HenriNeural',
            'de-DE-KatjaNeural',
            'de-DE-ConradNeural',
            'es-ES-ElviraNeural',
            'es-ES-AlvaroNeural',
            'ja-JP-NanamiNeural',
            'ja-JP-KeitaNeural',
            'zh-CN-XiaoxiaoNeural',
            'zh-CN-YunxiNeural',
            'ko-KR-SunHiNeural',
            'ko-KR-InJoonNeural',
            'pt-BR-FranciscaNeural',
            'it-IT-ElsaNeural',
        ],
    },
    'voxtral': {
        'kind': 'synthesis_engine',
        'setup': {
            'display': 'Voxtral 4B TTS',
            'desc': 'Mistral 4B TTS, 9 languages, voice cloning + 20 preset voices',
            'weights_repo': 'mistralai/Voxtral-4B-TTS-2603',
            'weights_dir': 'voxtral-4b-tts',
            'required_weight_files': [
                'consolidated.safetensors',
                'params.json',
                'tekken.json',
                'voice_embedding/casual_male.pt',
            ],
            'weights_size': '~8.03GB selected checkpoint and preset embeddings',
            'ref_audio': True,
            'ref_text': False,
            'style_tags': False,
            'builtin_voices': True,
        },
        'vram_gb': 20,
        # Managed worker-tree RSS high-water upper sum +15%, rounded up.
        # This includes sequential startup helpers; sampled PSS is lower.
        'host_ram_gb': 25,
        'text_limit': 600,
        'infer_timeout_sec': 300.0,
        'defaults': {'cfg_alpha': 1.2, 'seed': 42},
        'params': ['speed', 'cfg_alpha', 'seed'],
        'audio_profile': {
            'clipping': 0.95,
            'lufs': -23.0,
            'trim_db': -35,
            'min_silence_ms': 400,
            'front_protect_ms': 100,
            'end_protect_ms': 800,
            'inter_pause_sec': 0.25,
            'front_pad_sec': 0.0,
            'padding_sec': 0.5,
            'sample_rate': 24000,
        },
        'install_timeout_sec': 14400,
        'explicit_precision': True,
        'voice_extras': {'default_voice': 'casual_male', 'example': 'The lantern glows beside us.'},
        'voice_note': (
            "Mistral Voxtral 4B TTS — set 'voice' to a preset name (e.g. 'casual_male') or to "
            'a WAV file from the Voices tab for cloning. Language is auto-detected from text '
            '(en, fr, es, de, it, pt, nl, ar, hi). 24kHz, runs on vLLM. CC BY-NC license: '
            'non-commercial use only.'
        ),
        'static_voices': [
            'casual_male',
            'casual_female',
            'cheerful_female',
            'neutral_male',
            'neutral_female',
            'ar_male',
            'de_male',
            'de_female',
            'es_male',
            'es_female',
            'fr_male',
            'fr_female',
            'hi_male',
            'hi_female',
            'it_male',
            'it_female',
            'nl_male',
            'nl_female',
            'pt_male',
            'pt_female',
        ],
    },
    'voxcpm2': {
        'kind': 'synthesis_engine',
        'setup': {
            'display': 'VoxCPM2',
            'desc': 'OpenBMB diffusion-AR TTS, 30 languages, 48kHz, voice cloning + voice design',
            'weights_repo': 'openbmb/VoxCPM2',
            'weights_dir': 'voxcpm2',
            'required_weight_files': ['config.json', 'model.safetensors', 'audiovae.pth', 'tokenizer.json'],
            'weights_size': '~4.96GB selected checkpoint',
            'ref_audio': True,
            'ref_text': True,
            'style_tags': True,
            'builtin_voices': False,
        },
        'vram_gb': 8,
        'text_limit': 400,
        'infer_timeout_sec': 300.0,
        'defaults': {'cfg_scale': 2.0, 'nfe_step': 10},
        'params': ['speed', 'cfg_scale', 'nfe_step'],
        'audio_profile': {
            'clipping': 0.95,
            'lufs': -23.0,
            'trim_db': -35,
            'min_silence_ms': 400,
            'front_protect_ms': 100,
            'end_protect_ms': 800,
            'inter_pause_sec': 0.25,
            'front_pad_sec': 0.0,
            'padding_sec': 0.5,
            'sample_rate': 48000,
        },
        'install_timeout_sec': 14400,
        'voice_extras': {'example': '(A warm, calm adult voice)The lantern glows beside us.'},
        'voice_note': (
            "OpenBMB VoxCPM2 — voice cloning from reference audio (set 'voice' to a WAV from "
            "the Voices tab; add 'reference_text' for ultimate cloning fidelity), or voice "
            "design by prepending a parenthesized description to your text, e.g. '(young "
            "woman, gentle)Hello there.'. 30 languages auto-detected. 48kHz output."
        ),
    },
    'breeze': {   'kind': 'synthesis_engine',
        'setup': {   'display': 'Breeze TTS 2',
                     'desc': '3B English/Taiwanese-Mandarin speech: cloning, voice design and inline '
                             'events',
                     'weights_repo': 'BreezeBlue/breeze-tts-2',
                     'weights_dir': 'breeze-tts-2',
                     'required_weight_files': [   'config.json',
                                                  'generation_config.json',
                                                  'model.safetensors.index.json',
                                                  'model-00001-of-00002.safetensors',
                                                  'model-00002-of-00002.safetensors',
                                                  'tokenizer.json',
                                                  'tokenizer_config.json',
                                                  'special_tokens_map.json',
                                                  'audio_tokenizer/config.json',
                                                  'audio_tokenizer/model.safetensors',
                                                  'audio_tokenizer/preprocessor_config.json'],
                     'weights_size': '~7.7GB checkpoint + 12Hz audio tokenizer',
                     'ref_audio': True,
                     'ref_text': True,
                     'style_tags': True,
                     'builtin_voices': False},
        'vram_gb': 9,
        'weights_gb': 7.7,
        'adapter': 'breeze',
        'parts': {'model': {'vram_gb': 8.0}, 'codec': {'vram_gb': 1.0, 'cpu_ok': True}},
        'requires_gpu': True,
        'min_compute_capability': 8.0,
        'text_limit': 300,
        'infer_timeout_sec': 600.0,
        'defaults': {'temperature': 0.9, 'top_p': 1.0, 'top_k': 50, 'cfg_scale': 1.0, 'seed': 0},
        'params': ['temperature', 'speed', 'top_p', 'top_k', 'cfg_scale', 'seed'],
        'audio_profile': {   'clipping': 0.95,
                             'lufs': -23.0,
                             'trim_db': -40,
                             'min_silence_ms': 400,
                             'front_protect_ms': 100,
                             'end_protect_ms': 800,
                             'inter_pause_sec': 0.25,
                             'front_pad_sec': 0.0,
                             'padding_sec': 0.5,
                             'sample_rate': 24000},
        'voice_extras': {'example': '今天天氣真好 (laugh) let us go outside.'},
        'subtitle_strip_patterns': [
            r'(?i:\((?:laugh|cough|clears throat|sigh)\))',
            r'\[(?:笑|咳嗽|清嗓子|叹气|嘆氣)\]',
        ],
        'voice_note': 'Breeze TTS 2 speaks English and Taiwanese Mandarin, including mixed sentences. '
                      'Without a reference it uses a default voice, optionally shaped by Voice '
                      'Description. To clone, choose a reference voice and give reference_text (the '
                      'exact words spoken in it). Inline events such as (laugh) are supported.',
        'ui_fields': {   'voice_description': {   'label': 'Voice Description',
                                                  'type': 'text',
                                                  'default': '',
                                                  'placeholder': 'a young woman speaking brightly and '
                                                                 'quickly'}}},
    'chatterbox_mtl': {
        'kind': 'synthesis_engine',
        'setup': {
            'display': 'Chatterbox Multilingual',
            'desc': '23-language zero-shot voice cloning with emotion control',
            'weights_repo': 'ResembleAI/chatterbox',
            'weights_dir': 'chatterbox-multilingual',
            'required_weight_files': [
                've.pt', 't3_mtl23ls_v2.safetensors', 's3gen.pt',
                'grapheme_mtl_merged_expanded_v1.json', 'conds.pt', 'Cangjie5_TC.json',
            ],
            'weights_size': '~3.2GB multilingual checkpoint',
            'ref_audio': True,
            'ref_text': False,
            'style_tags': False,
            'builtin_voices': False,
        },
        'vram_gb': 5,
        'weights_gb': 3.2,
        'adapter': 'chatterbox_multilingual',
        'text_limit': 250,
        'infer_timeout_sec': 600.0,
        'defaults': {'temperature': 0.8, 'repetition_penalty': 2.0, 'exaggeration': 0.5, 'cfg_weight': 0.5},
        'params': ['temperature', 'speed', 'repetition_penalty', 'exaggeration', 'cfg_weight'],
        'audio_profile': {
            'clipping': 0.95,
            'lufs': -23.0,
            'trim_db': -35,
            'min_silence_ms': 400,
            'front_protect_ms': 100,
            'end_protect_ms': 800,
            'inter_pause_sec': 0.25,
            'front_pad_sec': 0.0,
            'padding_sec': 0.5,
            'sample_rate': 24000,
        },
        'voice_extras': {'example': 'Bonjour, comment allez-vous aujourd\'hui ?'},
        'voice_note': (
            'Chatterbox Multilingual clones a voice from reference audio in 23 languages: ar, da, de, el, '
            'en, es, fi, fr, he, hi, it, ja, ko, ms, nl, no, pl, pt, ru, sv, sw, tr, zh. Set language to '
            'match the text. Without a reference it uses its built-in voice. A reference in the same '
            'language as the text gives the most natural accent.'
        ),
        'ui_fields': {
            'language': {
                'label': 'Language',
                'type': 'select',
                'default': 'en',
                'options': [
                    ['ar', 'Arabic'], ['da', 'Danish'], ['de', 'German'], ['el', 'Greek'],
                    ['en', 'English'], ['es', 'Spanish'], ['fi', 'Finnish'], ['fr', 'French'],
                    ['he', 'Hebrew'], ['hi', 'Hindi'], ['it', 'Italian'], ['ja', 'Japanese'],
                    ['ko', 'Korean'], ['ms', 'Malay'], ['nl', 'Dutch'], ['no', 'Norwegian'],
                    ['pl', 'Polish'], ['pt', 'Portuguese'], ['ru', 'Russian'], ['sv', 'Swedish'],
                    ['sw', 'Swahili'], ['tr', 'Turkish'], ['zh', 'Chinese'],
                ],
            },
        },
        'catalog_field_overrides': {
            'language': {
                'values': [
                    'ar', 'da', 'de', 'el', 'en', 'es', 'fi', 'fr', 'he', 'hi', 'it', 'ja',
                    'ko', 'ms', 'nl', 'no', 'pl', 'pt', 'ru', 'sv', 'sw', 'tr', 'zh',
                ],
            },
            'temperature': {'exclusive_minimum': 0.0},
        },
    },
    'chatterbox_turbo': {
        'kind': 'synthesis_engine',
        'setup': {
            'display': 'Chatterbox Turbo',
            'desc': 'Fast English voice cloning with inline [laugh]/[cough] tags',
            'weights_repo': 'ResembleAI/chatterbox-turbo',
            'weights_dir': 'chatterbox-turbo',
            'required_weight_files': [
                've.safetensors', 't3_turbo_v1.safetensors', 's3gen_meanflow.safetensors',
                'conds.pt', 'vocab.json', 'merges.txt', 'tokenizer_config.json',
            ],
            'weights_size': '~3.0GB turbo checkpoint',
            'ref_audio': True,
            'ref_text': False,
            'style_tags': True,
            'builtin_voices': False,
        },
        'vram_gb': 4,
        'weights_gb': 3.0,
        'adapter': 'chatterbox_turbo',
        'text_limit': 300,
        'infer_timeout_sec': 300.0,
        'defaults': {'temperature': 0.8, 'repetition_penalty': 1.2, 'top_p': 0.95},
        'catalog_field_overrides': {'temperature': {'exclusive_minimum': 0.0}},
        'params': ['temperature', 'speed', 'repetition_penalty', 'top_p', 'top_k'],
        'audio_profile': {
            'clipping': 0.95,
            'lufs': -23.0,
            'trim_db': -35,
            'min_silence_ms': 400,
            'front_protect_ms': 100,
            'end_protect_ms': 800,
            'inter_pause_sec': 0.25,
            'front_pad_sec': 0.0,
            'padding_sec': 0.5,
            'sample_rate': 24000,
        },
        'voice_extras': {'example': 'That was close [laugh] — let us try again.'},
        'subtitle_strip_patterns': [
            r'\[(?:advertisement|angry|chuckle|clear throat|cough|crying|dramatic|fear|gasp|groan|happy'
            r'|laugh|narration|sarcastic|shush|sigh|sniff|surprised|whispering)\]',
        ],
        'voice_note': (
            'Chatterbox Turbo is the fast English model. It clones from reference audio (or uses its '
            'built-in voice) and understands inline paralinguistic tags such as [laugh], [chuckle], '
            '[cough] and [sigh]. CFG and exaggeration are not used by Turbo.'
        ),
    },
    'csm': {
        'kind': 'synthesis_engine',
        'setup': {
            'display': 'Sesame CSM-1B',
            'desc': 'Conversational speech model, natural in dialogue, multi-speaker via context',
            'weights_repo': 'sesame/csm-1b',
            'weights_dir': 'csm-1b',
            'required_weight_files': [
                'config.json',
                'transformers.safetensors.index.json',
                'transformers-00001-of-00002.safetensors',
                'transformers-00002-of-00002.safetensors',
                'preprocessor_config.json',
                'tokenizer.json',
            ],
            'weights_size': '~7.15GB selected Transformers checkpoint',
            'ref_audio': True,
            'ref_text': True,
            'style_tags': False,
            'builtin_voices': True,
        },
        'vram_gb': 5,
        'text_limit': 300,
        'infer_timeout_sec': 300.0,
        'defaults': {'temperature': 0.9, 'top_p': 0.95, 'top_k': 50, 'seed': 42},
        'params': ['speed', 'temperature', 'top_p', 'top_k', 'seed'],
        'audio_profile': {
            'clipping': 0.95,
            'lufs': -23.0,
            'trim_db': -35,
            'min_silence_ms': 400,
            'front_protect_ms': 100,
            'end_protect_ms': 800,
            'inter_pause_sec': 0.25,
            'front_pad_sec': 0.0,
            'padding_sec': 0.5,
            'sample_rate': 24000,
        },
        'explicit_precision': True,
        'voice_extras': {'default_voice': 'speaker_0', 'example': 'The lantern glows beside us.'},
        'voice_note': (
            'Sesame CSM-1B — conversational speech model. speaker_0 through speaker_3 are '
            'role IDs, not guaranteed fixed voice identities. It sounds best with context: '
            "set 'voice' to a reference WAV and provide its exact 'reference_text'. English "
            'is the supported language.'
        ),
        'static_voices': ['speaker_0', 'speaker_1', 'speaker_2', 'speaker_3'],
    },
    'orpheus': {
        'kind': 'synthesis_engine',
        'setup': {
            'display': 'Orpheus 3B',
            'desc': 'Llama-based expressive English TTS with 8 preset voices and inline emotion tags',
            'weights_repo': 'unsloth/orpheus-3b-0.1-ft',
            'weights_dir': 'orpheus-3b',
            'extra_weights_dirs': ['snac-24khz'],
            'required_weight_files': [
                'config.json',
                'model.safetensors.index.json',
                'model-00001-of-00002.safetensors',
                'model-00002-of-00002.safetensors',
                'tokenizer.json',
            ],
            'weights_size': '~6.72GB selected FP16 checkpoint + SNAC decoder',
            'ref_audio': False,
            'ref_text': False,
            'style_tags': True,
            'builtin_voices': True,
        },
        'vram_gb': 8,
        'text_limit': 200,
        'infer_timeout_sec': 300.0,
        'defaults': {'temperature': 0.6, 'top_p': 0.95, 'repetition_penalty': 1.1, 'seed': 42},
        'params': ['speed', 'temperature', 'top_p', 'repetition_penalty', 'seed'],
        'audio_profile': {
            'clipping': 0.95,
            'lufs': -23.0,
            'trim_db': -35,
            'min_silence_ms': 400,
            'front_protect_ms': 100,
            'end_protect_ms': 800,
            'inter_pause_sec': 0.25,
            'front_pad_sec': 0.0,
            'padding_sec': 0.5,
            'sample_rate': 24000,
        },
        'install_timeout_sec': 14400,
        'explicit_precision': True,
        'voice_extras': {'default_voice': 'tara', 'example': 'The lantern glows beside us. <chuckle>'},
        'voice_note': (
            'Orpheus 3B English finetune — built-in voices: tara, leah, jess, leo, dan, mia, '
            'zac, zoe. Inline non-spoken emotion controls: <laugh>, <sigh>, <chuckle>, '
            '<cough>, <sniffle>, <groan>, <yawn>, <gasp>. Use repetition_penalty >= 1.1 for '
            'stable speech.'
        ),
        'static_voices': ['tara', 'leah', 'jess', 'leo', 'dan', 'mia', 'zac', 'zoe'],
        'additional_files': ['snac-24khz/config.json', 'snac-24khz/pytorch_model.bin'],
    },
}

TTS_ENGINES['lux'] = {
    'kind': SYNTHESIS_ENGINE,
    'adapter': 'lux',
    'setup': {
        'display': 'LuxTTS',
        'desc': 'Lightweight English voice cloning, with GPU or CPU inference',
        'weights_repo': 'YatharthS/LuxTTS', 'weights_dir': 'lux',
        'required_weight_files': ['config.json', 'tokens.txt', 'model.pt', 'text_encoder.onnx',
                                  'fm_decoder.onnx', 'vocoder/config.yaml', 'vocoder/vocos.bin'],
        'weights_size': '~1.05 GB including GPU and CPU checkpoints',
        'ref_audio': True, 'ref_text': True, 'style_tags': False, 'builtin_voices': False,
    },
    'vram_gb': 1.25, 'weights_gb': 1.05, 'cpu_fallback': True,
    'parts': {'model': {'vram_gb': 1.0, 'cpu_ok': True},
              'vocoder': {'vram_gb': 0.25, 'cpu_ok': True}},
    'text_limit': 300, 'infer_timeout_sec': 300.0,
    'defaults': {'nfe_step': 4, 'cfg_scale': 3.0, 't_shift': 0.5, 'seed': 0},
    'params': ['nfe_step', 'cfg_scale', 't_shift', 'speed', 'seed'],
    'audio_profile': {**DEFAULT_AUDIO_PROFILE, 'sample_rate': 48000},
    'catalog_required_fields': ['text', 'voice', 'reference_text'],
    'gateway_required_inputs': ['reference_audio', 'reference_text'],
    'voice_note': 'Upload a short reference voice (up to 12 seconds) and supply its exact transcript. '
                  'English is qualified. AR reuses one reference encoding across chunks. '
                  'Four flow steps is the tested default; GPU and CPU inference use different runtimes.',
}

for _tada_id, _tada_languages, _tada_model_gb in [
    ('tada', [('en', 'English')], 3.8),
    ('tada3b', [('en', 'English'), ('zh', 'Chinese'), ('ar', 'Arabic'), ('de', 'German'),
                ('es', 'Spanish'), ('fr', 'French'), ('it', 'Italian'), ('ja', 'Japanese'),
                ('pl', 'Polish'), ('pt', 'Portuguese')], 9.0),
]:
    TTS_ENGINES[_tada_id] = {
        'kind': SYNTHESIS_ENGINE, 'adapter': 'tada', 'family': 'tada', 'variant': _tada_id,
        'setup': {
            'display': 'TADA 1B' if _tada_id == 'tada' else 'TADA 3B Multilingual',
            'desc': 'Voice cloning with a matching reference transcript',
            'weights_repo': 'HumeAI/tada-1b' if _tada_id == 'tada' else 'HumeAI/tada-3b-ml',
            'weights_dir': 'tada-model',
            'required_weight_files': ['config.json', 'generation_config.json'] + (
                ['model.safetensors'] if _tada_id == 'tada' else
                ['model.safetensors.index.json', 'model-00001-of-00002.safetensors', 'model-00002-of-00002.safetensors']),
            'weights_size': '~6.1 GB with codec' if _tada_id == 'tada' else '~19.1 GB with codec and language aligners',
            'ref_audio': True, 'ref_text': True, 'style_tags': False, 'builtin_voices': False,
        },
        'additional_files': [
            'tada-codec/' + folder + '/' + name
            for folder in ['encoder', 'decoder', 'aligner'] + (
                [] if _tada_id == 'tada' else ['aligner-' + ('ch' if code == 'zh' else code)
                                             for code, _label in _tada_languages if code != 'en'])
            for name in ['config.json', 'model.safetensors']
        ] + ['tada-tokenizer/' + name for name in ['tokenizer.json', 'tokenizer_config.json', 'special_tokens_map.json']]
          + ['tada-aligner-base/config.json'],
        'vram_gb': _tada_model_gb + 4.4, 'weights_gb': 6.1 if _tada_id == 'tada' else 19.1,
        'parts': {'model': {'vram_gb': _tada_model_gb},
                  'encoder': {'vram_gb': 3.4, 'cpu_ok': True},
                  'decoder': {'vram_gb': 1.0, 'cpu_ok': True}},
        'requires_gpu': True, 'min_compute_capability': 8.0,
        'text_limit': 300, 'infer_timeout_sec': 600.0,
        'defaults': {'temperature': 0.6, 'top_p': 0.9, 'top_k': 0, 'repetition_penalty': 1.1,
                     'cfg_scale': 1.6, 'nfe_step': 10, 'language': 'en', 'seed': 0},
        'params': ['temperature', 'top_p', 'top_k', 'repetition_penalty', 'cfg_scale', 'nfe_step', 'language', 'speed', 'seed'],
        'audio_profile': {**DEFAULT_AUDIO_PROFILE, 'sample_rate': 24000},
        'catalog_required_fields': ['text', 'voice', 'reference_text'],
        'gateway_required_inputs': ['reference_audio', 'reference_text'],
        'ui_fields': {'language': {'label': 'Language', 'type': 'select', 'default': 'en',
                                   'options': [[code, label] for code, label in _tada_languages]}},
        'catalog_field_overrides': {'language': {'values': [code for code, _label in _tada_languages]}},
        'voice_note': 'Choose a reference voice of 12 seconds or less and enter its exact transcript. '
                      'Only one language aligner stays in memory; changing language reloads it from disk. '
                      'Final speech speed is applied once by AR.',
    }
del _tada_id, _tada_languages, _tada_model_gb


TTS_ENGINES['audex'] = {
    'kind': SYNTHESIS_ENGINE, 'adapter': 'audex',
    'setup': {
        'display': 'Audex 2B', 'desc': 'English speech generation with a causal audio decoder',
        'weights_repo': 'nvidia/Nemotron-Labs-Audex-2B', 'weights_dir': 'audex/checkpoint_folder_full',
        'required_weight_files': ['config.json', 'generation_config.json', 'tokenizer.json',
            'tokenizer_config.json', 'special_tokens_map.json', 'model.safetensors.index.json',
            'model-00001-of-00002.safetensors', 'model-00002-of-00002.safetensors'],
        'weights_size': '~8.3 GB including the causal speech decoder',
        'ref_audio': False, 'ref_text': False, 'style_tags': False, 'builtin_voices': False,
    },
    'additional_files': ['audex/audex_causal_speech_decoder/config.json',
                         'audex/audex_causal_speech_decoder/model.safetensors'],
    'weights_gb': 8.31, 'vram_gb': 8.6,
    'parts': {'model': {'vram_gb': 5.4}, 'decoder': {'vram_gb': 3.2, 'cpu_ok': True}},
    'requires_gpu': True, 'min_compute_capability': 8.0,
    'text_limit': 300, 'infer_timeout_sec': 600.0,
    'defaults': {'temperature': 0.8, 'top_p': 1.0, 'top_k': 0, 'cfg_scale': 1.0, 'seed': 0},
    'params': ['temperature', 'top_p', 'top_k', 'cfg_scale', 'speed', 'seed'],
    'audio_profile': {**DEFAULT_AUDIO_PROFILE, 'sample_rate': 16000},
    'param_overrides': {'cfg_scale': {'min': 1.0, 'max': 3.0, 'default': 1.0}},
    'catalog_field_overrides': {'cfg_scale': {'minimum': 1.0, 'maximum': 3.0}},
    'voice_note': 'English speech is qualified with the default voice. No reference voice is required. '
                  'Guidance above 1 runs an extra model pass per step and is slower. '
                  'The unused audio-input encoder is not loaded for speech. '
                  'Audex transcription is not offered: the candidate added commentary instead of a plain transcript. '
                  'Use Whisper or Underdog for transcription.',
}

TTS_ENGINES['drama3'] = {
    'kind': SYNTHESIS_ENGINE, 'adapter': 'drama',
    'setup': {
        'display': 'Drama-3 Q2_K', 'desc': 'Expressive speech with CPU expert offload for 12 GB CUDA GPUs',
        'weights_repo': 'Jmica/Drama-3-GGUF', 'weights_dir': 'drama3',
        'required_weight_files': ['drama-3-backbone-8bit-experts-Q2_K.gguf'],
        'weights_size': '~17.1 GB GGUF; CPU experts require additional system RAM',
        'ref_audio': False, 'ref_text': False, 'style_tags': True, 'builtin_voices': False,
    },
    'weights_gb': 17.1, 'vram_gb': 8.0,
    'cpu_offload': True,
    'requires_gpu': True, 'min_compute_capability': 8.0,
    'text_limit': 80, 'infer_timeout_sec': 600.0,
    'defaults': {'temperature': .8, 'top_p': .9, 'top_k': 4097, 'seed': 0},
    'params': ['temperature', 'top_p', 'top_k', 'speed', 'seed'],
    'audio_profile': {**DEFAULT_AUDIO_PROFILE, 'sample_rate': 44100},
    'subtitle_strip_patterns': [r'<\|speaker:\d+\|>', r'\[(?:laugh|laughing|sigh|crying|whispering|笑|叹气|哭)\]'],
    'voice_extras': {'example': 'The lantern glows beside the road.'},
    'voice_note': 'Uses the shared audio.cpp runtime and 36 CPU expert layers. Plan for 8 GiB GPU memory '
                  'plus about 16 GiB available system RAM. English speech was checked on RTX 3060 and 3090. '
                  'Other languages and reference voice cloning have not been qualified in AR. '
                  'This experimental Q2_K model can omit or mispronounce words; listen before using its output. '
                  'Independent text sections may change voice. '
                  'AR applies final speech speed once after synthesis. '
                  'Stop Drama workers before updating its shared audio.cpp runtime.',
}

# These samplers explicitly support zero to disable top-k filtering. Drama
# uses its speech-code vocabulary size rather than the generic 200-choice cap.
for _sampler_id in ('tada', 'tada3b', 'lux', 'audex', 'drama3'):
    _sampler_bounds = {'minimum': 1 if _sampler_id == 'drama3' else 0,
                       'maximum': 4097 if _sampler_id == 'drama3' else 200}
    TTS_ENGINES[_sampler_id].setdefault('catalog_field_overrides', {})['top_k'] = _sampler_bounds
    TTS_ENGINES[_sampler_id].setdefault('param_overrides', {})['top_k'] = {
        'min': _sampler_bounds['minimum'], 'max': _sampler_bounds['maximum']}
del _sampler_id, _sampler_bounds

ENGINE_IDS: tuple[str, ...] = tuple(TTS_ENGINES)
SYNTHESIS_ENGINE_IDS: tuple[str, ...] = tuple(
    model for model, entry in TTS_ENGINES.items() if entry["kind"] == SYNTHESIS_ENGINE
)
_MISSING = object()


def engine(model: str) -> Mapping[str, Any]:
    """Return one engine entry; unknown models raise ``KeyError``."""
    return TTS_ENGINES[model]


def engine_table(
    field: str,
    *,
    synthesis_only: bool = False,
    default: Any = _MISSING,
) -> dict[str, Any]:
    """Project one field per engine as an independent deep copy.

    Engines lacking the field are omitted unless ``default`` is given.
    """
    table: dict[str, Any] = {}
    for model, entry in TTS_ENGINES.items():
        if synthesis_only and entry["kind"] != SYNTHESIS_ENGINE:
            continue
        if field in entry:
            table[model] = copy.deepcopy(entry[field])
        elif default is not _MISSING:
            table[model] = copy.deepcopy(default)
    return table


def engines_with(flag: str) -> frozenset[str]:
    """Return engines whose boolean ``flag`` is true."""
    return frozenset(model for model, entry in TTS_ENGINES.items() if entry.get(flag) is True)


def asr_backend_ids() -> tuple[str, ...]:
    """Recognizers hosted by the Whisper worker and selectable as a Whisper size."""
    return tuple(model for model, entry in TTS_ENGINES.items() if entry.get("asr_backend") is True)


def _validate() -> None:
    required = ("kind", "setup", "vram_gb")
    synthesis_required = ("text_limit", "infer_timeout_sec", "defaults", "params", "audio_profile")
    for model, entry in TTS_ENGINES.items():
        missing = [name for name in required if name not in entry]
        if entry.get("kind") == SYNTHESIS_ENGINE:
            missing += [name for name in synthesis_required if name not in entry]
        elif entry.get("kind") != AUXILIARY_TRANSCRIPTION:
            raise RuntimeError(f"speech engine {model} has an unknown kind")
        if missing:
            raise RuntimeError(f"speech engine {model} is missing {', '.join(missing)}")
        if entry.get("asr_backend") and (entry["kind"] != AUXILIARY_TRANSCRIPTION
                                         or "adapter" not in entry or "asr_profile" not in entry):
            raise RuntimeError(f"ASR backend {model} needs an adapter and an asr_profile")


_validate()


__all__ = [
    "AUXILIARY_TRANSCRIPTION",
    "DEFAULT_AUDIO_PROFILE",
    "DEFAULT_TEXT_LIMIT",
    "ENGINE_IDS",
    "SYNTHESIS_ENGINE",
    "SYNTHESIS_ENGINE_IDS",
    "TTS_ENGINES",
    "asr_backend_ids",
    "engine",
    "engine_table",
    "engines_with",
]
