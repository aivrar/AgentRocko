"""Repository-root shim package for agent_rocko.

This package delegates to the maintained implementation under ``src/agent_rocko``.
It exists so that ``python -m agent_rocko`` works from the repository root.
"""

from pathlib import Path

# Keep imports rooted at ``agent_rocko`` while loading maintained modules from
# ``src`` so submodules such as ``agent_rocko.contract_spine`` resolve here.
__path__ = [str(Path(__file__).resolve().parents[1] / "src" / "agent_rocko")]

from src.agent_rocko import *  # noqa: F401,F403,E402
