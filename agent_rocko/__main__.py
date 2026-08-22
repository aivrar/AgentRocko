"""Repository-root shim entry point for ``python -m agent_rocko``.

Delegates to the maintained ``src.agent_rocko`` implementation so that the
repository-root module behaves identically to the real package.
"""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
