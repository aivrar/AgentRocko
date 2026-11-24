"""Compatibility exports for Agent Rocko's singular TTS profile authority.

The retained donor remains inert under ``config/product/donor-source``. The
live private engine and public static preflight share the exact AR-owned
profiles so generation cannot drift from the defaults shown to callers.
"""

from agent_rocko.tts_static_planning import (
    TTS_AUDIO_PROFILES as PROFILES,
    TTS_TEXT_LIMITS as TEXT_LIMITS,
)


__all__ = ["PROFILES", "TEXT_LIMITS"]
