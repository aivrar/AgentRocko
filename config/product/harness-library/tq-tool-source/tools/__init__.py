"""Tool module loader. Call tools.load_all() explicitly from startup.

Importing this package no longer auto-discovers tool modules; a plain
`import tools` used to scan the directory and fire @register_tool
decorators for every file, which meant a failing tool (ONNX bindings
missing, playwright absent) silently degraded behaviour before the
bridge had finished booting. Callers that need the tools registered
must now call `tools.load_all()`.

Phase 7.9 notes:
  * Module load order is ALPHABETICAL by filename (see ``sorted(...)``
    in ``load_all``). Tool modules are independent by contract — the
    only cross-module side effect is @register_tool into the global
    registry — so alphabetical order is stable and sufficient. If you
    ever add a module that MUST load after another, don't rename it
    to force the order; migrate to a topological list in this file.
  * Import failures accumulate in ``_failed_modules`` and are exposed
    via ``get_failed_modules()``. ``handle_health`` in
    ``shared/system.py`` surfaces them as ``failed_tools`` in the
    ``/api/health`` response.
"""
import importlib
import pathlib
import logging
import threading

log = logging.getLogger("bridge.tools")

_tool_dir = pathlib.Path(__file__).parent

_failed_modules: list[dict] = []
# Wave 0 C2: modules that imported cleanly but chose NOT to register
# their tools because a runtime prerequisite is missing (e.g.
# browser_tools when the Camoufox Firefox binary isn't fetched yet).
# Parallel to _failed_modules but distinct — the module did load, it
# just doesn't expose tools. Capability banner surfaces both lists so
# the user learns WHY the agent can't browse.
_skipped_modules: list[dict] = []
_loaded = False
_load_lock = threading.Lock()


def load_all() -> None:
    """Discover and import tool modules from two namespaces:
      * ``tools/*.py``           — built-in / hand-authored tools.
      * ``tools/generated/*.py`` — runtime-created tools (create_tool).

    The split (codex_tools_audit Medium #6, 2026-04-29) keeps generated
    artifacts visually separate from the trusted built-in surface.
    Both directories load with the same import semantics so dispatch
    behaviour is identical; the manifest at ``tools/generated/MANIFEST.json``
    tracks provenance for generated tools (creator profile, session,
    sha256, created_at). Generated tools are imported AFTER built-ins
    so a registered name from a generated tool can't shadow a built-in
    that hasn't loaded yet (the registry overwrite-protection in
    ``create_tool`` is the actual guard; this is just defense-in-depth).
    Idempotent — second call is a no-op."""
    global _loaded
    if _loaded:
        return
    with _load_lock:
        if _loaded:
            return
        # 1. Built-in tools (top-level tools/*.py)
        for py_file in sorted(_tool_dir.glob("*.py")):
            if py_file.name.startswith("_"):
                continue
            module_name = f"tools.{py_file.stem}"
            try:
                importlib.import_module(module_name)
            except Exception as e:
                log.error("Failed to load tool %s: %s", module_name, e)
                _failed_modules.append({"module": module_name, "error": str(e)})
        # 2. Generated tools (tools/generated/*.py) — best-effort.
        #    Don't fail bridge boot if a generated tool is broken; just
        #    log + record so the operator can clean it up.
        gen_dir = _tool_dir / "generated"
        if gen_dir.is_dir():
            for py_file in sorted(gen_dir.glob("*.py")):
                if py_file.name.startswith("_"):
                    continue
                module_name = f"tools.generated.{py_file.stem}"
                try:
                    importlib.import_module(module_name)
                except Exception as e:
                    log.error("Failed to load generated tool %s: %s",
                              module_name, e)
                    _failed_modules.append(
                        {"module": module_name, "error": str(e)})
        _loaded = True


def get_failed_modules() -> list[dict]:
    """Return list of tool modules that failed to import."""
    return list(_failed_modules)


def mark_skipped(module: str, reason: str) -> None:
    """Record that a tool module imported cleanly but chose to skip
    @register_tool calls because a runtime prerequisite is missing.
    Called by the module itself (e.g. browser_tools when the Camoufox
    binary isn't installed). Safe to call multiple times — later
    entries overwrite earlier ones for the same module key."""
    entry = {"module": module, "reason": reason}
    for i, existing in enumerate(_skipped_modules):
        if existing.get("module") == module:
            _skipped_modules[i] = entry
            return
    _skipped_modules.append(entry)


def get_skipped_modules() -> list[dict]:
    """Return list of tool modules that imported but skipped registration."""
    return list(_skipped_modules)
