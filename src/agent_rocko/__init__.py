"""Agent Rocko package boundary.

Import concrete contracts and runtimes from their owning modules.  The former
pre-1.0 aggregate export surface remains available explicitly as
``agent_rocko.legacy_api`` for migration and qualification, but normal package
import must not initialize the whole product graph.
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
