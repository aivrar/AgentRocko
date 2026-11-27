"""UTF-8 history pages sized for the serialized model tool response."""
import json


# Reserve room in the 64 KiB result for the service envelope, coordinates and cursors.
HISTORY_PAGE_BYTES = 60 * 1024
RECALL_DEFAULT_BYTES = 4096
RECALL_MAX_BYTES = 16000


def encoded_size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def fitted_prefix(text, room):
    """The longest character prefix within room bytes after JSON escaping (without quotes)."""
    if encoded_size(text) - 2 <= room:
        return text
    low, high = 0, min(len(text), room)
    while low < high:
        mid = (low + high + 1) // 2
        if encoded_size(text[:mid]) - 2 <= room:
            low = mid
        else:
            high = mid - 1
    return text[:low]


def recall_slice(data, offset, limit):
    if type(limit) is not int or not 4 <= limit <= RECALL_MAX_BYTES:
        raise ValueError(f"recall limit must be between 4 and {RECALL_MAX_BYTES} UTF-8 bytes")
    if type(offset) is not int or not 0 <= offset <= len(data):
        raise ValueError("recall offset is outside the text")
    if offset < len(data) and data[offset] & 0xC0 == 0x80:
        raise ValueError("recall offset must start on a UTF-8 character boundary")
    text = data[offset:offset + limit].decode("utf-8", errors="ignore")
    text = fitted_prefix(text, HISTORY_PAGE_BYTES)
    end = offset + len(text.encode("utf-8"))
    return text, end if end < len(data) else None


def fit_transcript_turn(turn, stream_id):
    """One turn must make progress even when its messages together exceed a page."""
    if encoded_size(turn) <= HISTORY_PAGE_BYTES:
        return turn
    messages = [turn[key] for key in ("user", "assistant", "notification", "saved_work") if turn.get(key)]
    messages.extend(turn.get("media_results", ()))
    messages.extend(turn.get("runtime_results", ()))
    contents = []
    for msg in messages:
        contents.append((msg["content"], "recall" in msg))
        msg["content"] = ""
        msg["recall"] = {"action": "recall", "stream_id": stream_id, "sequence": msg["sequence"], "offset": 0}
    if encoded_size(turn) > HISTORY_PAGE_BYTES - 1024:
        # Derived attachments can themselves exceed the tool budget. Keep message identities and lifecycle.
        for msg in messages:
            extras = [key for key in msg if key not in {"content", "sequence", "occurred_at_ns", "recall"}]
            for key in extras:
                del msg[key]
            if extras:
                msg["omitted_fields"] = extras
        if "follow_ups" in turn:
            del turn["follow_ups"]
            turn["omitted_fields"] = ["follow_ups"]
    # Reserve digits for offsets and divide the remaining escaped-text budget across messages.
    room = HISTORY_PAGE_BYTES - encoded_size(turn) - 12 * len(messages)
    for i, (msg, (content, full_reply)) in enumerate(zip(messages, contents)):
        prefix = fitted_prefix(content, max(0, room // (len(messages) - i)))
        msg["content"] = prefix
        room -= encoded_size(prefix) - 2
        if full_reply:
            continue  # A kept reply may differ from the fitted event. Read it from byte zero.
        if prefix == content:
            del msg["recall"]
        else:
            msg["recall"]["offset"] = len(prefix.encode("utf-8"))
    return turn
