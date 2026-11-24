"""Provider-neutral external account connectors (TQ donor transfer).

Account authorization is separate from agent tools: tokens live only in AR's
encrypted connector vault, while SQLite stores safe connection metadata,
policy and audit records.
"""

from .runtime import ConnectorManager

__all__ = ["ConnectorManager"]
