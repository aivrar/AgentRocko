"""One static recognizer choice map for planning, workers, receipts and UI.

Choices describe support, not installation. Managed component state and owned
files must still authorize every load. Receipt aliases remain byte-for-byte
unchanged so old semantic hashes can be replayed.
"""
from __future__ import annotations

from .tts_engine_registry import TTS_ENGINES, asr_backend_ids

WHISPER_CHOICES = {
    'tiny': {'checkpoint': 'tiny.pt', 'component_id': 'tts.whisper_tiny', 'vram_gb': .5, 'host_ram_gb': 2,
             'params': '39M', 'vram': '~0.5GB', 'speed': '~10x', 'note': 'Fastest, least accurate'},
    'base': {'checkpoint': 'base.pt', 'component_id': 'tts.whisper', 'vram_gb': 1, 'host_ram_gb': 2,
             'params': '74M', 'vram': '~1GB', 'speed': '~7x', 'note': 'Good balance (default)'},
    'small': {'checkpoint': 'small.pt', 'component_id': 'tts.whisper_small', 'vram_gb': 1.25, 'host_ram_gb': 4,
              'params': '244M', 'vram': '~1.25GB', 'speed': '~4x', 'note': 'Better accuracy'},
    'medium': {'checkpoint': 'medium.pt', 'component_id': 'tts.whisper_medium', 'vram_gb': 2.75, 'host_ram_gb': 10,
               'params': '769M', 'vram': '~2.75GB', 'speed': '~2x', 'note': 'Higher accuracy, more memory'},
    'large': {'checkpoint': 'large-v3.pt', 'component_id': 'tts.whisper_large', 'vram_gb': 5, 'host_ram_gb': 20,
              'params': '1550M', 'vram': '~5GB', 'speed': '~1x', 'note': 'Best Whisper accuracy, slowest'},
    'turbo': {'checkpoint': 'large-v3-turbo.pt', 'component_id': 'tts.whisper_turbo', 'vram_gb': 3, 'host_ram_gb': 12,
              'params': '809M', 'vram': '~3GB', 'speed': '~8x', 'note': 'Fast multilingual transcription; no translation'},
}
ASR_CHOICES = {
    **{name: {**row, 'languages': None, 'translate': name != 'turbo'}
       for name, row in WHISPER_CHOICES.items()},
    **{name: {**TTS_ENGINES[name]['asr_profile'], 'component_id': f'tts.{name}',
              'vram_gb': TTS_ENGINES[name]['vram_gb']}
       for name in asr_backend_ids()},
}
SELECTABLE_ASR_SIZES = tuple(ASR_CHOICES)
REPLAY_ONLY_ASR_SIZES = frozenset({'large-v2', 'large-v3'})
RECEIPT_ASR_SIZES = frozenset(SELECTABLE_ASR_SIZES) | REPLAY_ONLY_ASR_SIZES
ASR_MEMORY_ESTIMATES = {
    **{name: row['vram_gb'] for name, row in ASR_CHOICES.items()},
    'large-v1': 10, 'large-v2': 10, 'large-v3': 5, 'large-v3-turbo': 3,
}
# CUDA envelopes include working-space margin over measured FP16 matrices /
# FP32 norms. Host staging remains conservative: the loader constructs FP32
# weights on CPU before converting and uploading. Do not halve its RAM claim.
ASR_HOST_MEMORY_ESTIMATES = {
    **{name: row.get('host_ram_gb', row['vram_gb'] * 2) for name, row in ASR_CHOICES.items()},
    'large-v1': 20, 'large-v2': 20, 'large-v3': 20, 'large-v3-turbo': 12,
}


def recognizer_component_model(size: str) -> str:
    """Private content-policy identifier; never rewrites stored receipt sizes."""
    component = ASR_CHOICES[size]['component_id']
    return component.removeprefix('tts.')


__all__ = ['ASR_CHOICES', 'ASR_MEMORY_ESTIMATES', 'ASR_HOST_MEMORY_ESTIMATES', 'RECEIPT_ASR_SIZES',
           'REPLAY_ONLY_ASR_SIZES', 'SELECTABLE_ASR_SIZES', 'WHISPER_CHOICES',
           'recognizer_component_model']
