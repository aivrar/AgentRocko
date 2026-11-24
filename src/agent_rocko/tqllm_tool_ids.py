"""The reviewed upstream compatibility patch already used by the bundled tqLLM.

The two OpenAI chat serializers must share tqLLM's existing unique-call helper.
Reject a changed source layout rather than rewriting an unfamiliar serializer.
"""
import hashlib
from pathlib import Path

from .bounded_json import read_bounded_bytes

_OLD = b'jstr(out, "call_" + std::to_string(i));'
_NEW = b'jstr(out, adapt::unique_call(std::to_string(i)));'
_INCLUDE = b'#include "api_adapters.hpp"'
# The patch identity covers the exact edits and the fail-closed layout contract.
PATCH_SPEC = b'tqllm-chat-unique-call-v1\n2 serializers\n' + _INCLUDE + b'\n' + _OLD + b'\n' + _NEW + b'\n'
PATCH_SHA256 = hashlib.sha256(PATCH_SPEC).hexdigest()


def apply_tool_id_patch(tree):
    root = Path(tree)
    source = root / 'tools/serve/session.hpp'
    helper = root / 'tools/serve/api_adapters.hpp'
    if any(not path.is_file() or path.is_symlink() for path in (source, helper)):
        raise ValueError('tqLLM tool-ID patch requires the known chat serializer and adapter header')
    raw = read_bounded_bytes(source, max_bytes=2 * 1024**2)
    if b'unique_call(' not in read_bounded_bytes(helper, max_bytes=1024**2):
        raise ValueError('tqLLM no longer supplies its unique tool-call helper; source needs review')
    old_count, new_count = raw.count(_OLD), raw.count(_NEW)
    if (old_count, new_count) not in {(2, 0), (0, 2)}:
        raise ValueError('tqLLM chat serializer changed; unique tool-call IDs need a fresh source review')
    updated = raw.replace(_OLD, _NEW)
    if _INCLUDE not in updated:
        newline = b'\r\n' if b'\r\n' in updated else b'\n'
        anchor = b'#include <vector>' + newline
        if updated.count(anchor) != 1:
            raise ValueError('tqLLM chat includes changed; tool-ID patch was not applied')
        updated = updated.replace(anchor, anchor + _INCLUDE + newline)
    if updated != raw:
        source.write_bytes(updated)
    return {'sha256': PATCH_SHA256, 'changed': updated != raw,
            'source_sha256': hashlib.sha256(updated).hexdigest()}
