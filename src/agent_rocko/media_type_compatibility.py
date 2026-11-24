"""Narrow label compatibility for already verified, identical media bytes.

This is not a codec detector or an input/output allowlist. Callers must still
verify content identity, size, signatures and their own accepted media types.
"""


_AUDIO_ALIAS_GROUPS = (
    frozenset({'audio/ogg', 'audio/opus'}),
    frozenset({'audio/wav', 'audio/x-wav'}),
    frozenset({'audio/flac', 'audio/x-flac'}),
)


def same_verified_media_type(stored: str, incoming: str) -> bool:
    return stored == incoming or any(
        stored in group and incoming in group for group in _AUDIO_ALIAS_GROUPS
    )
