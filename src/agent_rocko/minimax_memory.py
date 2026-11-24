"""Bounded header-only planning for MiniMax's actual component load dtype.

This is an admission estimate, not a native allocator limit or a measured peak.
The larger cold-load estimate is retained for the whole worker lifetime.
"""
from collections import defaultdict
import os
from pathlib import Path
import struct

from .bounded_json import loads_bounded_json, read_bounded_json
from .minimax_content import REQUIRED_MINIMAX_FILES


_MIB = 1024**2
_DTYPE_BYTES = {"F64": 8, "F32": 4, "F16": 2, "BF16": 2,
                "I64": 8, "I32": 4, "I16": 2, "I8": 1, "U8": 1, "BOOL": 1}


def minimax_memory_estimate(path: Path, *, bf16: bool, cpu_offload: bool) -> dict[str, int | str]:
    """Read at most 64 safetensors headers; never read or materialize tensors."""
    if path.is_symlink():
        raise ValueError("MiniMax content root must not be linked")
    root = path.resolve(strict=True)
    files = []
    entries = 0
    def refuse_walk(error):
        raise ValueError("MiniMax content inventory cannot be read") from error

    for current, dirs, names in os.walk(root, followlinks=False, onerror=refuse_walk):
        entries += len(dirs) + len(names)
        if entries > 512 or any((Path(current) / name).is_symlink() for name in dirs + names):
            raise ValueError("MiniMax content is linked or exceeds the metadata bound")
        files.extend(Path(current) / name for name in sorted(names) if name.endswith(".safetensors"))
    if not 1 <= len(files) <= 64:
        raise ValueError("MiniMax requires a bounded safetensors component inventory")
    expected = {root / name for name in REQUIRED_MINIMAX_FILES if name.endswith(".safetensors")}
    for name in REQUIRED_MINIMAX_FILES:
        if not name.endswith(".index.json"):
            continue
        index_path = root / name
        index = read_bounded_json(index_path, max_bytes=2 * _MIB)
        weights = index.get("weight_map") if isinstance(index, dict) else None
        if not isinstance(weights, dict) or not 1 <= len(weights) <= 65536:
            raise ValueError("MiniMax weight index is missing or invalid")
        for tensor, shard in weights.items():
            if (not isinstance(tensor, str) or not tensor or not isinstance(shard, str)
                    or not shard.endswith(".safetensors") or len(shard) > 255
                    or any(c in shard for c in ("/", "\\", ":"))
                    or any(ord(c) < 32 for c in shard)):
                raise ValueError("MiniMax weight index contains an invalid shard")
            expected.add(index_path.parent / shard)
    if set(files) != expected:
        raise ValueError("MiniMax indexed component inventory is incomplete or unexpected")
    components: dict[str, int] = defaultdict(int)
    largest_shard = 0
    header_bytes = 0
    for file in files:
        size = file.stat().st_size
        with file.open("rb") as stream:
            prefix = stream.read(8)
            if len(prefix) != 8:
                raise ValueError("MiniMax weight header is incomplete")
            length = struct.unpack("<Q", prefix)[0]
            header_bytes += length
            if not 1 <= length <= 8 * _MIB or header_bytes > 32 * _MIB or length + 8 > size:
                raise ValueError("MiniMax weight header exceeds its bound")
            header = loads_bounded_json(stream.read(length), max_bytes=8 * _MIB)
        if not isinstance(header, dict):
            raise ValueError("MiniMax weight header must be an object")
        offsets = []
        component = file.relative_to(root).parts[0]
        for name, tensor in header.items():
            if name == "__metadata__":
                continue
            if not isinstance(tensor, dict):
                raise ValueError("MiniMax tensor metadata is invalid")
            dtype, shape, region = tensor.get("dtype"), tensor.get("shape"), tensor.get("data_offsets")
            if (not isinstance(dtype, str) or dtype not in _DTYPE_BYTES or not isinstance(shape, list) or len(shape) > 16
                    or any(type(value) is not int or value < 0 for value in shape)
                    or not isinstance(region, list) or len(region) != 2
                    or any(type(value) is not int for value in region)):
                raise ValueError("MiniMax tensor dtype, shape or offsets are unsupported")
            elements = 1
            for dimension in shape:
                elements *= dimension
                if elements > size:
                    raise ValueError("MiniMax tensor shape exceeds its file")
            start, end = region
            if not 0 <= start <= end <= size - length - 8 or end - start != elements * _DTYPE_BYTES[dtype]:
                raise ValueError("MiniMax tensor offsets do not match its payload")
            offsets.append((start, end))
            target_bytes = (2 if bf16 else 4) if dtype.startswith(("F", "BF")) else _DTYPE_BYTES[dtype]
            components[component] += elements * target_bytes
        cursor = 0
        for start, end in sorted(offsets):
            if start != cursor:
                raise ValueError("MiniMax tensor payload is incomplete or overlapping")
            cursor = end
        if cursor != size - length - 8:
            raise ValueError("MiniMax tensor payload size is inconsistent")
        largest_shard = max(largest_shard, size)
    tensor_bytes = sum(components.values())
    if tensor_bytes <= 0:
        raise ValueError("MiniMax tensor inventory is empty")
    # Keep cold conversion/staging plus 15% workspace allowance reserved even
    # after load. Offload controls GPU residency, not the host loading peak.
    def padded(value: int) -> int:
        return (value * 115 + 99) // 100

    host_bytes = padded(tensor_bytes) + largest_shard
    gpu_payload = max(components.values()) if cpu_offload else tensor_bytes
    gpu_bytes = padded(gpu_payload) + 512 * _MIB
    if cpu_offload:
        gpu_bytes = max(gpu_bytes, 22 * 1024 * _MIB)
    return {"cpu_memory_mb": (host_bytes + _MIB - 1) // _MIB,
            "vram_mb": (gpu_bytes + _MIB - 1) // _MIB,
            "tensor_bytes": tensor_bytes, "largest_shard_bytes": largest_shard,
            "header_bytes_read": header_bytes, "weight_files": len(files),
            "method": "component_headers_selected_dtype_staging_15_percent"}
