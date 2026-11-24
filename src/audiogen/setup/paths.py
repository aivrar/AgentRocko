"""Stable render constants for the AR-owned VME audio core.

Donor filesystem, venv, download, and bridge paths are deliberately excluded.
AR application services supply temporary storage and publish only through the
product artifact store.
"""

SAMPLE_RATE = 44_100

__all__ = ["SAMPLE_RATE"]
