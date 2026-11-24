"""Agent Rocko process-bound Comfy callbacks and bounded media conversion."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import time
from urllib.parse import urlsplit
import uuid
import wave

import requests

MAX_INPUT_BYTES = 8 * 1024 * 1024
MAX_OUTPUT_BYTES = 32 * 1024 * 1024
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
TEXT_MODELS = ["qwen_omni_3b", "qwen_omni_7b", "minicpm_o", "anygpt"]
VISION_MODELS = ["qwen_omni_3b", "qwen_omni_7b", "minicpm_o"]
AUDIO_IN_MODELS = ["minicpm_o"]
TTS_MODELS = ["minicpm_o"]


def require_supported_model(model: str, models: list[str], mode: str) -> None:
    if model not in models:
        raise ValueError(
            f"{mode} is not implemented for {model!r} in Agent Rocko. "
            f"Choose a supported, loaded worker: {', '.join(models)}."
        )


def _node_context(worker_id, extra_pnginfo, unique_id):
    if not isinstance(worker_id, str) or not worker_id.strip():
        raise RuntimeError("Choose an already loaded Omni worker ID; this node does not start workers")
    metadata = extra_pnginfo.get("agent_rocko", {}) if isinstance(extra_pnginfo, dict) else {}
    parent_id = metadata.get("operation_id")
    if not isinstance(parent_id, str) or not parent_id or not unique_id:
        raise RuntimeError("Run this bridge workflow through Agent Rocko so its operation and permissions are recorded")
    return {"parent_operation_id": parent_id, "node_id": str(unique_id)}


def _post(action, context, **payload):
    url = os.environ.get("AR_COMFY_BRIDGE_URL", "")
    parsed = urlsplit(url)
    if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1"
            or not parsed.port or parsed.path != "/api/v1/comfy/bridge"
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise RuntimeError("Agent Rocko bridge is not bound to its private callback route; restart the managed Comfy instance")
    token_path = Path(os.environ.get("AR_COMFY_BRIDGE_TOKEN_FILE", ""))
    if token_path.is_symlink() or not token_path.is_file() or token_path.stat().st_size > 4096:
        raise RuntimeError("Managed Comfy callback credential is unavailable; restart the instance")
    token = json.loads(token_path.read_text(encoding="utf-8")).get("token")
    if not isinstance(token, str) or not token.startswith("ar1."):
        raise RuntimeError("Managed Comfy callback credential is invalid")
    body = {"action": action, **context, **payload,
        "instance_id": os.environ["AR_COMFY_BRIDGE_INSTANCE_ID"],
        "generation": int(os.environ["AR_COMFY_BRIDGE_GENERATION"])}
    raw = json.dumps(body, allow_nan=False, separators=(",", ":")).encode()
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("Comfy bridge request exceeds its byte limit")
    operation = "comfy-omni-" + hashlib.sha256(
        (context["parent_operation_id"] + "\0" + context["node_id"]).encode()
    ).hexdigest()
    try:
        with requests.post(url, data=raw, headers={
            "Authorization": "Bearer " + token, "Content-Type": "application/json",
            "X-Agent-Rocko-Request-Id": "comfy-" + uuid.uuid4().hex,
            "X-Agent-Rocko-Timestamp-Ns": str(time.time_ns()),
            "X-Agent-Rocko-Timeout-Ms": "300000",
        }, timeout=(5, 305), allow_redirects=False, stream=True) as response:
            content = bytearray()
            for chunk in response.iter_content(65536):
                content.extend(chunk)
                if len(content) > MAX_RESPONSE_BYTES:
                    raise RuntimeError("Comfy callback response exceeds its byte limit")
            value = json.loads(content)
            if not isinstance(value, dict) or value.get("ok") is not True:
                error = value.get("error", {}) if isinstance(value, dict) else {}
                message = error.get("message", "Callback failed") if isinstance(error, dict) else "Callback failed"
                raise RuntimeError(f"{message}; inspect AR operation {operation}")
            result = value.get("result")
            if not isinstance(result, dict):
                raise RuntimeError("Comfy callback returned an invalid result")
            return result
    except (requests.RequestException, json.JSONDecodeError) as exc:
        raise RuntimeError(
            f"Comfy callback outcome is unknown. Inspect AR operation {operation} "
            "before retrying; generation was not automatically repeated."
        ) from exc


def comfy_image_to_b64(image_tensor) -> str:
    """ComfyUI ``IMAGE`` tensor (NHWC, 0..1 float) â†’ base64 PNG.

    ComfyUI's IMAGE type is ``torch.Tensor`` with shape ``[B, H, W, C]`` and
    values in [0, 1]. We render the first frame of the batch only.
    """
    try:
        from PIL import Image
        import numpy as np  # noqa: F401 - verifies Comfy's numpy bridge is importable
    except ImportError as e:
        raise RuntimeError(f"OmniBridge: PIL/numpy required for image conversion: {e}")
    shape = getattr(image_tensor, "shape", ())
    if len(shape) != 4 or shape[0] < 1 or shape[1] * shape[2] > 16_777_216:
        raise ValueError("Bridge image must be a nonempty batch of at most 16 megapixels per frame")
    arr = image_tensor[0].cpu().numpy() if hasattr(image_tensor, "cpu") else image_tensor[0]
    arr = (arr * 255.0).clip(0, 255).astype("uint8")
    img = Image.fromarray(arr)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    if buf.tell() > MAX_INPUT_BYTES:
        raise ValueError("Bridge media exceeds the 8 MiB input limit")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def comfy_audio_to_b64_wav(audio_dict) -> str:
    """ComfyUI ``AUDIO`` dict â†’ base64 WAV.

    ComfyUI represents audio as ``{"waveform": tensor [B, C, N], "sample_rate": int}``
    with float samples in [-1, 1]. We mix to mono and write 16-bit PCM WAV.
    """
    waveform = audio_dict.get("waveform")
    sr = int(audio_dict.get("sample_rate", 16000))
    if waveform is None:
        raise RuntimeError("OmniBridge: AUDIO input missing 'waveform'")
    try:
        import numpy as np  # noqa: F401 - verifies Comfy's numpy bridge is importable
    except ImportError as e:
        raise RuntimeError(f"OmniBridge: numpy required for audio conversion: {e}")
    shape = getattr(waveform, "shape", ())
    if (not 8000 <= sr <= 192000 or len(shape) != 3 or shape[0] < 1
            or not 1 <= shape[1] <= 8 or not 0 < shape[2] <= sr * 120):
        raise ValueError("Bridge audio must be at most 120 seconds with valid channels and sample rate")
    arr = waveform[0].cpu().numpy() if hasattr(waveform, "cpu") else waveform[0]
    if arr.ndim > 1:
        arr = arr.mean(axis=0)  # mix to mono
    pcm = (arr * 32767.0).clip(-32768, 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm)
    if buf.tell() > MAX_INPUT_BYTES:
        raise ValueError("Bridge media exceeds the 8 MiB input limit")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def b64_wav_to_comfy_audio(b64_data: str) -> dict:
    """Base64-encoded WAV â†’ ComfyUI AUDIO dict.

    The gateway returns whatever ``response_format`` we asked for; we ask
    for WAV so the parser is simple stdlib. If the bytes turn out to not
    be a WAV we raise â€” caller should handle the error in the workflow.
    """
    try:
        import numpy as np
        import torch
    except ImportError as e:
        raise RuntimeError(f"OmniBridge: numpy/torch required for audio output: {e}")
    if len(b64_data) > ((MAX_OUTPUT_BYTES + 2) // 3) * 4:
        raise ValueError("Bridge audio output exceeds its byte limit")
    raw = base64.b64decode(b64_data, validate=True)
    with wave.open(io.BytesIO(raw), "rb") as wf:
        sr = wf.getframerate()
        n = wf.getnframes()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        frames = wf.readframes(n)
    if sw != 2:
        raise RuntimeError(f"OmniBridge: expected 16-bit PCM WAV, got sampwidth={sw}")
    if n <= 0 or not frames:
        raise RuntimeError(
            "OmniBridge: worker returned an empty WAV (0 frames); "
            "the TTS worker produced no audio."
        )
    arr = np.frombuffer(frames, dtype="<i2").astype("float32") / 32767.0
    if ch > 1:
        arr = arr.reshape(-1, ch).T
    else:
        arr = arr.reshape(1, -1)
    waveform = torch.from_numpy(arr).unsqueeze(0)  # [B=1, C, N]
    return {"waveform": waveform, "sample_rate": sr}




def chat_text(model, text, *, image_b64=None, audio_b64=None,
              max_new_tokens=512, temperature=0.7, top_p=0.9,
              worker_id="", extra_pnginfo=None, unique_id=None):
    context = _node_context(worker_id, extra_pnginfo, unique_id)
    request = {"text": text, "max_new_tokens": max_new_tokens,
               "temperature": temperature, "top_p": top_p}
    media = None
    if image_b64 is not None:
        media = {"media_type": "image/png", "content_base64": image_b64}
    if audio_b64 is not None:
        if media is not None:
            raise ValueError("A bridge node accepts one media input")
        media = {"media_type": "audio/wav", "content_base64": audio_b64}
    result = _post("invoke", context, request=request, **({"media": media} if media else {}))
    output = result.get("output", {})
    value = output.get("text") if isinstance(output, dict) else None
    if not isinstance(value, str):
        raise RuntimeError("Omni worker did not return text; inspect its AR operation")
    return value


def stt_audio(model, audio_b64, *, prompt="Transcribe this audio.", **binding):
    return chat_text(model, prompt, audio_b64=audio_b64, **binding)


def tts_speak(model, text, *, voice=None, speed=1.0,
              worker_id="", extra_pnginfo=None, unique_id=None):
    context = _node_context(worker_id, extra_pnginfo, unique_id)
    request = {"text": text, "response_format": "wav", "speed": speed}
    if voice:
        request["voice"] = voice
    result = _post("invoke", context, request=request)
    artifacts = [a for a in result.get("artifacts", []) if a.get("media_type") == "audio/wav"]
    if len(artifacts) != 1:
        raise RuntimeError("Omni speech must return exactly one WAV artifact")
    artifact = artifacts[0]
    raw = bytearray()
    while True:
        chunk = _post("content", context, artifact_id=artifact["artifact_id"], start=len(raw))
        size = chunk.get("size_bytes")
        if type(size) is not int or not 0 < size <= MAX_OUTPUT_BYTES:
            raise RuntimeError("Omni audio output exceeds the bridge transfer limit")
        part = base64.b64decode(chunk["content_base64"], validate=True)
        if (chunk["start"] != len(raw) or not part
                or chunk["end_exclusive"] != len(raw) + len(part)
                or len(raw) + len(part) > size):
            raise RuntimeError("Omni artifact range is inconsistent")
        raw.extend(part)
        if len(raw) == size:
            if hashlib.sha256(raw).hexdigest() != chunk["sha256"]:
                raise RuntimeError("Omni artifact hash differs after transfer")
            break
    return b64_wav_to_comfy_audio(base64.b64encode(raw).decode("ascii"))
