"""Text chat through AR-owned Omni operations."""

from ..client import chat_text, require_supported_model, TEXT_MODELS


class OmniChat:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model": (TEXT_MODELS, {"default": "qwen_omni_3b"}),
                "prompt": ("STRING", {"multiline": True, "default": ""}),
            },
            "optional": {
                "worker_id": ("STRING", {"default": "", "tooltip": "ID of an already loaded AR Omni worker"}),
                "max_new_tokens": ("INT", {"default": 512, "min": 1, "max": 4096}),
                "temperature": ("FLOAT", {"default": 0.7, "min": 0.0, "max": 2.0, "step": 0.05}),
                "top_p": ("FLOAT", {"default": 0.9, "min": 0.0, "max": 1.0, "step": 0.05}),
            },
            "hidden": {"extra_pnginfo": "EXTRA_PNGINFO", "unique_id": "UNIQUE_ID"},
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("text",)
    FUNCTION = "run"
    CATEGORY = "OmniBridge"

    def run(self, model, prompt, max_new_tokens=512, temperature=0.7, top_p=0.9,
            worker_id="", extra_pnginfo=None, unique_id=None):
        require_supported_model(model, TEXT_MODELS, "Text chat")
        text = chat_text(
            model, prompt,
            max_new_tokens=max_new_tokens,
            temperature=temperature,
            top_p=top_p,
            worker_id=worker_id, extra_pnginfo=extra_pnginfo, unique_id=unique_id,
        )
        return (text,)
