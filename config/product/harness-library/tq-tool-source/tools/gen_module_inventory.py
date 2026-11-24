"""AR-6 (doc-drift half): generate a module inventory from the REAL tree so it
can't silently drift like the removed hand-maintained module breakdown did.

Classification is COMPUTED (not hand-assigned, which is what drifted):
  - ``integrated``  — reachable from an application runtime surface, including
                      the tool, shared-service, and remote-runtime packages.
  - ``entrypoint``  — an intentionally direct ``python -m`` service surface.
  - ``standalone``  — not reachable by either route (a genuine review target).

This is a deliberately honest classification derived from actual references rather
than fuzzy core/integrated/experimental/data labels that need human judgment
(getting one wrong is a gap — see AR-3, where the audit's hand-labeled periphery
list had gone stale). Granular tagging is left to human curation on top of this
accurate base. Re-run ``python -m tools.gen_module_inventory`` to refresh.
"""
from __future__ import annotations

import ast
from functools import lru_cache
import pathlib

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_AGENT = _ROOT / "agent"
_PROFILES = _AGENT / "profiles"

# Entry-point roots: the HTTP server + the agent/orchestrator entry modules.
# Reachability is the TRANSITIVE import closure from these (a depth-1 scan
# mislabels modules reached only via an intermediate, e.g. strategy_base via
# the topologies — see the AR-3 stale-list lesson).
_ROOTS = ("bridge_agent", "agent_loop", "agent_orchestrator")
_ROOT_FILES = (_ROOT / "bridge.py",)
_RUNTIME_REFERENCE_DIRS = (
    _ROOT / "tools",
    _ROOT / "shared",
    _ROOT / "remote_api",
    _ROOT / "tq_coding",
    _ROOT / "tq_eval",
    _ROOT / "tq_kernel",
    _ROOT / "tq_runtime",
    _ROOT / "vllm_services",
)
_DIRECT_ENTRYPOINTS = {"agent_mcp_server", "native_delegation_mcp_server"}

# `from agent.<mod> import …`, `import agent.<mod>`, `from agent import <mod>`.
def list_modules() -> list[str]:
    """Stem names of every agent/*.py module (sorted, excludes __init__)."""
    return sorted(
        p.stem for p in _AGENT.glob("*.py") if p.name != "__init__.py")


def list_profiles() -> list[str]:
    return sorted(p.stem for p in _PROFILES.glob("*.md"))


def _module_src(stem: str) -> str:
    try:
        return (_AGENT / f"{stem}.py").read_text(encoding="utf-8")
    except OSError:
        return ""


def _agent_imports(
    src: str, valid: set[str], *, relative_to_agent: bool = False,
) -> set[str]:
    """Return statically imported top-level ``agent`` module stems.

    Agent modules normally use relative imports (``from .foo import bar``),
    while bridge/runtime surfaces use absolute ``agent.foo`` imports.  The old
    regex recognized only the latter and therefore reported live modules as
    standalone.  Parsing the syntax tree handles aliases, parenthesized
    imports, and both import styles without matching comments or strings.
    """
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return set()
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("agent."):
                    found.add(alias.name.split(".", 2)[1])
        elif isinstance(node, ast.ImportFrom):
            module = str(node.module or "")
            if node.level == 0 and module.startswith("agent."):
                found.add(module.split(".", 2)[1])
            elif node.level == 0 and module == "agent":
                found.update(alias.name.split(".", 1)[0] for alias in node.names)
            elif relative_to_agent and node.level == 1:
                if module:
                    found.add(module.split(".", 1)[0])
                else:
                    found.update(alias.name.split(".", 1)[0] for alias in node.names)
    return {m for m in found if m in valid}


def _registers_tool(stem: str) -> bool:
    src = _module_src(stem)
    return "@register_tool" in src or "register_tool(" in src


def _reachable_closure() -> set[str]:
    """Transitive import closure of agent modules from the entry roots
    (+ bridge.py's imports). A module that registers a tool is also reachable
    (the registry is an entry surface)."""
    valid = set(list_modules())
    # Build the import graph over agent modules.
    graph = {
        m: _agent_imports(
            _module_src(m), valid, relative_to_agent=True,
        )
        for m in valid
    }
    # Seed: the roots themselves + whatever an application runtime surface
    # imports from agent/.  The earlier agent-only graph missed lazy imports
    # from tools/browser_tools.py, tools/builtin.py, shared schedulers, and
    # remote native-runtime adapters, falsely labelling live modules as dead.
    seed = {r for r in _ROOTS if r in valid}
    for rf in _ROOT_FILES:
        try:
            seed |= _agent_imports(rf.read_text(encoding="utf-8"), valid)
        except OSError:
            pass
    for directory in _RUNTIME_REFERENCE_DIRS:
        if not directory.is_dir():
            continue
        for source_path in directory.rglob("*.py"):
            if "__pycache__" in source_path.parts:
                continue
            try:
                seed |= _agent_imports(
                    source_path.read_text(encoding="utf-8"), valid)
            except OSError:
                pass
    seed |= {m for m in valid if _registers_tool(m)}
    # BFS over the import graph.
    reachable, stack = set(), list(seed)
    while stack:
        m = stack.pop()
        if m in reachable:
            continue
        reachable.add(m)
        stack.extend(graph.get(m, ()) - reachable)
    return reachable


@lru_cache(maxsize=1)
def build_inventory() -> dict:
    reachable = _reachable_closure()
    modules = {
        module: (
            "integrated" if module in reachable else
            "entrypoint" if module in _DIRECT_ENTRYPOINTS else
            "standalone"
        )
        for module in list_modules()
    }
    return {"modules": modules, "profiles": list_profiles()}


def classify_module(module_stem: str) -> str:
    return build_inventory()["modules"].get(module_stem, "standalone")


def render_markdown(inv: dict | None = None) -> str:
    inv = inv or build_inventory()
    modules = inv["modules"]
    integrated = sorted(m for m, c in modules.items() if c == "integrated")
    entrypoints = sorted(m for m, c in modules.items() if c == "entrypoint")
    standalone = sorted(m for m, c in modules.items() if c == "standalone")
    lines = [
        "# Agent Module Inventory (generated)",
        "",
        "_Generated by `tools/gen_module_inventory.py` from the live tree — "
        "do not hand-edit; re-run to refresh. Classification is computed from "
        "actual references (see the module docstring)._",
        "",
        f"- agent modules: **{len(modules)}** "
        f"({len(integrated)} integrated, {len(entrypoints)} direct entrypoints, "
        f"{len(standalone)} standalone)",
        f"- profiles: **{len(inv['profiles'])}**",
        "",
        "## Integrated modules (reachable via an application runtime)",
        "",
    ]
    lines += [f"- `{m}`" for m in integrated]
    lines += [
        "",
        "## Direct service entrypoints",
        "",
        "_Invoked deliberately as `python -m agent.<module>` rather than "
        "imported by the bridge runtime._",
        "",
    ]
    lines += [f"- `{m}`" for m in entrypoints]
    lines += [
        "",
        "## Standalone modules (no detected application-runtime reference)",
        "",
        "_Either genuinely experimental, reached only via a dynamic/indirect "
        "path the static scan misses, or pure library/data modules. Review "
        "before quarantining._",
        "",
    ]
    lines += [f"- `{m}`" for m in standalone]
    lines += ["", "## Profiles", ""]
    lines += [f"- `{p}`" for p in inv["profiles"]]
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    out = _ROOT / "app_modules_inventory.md"
    out.write_text(render_markdown(), encoding="utf-8", newline="\n")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
