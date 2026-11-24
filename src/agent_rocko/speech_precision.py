"""Speech-specific mixed precision, without importing optional engines at startup."""

from __future__ import annotations


def load_local_whisper(checkpoint, device):
    """Load authorized local weights with FP32 norms and FP16 CUDA matrices.

    Whisper normalizes FP32 inputs explicitly; blanket model.half() breaks
    those LayerNorms. Convert on CPU before the GPU upload, so a transient
    full-precision CUDA model is not needed. CPU inference stays FP32.
    Content authorization and the resource claim belong to the caller.
    """
    import whisper

    if not str(device).startswith("cuda"):
        return whisper.load_model(str(checkpoint), device=device)
    import torch

    model = whisper.load_model(str(checkpoint), device="cpu").half()
    for module in model.modules():
        if isinstance(module, torch.nn.LayerNorm):
            module.float()
    return model.to(device)
