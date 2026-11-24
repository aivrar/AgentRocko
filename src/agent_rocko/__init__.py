"""Agent Rocko package boundary.

Import concrete contracts and runtimes from their owning modules.  The former
pre-1.0 aggregate export module ``legacy_api`` has been removed; normal package
import must not initialize the whole product graph.
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
