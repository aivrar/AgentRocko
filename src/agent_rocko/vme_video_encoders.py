"""Typed donor encoder selection; real probes and H2 ownership stay in runtime."""
from __future__ import annotations

import re
from dataclasses import dataclass
from collections.abc import Mapping


ENCODER_FAMILIES = {
    "h264_nvenc": "NVIDIA NVENC",
    "h264_qsv": "Intel Quick Sync",
    "h264_amf": "AMD AMF",
    "h264_vaapi": "VAAPI",
}
_UUID = re.compile(r"GPU-[a-zA-Z0-9-]{8,80}\Z")


@dataclass(frozen=True)
class VideoEncoding:
    encoder: str = "libx264"
    device_uuid: str | None = None
    fallback_reason: str | None = None

    def __post_init__(self):
        if self.encoder not in {"libx264", "h264_nvenc"}:
            raise ValueError("Encoder has no qualified AR resource binding")
        if self.encoder == "h264_nvenc":
            if not isinstance(self.device_uuid, str) or _UUID.fullmatch(self.device_uuid) is None:
                raise ValueError("NVENC requires an exact observed GPU UUID")
        elif self.device_uuid is not None:
            raise ValueError("CPU encoding cannot reserve a GPU")

    def as_dict(self):
        return {"encoder": self.encoder, "device_uuid": self.device_uuid,
                "gpu_required": self.device_uuid is not None, "fallback_reason": self.fallback_reason}

    def arguments(self):
        if self.encoder == "libx264":
            return ("-c:v", "libx264", "-preset", "medium", "-crf", "18")
        # The runtime masks CUDA to the reserved UUID, so index zero is exact.
        return ("-c:v", "h264_nvenc", "-gpu", "0", "-preset", "p4",
                "-rc", "vbr", "-cq", "23", "-b:v", "0", "-rc-lookahead", "20")

    def environment(self):
        return {} if self.device_uuid is None else {"CUDA_VISIBLE_DEVICES": self.device_uuid, "CUDA_DEVICE_ORDER": "PCI_BUS_ID"}

    def reserved_vram(self, width, height):
        # Account for codec surfaces/lookahead plus context overhead. H2
        # admission remains authoritative; this is a conservative estimate.
        return {} if self.device_uuid is None else {self.device_uuid: 256 * 1024**2 + int(width) * int(height) * 96}


def encoding_controls(output):
    acceleration = output.get("acceleration", "auto")
    encoder = output.get("video_encoder", "auto")
    device = output.get("gpu_device", "auto")
    legacy_index = output.get("gpu_index", "auto")
    fallback = output.get("cpu_fallback", acceleration == "auto")
    if not isinstance(acceleration, str) or acceleration not in {"cpu", "auto", "gpu"}:
        raise ValueError("Choose CPU, Auto or GPU acceleration")
    if not isinstance(encoder, str) or encoder not in {"auto", "libx264", *ENCODER_FAMILIES}:
        raise ValueError("Video encoder is unsupported")
    if not isinstance(device, str) or (device != "auto" and _UUID.fullmatch(device) is None):
        raise ValueError("GPU selection must be Auto or an observed UUID")
    if legacy_index != "auto" and (isinstance(legacy_index, bool) or not isinstance(legacy_index, int) or not 0 <= legacy_index < 64):
        raise ValueError("Legacy GPU index must be Auto or an integer from 0 to 63")
    if not isinstance(fallback, bool):
        raise ValueError("CPU fallback must be boolean")
    return acceleration, encoder, device, legacy_index, fallback


def select_encoding(output, capabilities: Mapping | None):
    acceleration, encoder, device, legacy_index, fallback = encoding_controls(output)
    def cpu(reason=None):
        cpu_probe = {} if capabilities is None else capabilities.get("cpu", {})
        # A rejected resource request never ran FFmpeg and says nothing about encoder health.
        admission_rejected = "process" in cpu_probe and cpu_probe["process"] is None
        if cpu_probe.get("available") is False and not admission_rejected:
            raise ValueError("The CPU encoder failed its last check; inspect FFmpeg and check encoders again")
        return VideoEncoding(fallback_reason=reason)
    if acceleration == "cpu" or encoder == "libx264":
        if acceleration == "gpu" and encoder == "libx264":
            raise ValueError("GPU acceleration conflicts with CPU encoder selection")
        return cpu()
    candidates = [] if capabilities is None else capabilities.get("devices", [])
    for row in candidates:
        if not row.get("available") or (encoder != "auto" and row["encoder"] != encoder):
            continue
        if device != "auto" and row["device_uuid"] != device:
            continue
        if device == "auto" and legacy_index != "auto" and row["physical_index"] != legacy_index:
            continue
        return VideoEncoding(row["encoder"], row["device_uuid"])
    reason = "No matching recently probed encoder; use Check encoders and choose an available GPU"
    if fallback:
        return cpu(reason)
    raise ValueError(reason + " or enable CPU fallback")
