"""Format labels for rejected CLI JSON; never keep source or field values."""
import json

from .bounded_json import loads_bounded_json

_KEYS = frozenset(('text', 'content', 'final_response', 'result', 'response', 'message', 'item',
    'structured_output', 'structuredOutput', 'output', 'status', 'type', 'usage', 'model',
    'stopReason', 'finish_reason', 'finishReason', 'data', 'error', 'errors', 'success'))
_PATH_PARTS = _KEYS | {'assistant_content'}
_MAX_BYTES = 16 * 1024


def document_key_labels(value):
    """Only known protocol key names can leave the parser, at most16."""
    return tuple(sorted(key for key in value if key in _KEYS)[:16])


def _json_value_count(text, limit=8):
    """How many JSON values sit one after another at the start of text, at most limit."""
    decoder, index, count = json.JSONDecoder(), 0, 0
    while count < limit:
        while index < len(text) and text[index].isspace():
            index += 1
        if index >= len(text):
            break
        try:
            _, index = decoder.raw_decode(text, index)
        except (ValueError, RecursionError):
            break
        count += 1
    return count


def rejected_json_observation(content, *, json_failure, source_field=None, document_keys=()):
    if json_failure not in {'not_strict', 'not_object'}:
        raise ValueError('Invalid JSON failure label')
    # Paths come from fixed parser selectors; never accept arbitrary key text.
    path = source_field if (isinstance(source_field, str) and len(source_field) <= 96
        and all(part.removesuffix('[]') in _PATH_PARTS for part in source_field.split('.'))) else None
    result = {'json_failure': json_failure, 'content_shape': 'other', 'source_field': path,
              'document_keys': sorted(set(document_keys).intersection(_KEYS))[:16]}
    text = content.strip()
    if not text:
        result['content_shape'] = 'empty'
        return result
    if text.startswith('```'):
        result['content_shape'] = 'fenced'
        return result
    try:
        encoded = text.encode('utf-8')
    except UnicodeError:
        result['content_shape'] = 'invalid_unicode'
        return result
    if len(encoded) > _MAX_BYTES:
        result['content_shape'] = 'too_large_to_classify'
        return result
    try:
        value = loads_bounded_json(encoded, max_bytes=_MAX_BYTES)
    except (ValueError, UnicodeError, RecursionError):
        duplicate = False
        def pairs(items):
            nonlocal duplicate
            seen = set()
            for key, _ in items:
                if key in seen:
                    duplicate = True
                seen.add(key)
            return dict(items)
        def constant(_):
            raise ValueError('Non-finite JSON constant')
        try:
            first, end = json.JSONDecoder(object_pairs_hook=pairs, parse_constant=constant).raw_decode(text)
        except (ValueError, RecursionError):
            result['content_shape'] = 'leading_text' if text[0] not in '{[' else 'malformed'
        else:
            result['content_shape'] = 'duplicate_key' if duplicate else 'trailing_text' if text[end:].strip() else 'other'
            if result['content_shape'] == 'trailing_text':
                # Only a label: a second JSON value means a second reply was joined on, not prose.
                tail = text[end:].strip()
                if tail.startswith('```'):
                    result['trailing'] = 'fence'
                else:
                    try:
                        second, _ = json.JSONDecoder().raw_decode(tail)
                        result['trailing'] = 'json'
                        # A count and a label only: how many values were joined, and whether the next one repeats
                        # the first. An exact repeat is the one case where taking the first value loses nothing.
                        result['trailing_values'] = _json_value_count(text)
                        result['trailing_repeat'] = ('exact' if second == first else 'same_keys'
                            if isinstance(first, dict) and isinstance(second, dict) and set(first) == set(second)
                            else 'different')
                    except (ValueError, RecursionError):
                        result['trailing'] = 'text'
    else:
        if isinstance(value, str):
            result['content_shape'] = 'json_string'
        elif not isinstance(value, dict):
            result['content_shape'] = 'non_object'
    return result
