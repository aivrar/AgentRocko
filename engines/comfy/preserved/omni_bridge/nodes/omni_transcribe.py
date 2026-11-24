"""Audio transcription through AR-owned Omni operations."""

from ..client import (
    comfy_audio_to_b64_wav, stt_audio, require_supported_model, AUDIO_IN_MODELS,
)


class OmniTranscribe:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "audio": ("AUDIO",),
                "model": (AUDIO_IN_MODELS, {"default": "minicpm_o"}),
            },
            "optional": {
                "worker_id": ("STRING", {"default": "", "tooltip": "ID of an already loaded AR Omni worker"}),
                "prompt": ("STRING", {
                    "multiline": False,
                    "default": "Transcribe this audio.",
                }),
            },
            "hidden": {"extra_pnginfo": "EXTRA_PNGINFO", "unique_id": "UNIQUE_ID"},
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("transcript",)
    FUNCTION = "run"
    CATEGORY = "OmniBridge"

    def run(self, audio, model, prompt="Transcribe this audio.",
            worker_id="", extra_pnginfo=None, unique_id=None):
        require_supported_model(model, AUDIO_IN_MODELS, "Audio transcription")
        audio_b64 = comfy_audio_to_b64_wav(audio)
        text = stt_audio(model, audio_b64, prompt=prompt, worker_id=worker_id,
                         extra_pnginfo=extra_pnginfo, unique_id=unique_id)
        return (text,)
