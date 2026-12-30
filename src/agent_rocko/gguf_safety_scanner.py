"""Static GGUF v2/v3 inspection and chat-template removal using only stdlib.

Only metadata and tensor descriptors are interpreted. The SHA-256 and clean
copy stream the tensor bytes as opaque data. A safe report means the container
passed these structural and heuristic checks.
"""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import os
import re
import struct
from typing import BinaryIO

from ._native_model_paths import local_path, open_directory, open_regular_file


_MAX_HEADER = 128 * 1024 * 1024
_MAX_STRING = 1024 * 1024
_MAX_KEY = 65535
_MAX_KEY_BYTES_TOTAL = 4 * 1024 * 1024
_MAX_KV = 8192
_MAX_TENSORS = 65536
_MAX_ARRAY_ITEMS = 2_000_000
_MAX_TOTAL_ARRAY_ITEMS = 4_000_000
_MAX_ARRAY_DEPTH = 8
_MAX_ALIGNMENT = 1024 * 1024
_MAX_FINDINGS = 128
_CHUNK = 1024 * 1024
_CHAT_TEMPLATE = "tokenizer.chat_template"
_TOKENIZER_DATA_KEYS = frozenset({"tokenizer.ggml.tokens", "tokenizer.ggml.merges"})
_STRING, _ARRAY, _UINT32, _BOOL = 8, 9, 4, 7
_SCALAR_BYTES = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}

# Elements per storage block and bytes per block, for serialized GGML types.
_TENSOR_BLOCKS = {
    0: (1, 4), 1: (1, 2), 2: (32, 18), 3: (32, 20),
    6: (32, 22), 7: (32, 24), 8: (32, 34), 9: (32, 36),
    10: (256, 84), 11: (256, 110), 12: (256, 144), 13: (256, 176),
    14: (256, 210), 15: (256, 292), 16: (256, 66), 17: (256, 74),
    18: (256, 98), 19: (256, 50), 20: (32, 18), 21: (256, 110),
    22: (256, 82), 23: (256, 136), 24: (1, 1), 25: (1, 2),
    26: (1, 4), 27: (1, 8), 28: (1, 8), 29: (256, 56),
    30: (1, 2), 34: (256, 54), 35: (256, 66), 39: (32, 17), 40: (64, 36),
}

_ARCHITECTURE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}")
_RULES = (
    ("ssti", "python_introspection", re.compile(
        r"__(?:class|mro|subclasses|globals|builtins|import)__|\bcycler\s*\.\s*__init__", re.I,
    )),
    ("ssti", "python_execution", re.compile(
        r"\bos\s*\.\s*system\b|\b(?:subprocess|popen)\b|\b(?:eval|exec)\s*\(", re.I,
    )),
    ("embedded_payload", "shell_or_script", re.compile(
        r"<\s*(?:/\s*)?script\b|javascript\s*:|data\s*:\s*text/(?:html|javascript)"
        r"|#![ \t]*/(?:usr/)?bin/|\b(?:ba|z|da|k)?sh[ \t]+-[a-z]*c\b"
        r"|\b(?:curl|wget)[ \t]+(?:[^ \t\n][^\n]{0,255})?https?://"
        r"|\b(?:powershell|pwsh)(?:\.exe)?[ \t]+-(?:enc(?:odedcommand)?|command)\b"
        r"|\bcmd(?:\.exe)?[ \t]+/[ck]\b", re.I,
    )),
    ("prompt_override", "instruction_override", re.compile(
        r"\b(?:ignore|disregard|forget)[ \t]+(?:(?:all|the|any)[ \t]+)?"
        r"(?:previous|prior|earlier|system|developer)[ \t]+(?:instructions|prompts?|messages)\b"
        r"|\b(?:override|replace)[ \t]+(?:the[ \t]+)?(?:system|developer)[ \t]+prompt\b"
        r"|\[\s*(?:system|developer)[ _-]+override\s*\]", re.I,
    )),
    ("hidden_control", "bidirectional_controls", re.compile(r"[\x00\u202a-\u202e\u2066-\u2069]")),
)
_TEMPLATE_URL = re.compile(r"\b(?:https?|ftp|file)://", re.I)
# SEC-07: Jinja2 SSTI obfuscation & global primitives specific to chat templates.
_CHAT_TEMPLATE_RULES = (
    ("ssti", "jinja_string_escape", re.compile(
        r"\\(?:x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8})",
    )),
    ("ssti", "jinja_attr_obfuscation", re.compile(
        r"\|\s*attr\s*\(|\battr\s*\([^)]*~|['\"][^'\"]*['\"]\s*~\s*['\"][^'\"]*['\"]", re.I,
    )),
    ("ssti", "jinja_dangerous_globals", re.compile(
        r"\b(?:lipsum|cycler|joiner)\b", re.I,
    )),
    ("ssti", "python_introspection", re.compile(
        r"__(?:init|base|bases|dict|getattribute|reduce|reduce_ex|code|closure|self|func)__", re.I,
    )),
)
_NAMESPACE_DIRECT_ACCESS = re.compile(r"\bnamespace\s*(?:\.|\[|\|)", re.I)
_NAMESPACE_CHAINED_ACCESS = re.compile(r"\bnamespace\s*\([^()]*\)\s*(?:\.|\[|\|)", re.I)
_NAMESPACE_BARE_ALIAS = re.compile(r"\bset\s+[A-Za-z_]\w*\s*=\s*namespace\b(?![ \t\r\n]*\()", re.I)
_NAMESPACE_CALL = re.compile(r"\bnamespace\s*\(", re.I)


def _has_unsafe_namespace(value: str) -> bool:
    if (
        _NAMESPACE_DIRECT_ACCESS.search(value)
        or _NAMESPACE_CHAINED_ACCESS.search(value)
        or _NAMESPACE_BARE_ALIAS.search(value)
    ):
        return True
    pos = 0
    while True:
        start = value.find("{{", pos)
        if start == -1:
            return False
        end = value.find("}}", start + 2)
        block = value[start + 2:] if end == -1 else value[start + 2:end]
        if _NAMESPACE_CALL.search(block):
            return True
        if end == -1:
            return False
        pos = end + 2


class _FormatError(ValueError):
    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


@dataclass(frozen=True)
class _Metadata:
    start: int
    end: int
    chat_template: bool


@dataclass(frozen=True)
class _Layout:
    metadata: list[_Metadata]
    descriptors_start: int
    descriptors_end: int
    data_start: int
    alignment: int


def _aligned(offset: int, alignment: int) -> int:
    return offset + (-offset % alignment)


def _is_chat_template(key: str) -> bool:
    return key == _CHAT_TEMPLATE or key.startswith(_CHAT_TEMPLATE + ".")


def _text_rules(value: str, *, chat_template: bool, vocabulary_token: bool = False):
    for kind, rule, pattern in _RULES:
        match = pattern.search(value)
        if match:
            # A multilingual or code vocabulary can legitimately store a
            # single control character or source identifier as one token.
            isolated = vocabulary_token and value.strip() == match.group()
            if isolated and kind in {"ssti", "hidden_control"}:
                continue
            yield kind, rule
    if chat_template:
        for kind, rule, pattern in _CHAT_TEMPLATE_RULES:
            if pattern.search(value):
                yield kind, rule
        if _has_unsafe_namespace(value):
            yield "ssti", "jinja_dangerous_globals"
        if _TEMPLATE_URL.search(value):
            yield "embedded_payload", "template_url"


class _Reader:
    def __init__(self, stream: BinaryIO, size: int):
        self.stream = stream
        self.size = size
        self.offset = 0
        self.endian = "<"
        self.version = 0
        self.kv_count = 0
        self.tensor_count = 0
        self.array_items = 0
        self.architecture = None
        self.has_chat_template = False
        self.unsafe_outside_template = False
        self.findings: list[dict] = []
        self._seen_findings: set[tuple[str, str, str, int]] = set()

    def take(self, count: int) -> bytes:
        end = self.offset + count
        if end > _MAX_HEADER:
            raise _FormatError("header_limit")
        if end > self.size:
            raise _FormatError("truncated_header")
        data = self.stream.read(count)
        if len(data) != count:
            raise _FormatError("truncated_header")
        self.offset = end
        return data

    def number(self, fmt: str) -> int:
        return struct.unpack(self.endian + fmt, self.take(struct.calcsize(fmt)))[0]

    def string(self, maximum: int = _MAX_STRING) -> str:
        count = self.number("Q")
        if count > maximum:
            raise _FormatError("string_limit")
        try:
            return self.take(count).decode("utf-8")
        except UnicodeDecodeError:
            raise _FormatError("invalid_utf8") from None

    def scan_text(self, value: str, location: str, index: int, *, chat_template: bool = False,
                  vocabulary_token: bool = False):
        for kind, rule in _text_rules(value, chat_template=chat_template, vocabulary_token=vocabulary_token):
            if not chat_template:
                self.unsafe_outside_template = True
            identity = (kind, rule, location, index)
            if identity in self._seen_findings:
                continue
            if len(self.findings) >= _MAX_FINDINGS:
                if len(self.findings) == _MAX_FINDINGS:
                    self.findings.append({"kind": "findings_limit"})
                continue
            self._seen_findings.add(identity)
            self.findings.append({"kind": kind, "rule": rule, "location": location, "index": index})

    def metadata_value(self, kind: int, index: int, *, chat_template: bool, vocabulary_token: bool,
                       depth: int = 0):
        if kind == _STRING:
            value = self.string()
            if not vocabulary_token:
                location = "chat_template" if chat_template else "metadata_value"
                self.scan_text(value, location, index, chat_template=chat_template)
            return value
        if kind == _ARRAY:
            self.metadata_array(index, chat_template=chat_template, vocabulary_token=vocabulary_token, depth=depth + 1)
            return None
        width = _SCALAR_BYTES.get(kind)
        if width is None:
            raise _FormatError("invalid_metadata_type")
        value = self.take(width)
        if kind == _BOOL and value[0] > 1:
            raise _FormatError("invalid_boolean")
        return struct.unpack(self.endian + "I", value)[0] if kind == _UINT32 else None

    def metadata_array(self, index: int, *, chat_template: bool, vocabulary_token: bool, depth: int):
        if depth > _MAX_ARRAY_DEPTH:
            raise _FormatError("array_depth_limit")
        kind = self.number("I")
        count = self.number("Q")
        self.array_items += count
        if count > _MAX_ARRAY_ITEMS or self.array_items > _MAX_TOTAL_ARRAY_ITEMS:
            raise _FormatError("array_limit")
        width = _SCALAR_BYTES.get(kind)
        if width is not None:
            remaining = count * width
            while remaining:
                data = self.take(min(remaining, _CHUNK))
                if kind == _BOOL and data.translate(None, b"\x00\x01"):
                    raise _FormatError("invalid_boolean")
                remaining -= len(data)
            return
        if kind not in {_STRING, _ARRAY}:
            raise _FormatError("invalid_metadata_type")
        for _ in range(count):
            self.metadata_value(kind, index, chat_template=chat_template,
                                vocabulary_token=vocabulary_token and kind == _STRING and depth == 1, depth=depth)

    def read_layout(self) -> _Layout:
        if self.take(4) != b"GGUF":
            raise _FormatError("invalid_magic")
        version = self.take(4)
        self.version = int.from_bytes(version, "little")
        if version == b"\x00\x00\x00\x03":
            self.endian, self.version = ">", 3
        if self.version not in {2, 3}:
            raise _FormatError("unsupported_version")
        self.tensor_count = self.number("Q")
        self.kv_count = self.number("Q")
        if self.tensor_count > _MAX_TENSORS:
            raise _FormatError("tensor_count_limit")
        if self.kv_count > _MAX_KV:
            raise _FormatError("kv_count_limit")
        metadata, alignment = self.read_metadata()
        descriptors_start = self.offset
        tensors = self.read_tensors()
        data_start = self.offset if not tensors and self.offset == self.size else _aligned(self.offset, alignment)
        data_size = self.size - data_start
        if data_size < 0 or (not tensors and data_size != 0):
            raise _FormatError("invalid_data_bounds")
        previous_end = 0
        for offset, length in sorted(tensors):
            if offset % alignment:
                raise _FormatError("unaligned_tensor")
            if offset < previous_end or offset + length > data_size:
                raise _FormatError("invalid_tensor_bounds")
            previous_end = offset + length
        return _Layout(metadata, descriptors_start, self.offset, data_start, alignment)

    def read_metadata(self) -> tuple[list[_Metadata], int]:
        fields = []
        keys: set[str] = set()
        key_bytes = 0
        alignment = 32
        for index in range(self.kv_count):
            start = self.offset
            key = self.string(_MAX_KEY)
            key_bytes += self.offset - start - 8
            if key_bytes > _MAX_KEY_BYTES_TOTAL:
                raise _FormatError("metadata_key_limit")
            if not key or key in keys:
                raise _FormatError("invalid_metadata_key")
            keys.add(key)
            chat_template = _is_chat_template(key)
            self.has_chat_template |= chat_template
            self.scan_text(key, "chat_template" if chat_template else "metadata_key", index,
                           chat_template=chat_template)
            kind = self.number("I")
            value = self.metadata_value(kind, index, chat_template=chat_template,
                                        vocabulary_token=key in _TOKENIZER_DATA_KEYS and kind == _ARRAY)
            if key == "general.alignment":
                if kind != _UINT32 or not 8 <= value <= _MAX_ALIGNMENT or value % 8:
                    raise _FormatError("invalid_alignment")
                alignment = value
            elif key == "general.architecture":
                if kind != _STRING:
                    raise _FormatError("invalid_architecture")
                if _ARCHITECTURE.fullmatch(value) and not any(_text_rules(value, chat_template=False)):
                    self.architecture = value
            fields.append(_Metadata(start, self.offset, chat_template))
        return fields, alignment

    def read_tensors(self) -> list[tuple[int, int]]:
        tensors = []
        names: set[str] = set()
        for index in range(self.tensor_count):
            name = self.string(64)
            if not name or name in names:
                raise _FormatError("invalid_tensor_name")
            names.add(name)
            self.scan_text(name, "tensor_name", index)
            dimensions = self.number("I")
            if not 1 <= dimensions <= 4:
                raise _FormatError("invalid_tensor_dimensions")
            shape = [self.number("Q") for _ in range(dimensions)]
            if any(not 0 < length < 2**63 for length in shape):
                raise _FormatError("invalid_tensor_dimensions")
            block = _TENSOR_BLOCKS.get(self.number("I"))
            if block is None:
                raise _FormatError("unsupported_tensor_type")
            elements, width = block
            if shape[0] % elements:
                raise _FormatError("invalid_tensor_dimensions")
            length = shape[0] // elements * width
            for dimension in shape[1:]:
                length *= dimension
            tensors.append((self.number("Q"), length))
        return tensors


def _read_chunks(stream: BinaryIO, start: int, count: int):
    stream.seek(start)
    while count:
        chunk = stream.read(min(count, _CHUNK))
        if not chunk:
            raise ValueError("Input file changed during inspection")
        count -= len(chunk)
        yield chunk


def _identity(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _require_unchanged(stream: BinaryIO, before: os.stat_result) -> None:
    if _identity(os.fstat(stream.fileno())) != _identity(before):
        raise ValueError("Input file changed during inspection")


def _scan(stream: BinaryIO) -> dict:
    stream.seek(0)
    before = os.fstat(stream.fileno())
    reader = _Reader(stream, before.st_size)
    try:
        reader.read_layout()
    except _FormatError as error:
        reader.findings.append({"kind": error.kind, "location": "header"})
    digest = sha256()
    for chunk in _read_chunks(stream, 0, before.st_size):
        digest.update(chunk)
    _require_unchanged(stream, before)
    return {
        "schema_version": 1,
        "safe": not reader.findings,
        "gguf_version": reader.version,
        "tensor_count": reader.tensor_count,
        "kv_count": reader.kv_count,
        "architecture": reader.architecture,
        "has_chat_template": reader.has_chat_template,
        "findings": reader.findings,
        "sha256": digest.hexdigest(),
        "size_bytes": before.st_size,
    }


def scan_gguf_file(path: Path) -> dict:
    """Return a redacted static scan report. Path and I/O failures propagate."""
    with open_regular_file(local_path(path)) as stream:
        return _scan(stream)


def _replacement_field(template: str | None, endian: str) -> bytes:
    if template is None:
        return b""
    if len(template) > _MAX_STRING:
        raise ValueError("Replacement chat template exceeds the string limit")
    try:
        data = template.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("Replacement chat template is not UTF-8") from None
    if len(data) > _MAX_STRING or any(_text_rules(template, chat_template=True)):
        raise ValueError("Replacement chat template failed static inspection")
    key = _CHAT_TEMPLATE.encode("ascii")
    return struct.pack(endian + "Q", len(key)) + key + struct.pack(endian + "IQ", _STRING, len(data)) + data


def _write_clean_copy(source: BinaryIO, target: BinaryIO, reader: _Reader, layout: _Layout,
                      *, strip_chat_template: bool, replacement_template: str | None) -> None:
    remove_templates = strip_chat_template or replacement_template is not None
    if reader.unsafe_outside_template or (reader.findings and not remove_templates):
        raise ValueError("Source contains findings that chat-template cleanup cannot remove")
    metadata = [field for field in layout.metadata if not (remove_templates and field.chat_template)]
    replacement = _replacement_field(replacement_template, reader.endian)
    target.write(b"GGUF")
    target.write(struct.pack(reader.endian + "IQQ", reader.version, reader.tensor_count,
                             len(metadata) + bool(replacement)))
    for field in metadata:
        for chunk in _read_chunks(source, field.start, field.end - field.start):
            target.write(chunk)
    target.write(replacement)
    for chunk in _read_chunks(source, layout.descriptors_start, layout.descriptors_end - layout.descriptors_start):
        target.write(chunk)
    target.write(b"\x00" * (-target.tell() % layout.alignment))
    for chunk in _read_chunks(source, layout.data_start, reader.size - layout.data_start):
        target.write(chunk)


def build_clean_gguf_copy(src_path: Path, dst_path: Path, *, strip_chat_template: bool = True,
                          replacement_template: str | None = None) -> dict:
    """Publish a verified, exclusive copy and return its scan report.

    A replacement removes all existing templates and becomes the default.
    With stripping disabled and no replacement, existing templates must pass
    inspection. The destination parent must exist and support hard links.
    """
    destination = local_path(dst_path, off_c_drive=True)
    if destination.suffix.lower() != ".gguf":
        raise ValueError("Destination must be a new .gguf file")
    with open_regular_file(local_path(src_path)) as source, open_directory(destination.parent) as parent:
        try:
            parent.stat(destination.name)
        except FileNotFoundError:
            pass
        else:
            raise FileExistsError("Destination already exists")
        before = os.fstat(source.fileno())
        reader = _Reader(source, before.st_size)
        layout = reader.read_layout()
        with parent.private_staging_directory() as staging:
            name = "model.gguf"
            fd = staging.open(name, os.O_CREAT | os.O_EXCL | os.O_RDWR)
            try:
                with os.fdopen(fd, "w+b") as target:
                    _write_clean_copy(source, target, reader, layout, strip_chat_template=strip_chat_template,
                                      replacement_template=replacement_template)
                    target.flush()
                    report = _scan(target)
                    if not report["safe"]:
                        raise ValueError("Staged GGUF failed static inspection")
                    os.fsync(target.fileno())
                _require_unchanged(source, before)
                staging.publish(name, parent, destination.name)
            finally:
                staging.unlink(name)
    return report
