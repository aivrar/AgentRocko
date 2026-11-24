"""Speech generation through AR-owned Omni operations."""

from ..client import tts_speak, require_supported_model, TTS_MODELS


class OmniTTS:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model": (TTS_MODELS, {"default": "minicpm_o"}),
                "text": ("STRING", {"multiline": True, "default": ""}),
            },
            "optional": {
                "worker_id": ("STRING", {"default": "", "tooltip": "ID of an already loaded AR Omni worker"}),
                "voice": ("STRING", {"multiline": False, "default": ""}),
                "speed": ("FLOAT", {"default": 1.0, "min": 0.25, "max": 4.0, "step": 0.05}),
            },
            "hidden": {"extra_pnginfo": "EXTRA_PNGINFO", "unique_id": "UNIQUE_ID"},
        }

    RETURN_TYPES = ("AUDIO",)
    RETURN_NAMES = ("audio",)
    FUNCTION = "run"
    CATEGORY = "OmniBridge"

    def run(self, model, text, voice="", speed=1.0,
            worker_id="", extra_pnginfo=None, unique_id=None):
        require_supported_model(model, TTS_MODELS, "Speech generation")
        if not text.strip():
            raise RuntimeError("OmniTTS: empty text")
        audio = tts_speak(model, text, voice=voice or None, speed=speed,
                          worker_id=worker_id, extra_pnginfo=extra_pnginfo,
                          unique_id=unique_id)
        # AR retains the verified output as an operation-owned artifact.
        return (audio,)
