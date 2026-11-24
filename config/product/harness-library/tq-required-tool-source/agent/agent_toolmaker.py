"""Layer 9: Tool Maker + Skills — runtime tool creation and reusable skill capture.
Agent creates new tools by writing Python files, and captures successful patterns as skills.
Round 4: Added agent-backed tools, fix_skill, derive_skill, auto_capture_skill.

Phase 5.5: tool creation is disabled by default and requires the env gate
``TQ_TOOLMAKER_ENABLE=1`` to be set. Even when enabled, candidate code is
validated in a subprocess (import probe) before the parent process loads
it via ``exec_module``. The audit flagged the substring "@register_tool"
check as trivially bypassable; a real AST scan now replaces it.
"""
import ast
import copy
import importlib
import importlib.util
import json
import logging
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

from shared.system import atomic_write_json

log = logging.getLogger("bridge.agent_toolmaker")


# ── Per-name mutation lock ────────────────────────────────────
#
# create_tool / delete_tool both touch the same on-disk file and the
# same registry key. Without coordination, two threads racing on the
# same name can interleave file write + exec_module + remove in ways
# that leave a half-written .py or a registered-but-unfindable
# handler. Two callers asking to create different names don't
# conflict — the lock is per-name, not global.
#
# The dict itself is guarded by ``_NAME_LOCKS_GUARD`` because lazy
# Lock creation isn't thread-safe (two readers could both see "no
# lock for name X yet" and create separate Lock objects, defeating
# the point). The inner Lock is what callers actually acquire.
_NAME_LOCKS_GUARD = threading.Lock()
_NAME_LOCKS: dict[str, threading.Lock] = {}


def _get_name_lock(name: str) -> threading.Lock:
    """Return the per-name lock for ``name``, creating it lazily under
    the dict guard. Callers acquire the returned lock for the duration
    of any create / delete operation that touches the matching tool
    file or registry entry."""
    with _NAME_LOCKS_GUARD:
        lock = _NAME_LOCKS.get(name)
        if lock is None:
            lock = threading.Lock()
            _NAME_LOCKS[name] = lock
        return lock

# ── Paths ─────────────────────────────────────────────────────

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_APP_DIR = os.path.dirname(_SCRIPT_DIR)  # parent of agent/ = app root
TOOLS_DIR = os.path.join(_APP_DIR, "tools")  # root tools/ package (auto-discovered)
# codex_tools_audit Medium #6 (2026-04-29) — generated tools live in
# their own namespace so they're operationally separable from
# built-ins. Auto-created on first create_tool if missing.
GENERATED_TOOLS_DIR = os.path.join(TOOLS_DIR, "generated")
SKILLS_DIR = os.path.join(_SCRIPT_DIR, "skills")
CURATED_SKILLS_DIR = os.path.join(_SCRIPT_DIR, "curated_skills")
_SKILL_CATALOG_LOCK = threading.RLock()
_SKILL_CATALOG_CACHE = None
_SKILL_CATALOG_SIGNATURE = None

# Protected tool files that cannot be deleted
_PROTECTED_FILES = {"__init__.py", "builtin.py", "web.py", "model_query.py",
                    "bridge_tools.py", "memory_tools.py"}

# Phase 5.5 gate. Toolmaker is OFF by default — set TQ_TOOLMAKER_ENABLE=1
# to allow agent-authored code execution in the bridge process.
_TOOLMAKER_ENABLE_ENV = "TQ_TOOLMAKER_ENABLE"

# Subprocess probe time cap. A candidate whose module-level code takes
# longer than this either hangs or does heavy work at import time — both
# are reasons to reject.
_PROBE_TIMEOUT_S = 10


def _toolmaker_enabled() -> bool:
    """Read the env gate at call time (not import time) so toggling the
    flag in a running dev environment takes effect immediately."""
    return os.environ.get(_TOOLMAKER_ENABLE_ENV, "") == "1"


def _toolmaker_allowed_for_profile() -> tuple[bool, str]:
    """Profile-level gate for toolmaker mutation tools (codex_tools_audit
    High finding 2026-04-29). Allow paths in priority order:

      1. ``TQ_ALLOW_TOOLMAKER_MANAGEMENT=1`` env (global operator opt-in)
      2. Active profile sets ``allow_toolmaker_management: true`` in YAML

    Otherwise refuse — autonomous chat profiles should not be able to
    write Python files into the bridge process at runtime, even when
    the env-level ``TQ_TOOLMAKER_ENABLE`` is set for legitimate
    operator workflows. Mirrors ``agent_plugins._plugin_management_allowed``.
    """
    if os.environ.get("TQ_ALLOW_TOOLMAKER_MANAGEMENT", "0").strip() == "1":
        return True, "TQ_ALLOW_TOOLMAKER_MANAGEMENT=1"
    try:
        from agent.agent_context import get_profile
        profile_name = get_profile()
    except Exception:  # noqa: BLE001
        profile_name = ""
    if not profile_name:
        return False, ("no profile context (set "
                       "TQ_ALLOW_TOOLMAKER_MANAGEMENT=1 or call from a "
                       "profile that sets allow_toolmaker_management: true)")
    try:
        from agent.agent_profile import get_registry
        profile = get_registry().get(profile_name)
        if profile is None:
            return False, f"profile {profile_name!r} not in registry"
        if getattr(profile, "allow_toolmaker_management", False):
            return True, f"profile {profile_name!r} opted in"
        return False, (
            f"profile {profile_name!r} did not opt in "
            "(set allow_toolmaker_management: true in profile YAML, "
            "or TQ_ALLOW_TOOLMAKER_MANAGEMENT=1)")
    except Exception as e:  # noqa: BLE001
        return False, f"profile lookup failed: {e}"


def _has_register_tool_decorator(tree: ast.AST) -> bool:
    """Walk the AST for a function/async-function carrying a decorator
    whose invocation resolves to ``register_tool``. Catches:
        @register_tool(...)
        @register_tool
        @agent_tools.register_tool(...)
        @some_alias  # if the alias is itself imported as register_tool
    False positives are fine; substring bypasses are not.
    """
    def _is_register_tool(dec: ast.AST) -> bool:
        if isinstance(dec, ast.Name):
            return dec.id == "register_tool"
        if isinstance(dec, ast.Call):
            return _is_register_tool(dec.func)
        if isinstance(dec, ast.Attribute):
            return dec.attr == "register_tool"
        return False

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                if _is_register_tool(dec):
                    return True
    return False


def _extract_registered_names(tree: ast.AST) -> list[str]:
    """Pull the first positional or ``name=`` keyword argument of every
    ``@register_tool(...)`` decorator in ``tree``. Returns the list of
    string-literal names; non-literal names (variables, f-strings, etc.)
    are surfaced as ``"<dynamic>"`` so the caller can reject them rather
    than silently accepting code that decides its registry key at runtime.

    This exists because the gate originally only checked that *some*
    decorator was present (``_has_register_tool_decorator``). It did
    NOT check what name the decorator registered under — a candidate
    written as ``tools/harmless.py`` could carry
    ``@register_tool("read_file", ...)`` and silently overwrite a
    trusted built-in at registry mutate time. See codex_tools_audit.md
    Critical finding (2026-04-29)."""

    def _is_register_tool(dec: ast.AST) -> bool:
        if isinstance(dec, ast.Name):
            return dec.id == "register_tool"
        if isinstance(dec, ast.Call):
            return _is_register_tool(dec.func)
        if isinstance(dec, ast.Attribute):
            return dec.attr == "register_tool"
        return False

    names = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            if not _is_register_tool(dec):
                continue
            if not isinstance(dec, ast.Call):
                # ``@register_tool`` (no args) — nothing to extract; the
                # decorator picks up the function name. Treat as dynamic.
                names.append("<dynamic>")
                continue
            extracted = None
            if dec.args:
                first = dec.args[0]
                if isinstance(first, ast.Constant) and isinstance(first.value, str):
                    extracted = first.value
            if extracted is None:
                for kw in dec.keywords:
                    if kw.arg == "name" and isinstance(kw.value, ast.Constant) \
                            and isinstance(kw.value.value, str):
                        extracted = kw.value.value
                        break
            names.append(extracted if extracted is not None else "<dynamic>")
    return names


def _subprocess_validate(code: str, name: str) -> tuple[bool, str]:
    """Import-probe ``code`` in a clean subprocess under
    ``_PROBE_TIMEOUT_S``. Returns ``(ok, reason)``. ``ok`` means the
    module loads cleanly AND exposes at least one @register_tool-decorated
    callable after import.

    A successful probe does NOT prove the tool is safe — a malicious tool
    can import ``os`` cleanly at module level and pass. The probe catches
    accidental breakage and the common failure modes (infinite loops,
    crashes, typos). The env gate is the real safety net; this is
    defense-in-depth.
    """
    # TT-09: write the probe to the system temp dir, NOT the live tools/
    # package, so a transient probe file can't be picked up by a concurrent
    # discover()/import or pollute the generated-tools namespace. The probe
    # is loaded below by absolute path via spec_from_file_location (fixed
    # module name '_probe_mod'), and PYTHONPATH includes _APP_DIR, so package
    # imports inside the candidate (`from agent...`/`from tools...`) still
    # resolve identically regardless of the probe file's directory.
    tmp = tempfile.NamedTemporaryFile(
        mode="w", suffix=".py", prefix=f"_probe_{name}_",
        dir=None, delete=False, encoding="utf-8",
    )
    try:
        tmp.write(code)
        tmp.close()
        # Stub ``agent.agent_tools`` and its ``register_tool`` decorator
        # in the probe subprocess so the candidate doesn't need to load
        # the full bridge module graph (~150ms of import time at cold
        # start). The stub preserves the decorator's observable side
        # effect — setting ``_tool_name`` on the wrapped function — so
        # the post-import check ("found at least one @register_tool
        # decorated callable") still fires correctly. With the stub:
        #   probe ~ 50ms (interpreter startup + tmp file import)
        # vs.
        #   probe ~ 290ms (cold import of agent_tools dragging in the
        #                  whole agent_loop / bridge_agent dep tree)
        # — measured during the profile-create regression investigation.
        probe_src = (
            "import sys, types, importlib.util\n"
            "stub = types.ModuleType('agent.agent_tools')\n"
            "def _register_tool(name=None, *a, **kw):\n"
            "    def _decorator(fn):\n"
            "        fn._tool_name = name if isinstance(name, str) else getattr(fn, '__name__', '')\n"
            "        return fn\n"
            "    if callable(name) and not isinstance(name, str):\n"
            "        # Bare @register_tool (no args) — name IS the function.\n"
            "        fn = name\n"
            "        fn._tool_name = getattr(fn, '__name__', '')\n"
            "        return fn\n"
            "    return _decorator\n"
            "stub.register_tool = _register_tool\n"
            "agent_pkg = types.ModuleType('agent')\n"
            "agent_pkg.agent_tools = stub\n"
            "sys.modules['agent'] = agent_pkg\n"
            "sys.modules['agent.agent_tools'] = stub\n"
            f"spec = importlib.util.spec_from_file_location('_probe_mod', {tmp.name!r})\n"
            "mod = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(mod)\n"
            "found = any(\n"
            "    callable(getattr(mod, n, None)) and hasattr(getattr(mod, n, None), '_tool_name')\n"
            "    for n in dir(mod)\n"
            ")\n"
            "sys.exit(0 if found else 2)\n"
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = _APP_DIR + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        try:
            # ``-S`` skips ``site`` initialization (~30-50ms saved on
            # cold cache). Safe here because the probe doesn't need
            # any site packages — it imports stdlib + the candidate.
            result = subprocess.run(
                [sys.executable, "-S", "-c", probe_src],
                env=env, cwd=_APP_DIR,
                capture_output=True, text=True,
                timeout=_PROBE_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired:
            return False, f"probe timed out after {_PROBE_TIMEOUT_S}s"
        if result.returncode == 0:
            return True, "probe passed"
        if result.returncode == 2:
            return False, "probe imported cleanly but no @register_tool decorator found on any function"
        stderr = (result.stderr or "")[:400].strip()
        return False, f"probe failed (rc={result.returncode}): {stderr or 'no stderr'}"
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass


# ── Tool Creation ─────────────────────────────────────────────

def create_tool(name, description, code):
    """Create a new tool by writing a Python file to tools/ and registering it.

    Phase 5.5 gate order:
      0. Env gate ``TQ_TOOLMAKER_ENABLE=1`` — deny-by-default.
      1. Name + protected-file validation.
      2. Syntax-level ``compile()`` check.
      3. AST scan for @register_tool decorator (not substring).
      4. Subprocess import-probe — under 10s, module must load and expose
         at least one @register_tool callable.
      5. Write file and load in-parent via ``exec_module``.
      6. On parent load failure: restore old module and delete new file.
    """
    log.info("TOOL_CREATE name=%s desc=%s code=%d chars", name, description[:60], len(code))

    if not _toolmaker_enabled():
        log.warning("TOOL_CREATE denied: %s is not set", _TOOLMAKER_ENABLE_ENV)
        return {
            "status": "error",
            "message": (
                f"Tool creation disabled. Set {_TOOLMAKER_ENABLE_ENV}=1 "
                "to enable agent-authored tools in this bridge process."
            ),
        }

    # Profile-level gate (codex_tools_audit High, 2026-04-29). The env
    # gate above is the operator trust mode; this gate ensures even
    # when toolmaker is enabled, only profiles that opted in can author
    # tools. Default and most profiles will fail this check.
    allowed, reason = _toolmaker_allowed_for_profile()
    if not allowed:
        log.warning("TOOL_CREATE denied by profile gate: %s", reason)
        return {
            "status": "error",
            "message": f"Tool creation refused by profile gate: {reason}",
        }

    # Validate name
    if not re.match(r'^[a-z][a-z0-9_]{1,48}$', name):
        return {"status": "error", "message": "Tool name must be lowercase alphanumeric with underscores, 2-49 chars"}

    filename = f"{name}.py"
    if filename in _PROTECTED_FILES:
        return {"status": "error", "message": f"Cannot overwrite protected tool file: {filename}"}

    # codex_tools_audit Medium #6 (2026-04-29): generated tools live
    # in tools/generated/ to keep them visually + operationally
    # separate from the trusted built-in surface in tools/. Auto-create
    # the directory + package marker on the very first create_tool call
    # so a fresh repo doesn't need any setup step.
    try:
        os.makedirs(GENERATED_TOOLS_DIR, exist_ok=True)
        init_py = os.path.join(GENERATED_TOOLS_DIR, "__init__.py")
        if not os.path.exists(init_py):
            # Bare __init__.py is fine — the canonical one is committed
            # but a fresh runtime that lost it can still operate.
            with open(init_py, "w", encoding="utf-8") as f:
                f.write("# Runtime-created tools; see manifest.py for provenance.\n")
    except OSError as e:
        log.error("TOOL_CREATE could not create generated dir: %s", e)
        return {"status": "error",
                "message": f"Failed to ensure generated tools dir: {e}"}

    filepath = os.path.join(GENERATED_TOOLS_DIR, filename)

    # 1. Syntax check
    try:
        tree = ast.parse(code, filename=f"<tool:{name}>")
        compile(tree, f"<tool:{name}>", "exec")
    except SyntaxError as e:
        log.warning("TOOL_CREATE syntax error: %s", e)
        return {"status": "error", "message": f"Syntax error: {e}"}

    # 2. AST-level check for @register_tool decorator. Replaces the old
    # substring test that a comment like ``# register_tool pattern`` would
    # satisfy. Known limitation: a decorator aliased under a new name
    # still passes the probe but not this check — documented in module
    # docstring and phase5_complete.md.
    if not _has_register_tool_decorator(tree):
        return {
            "status": "error",
            "message": "Code must carry an @register_tool decorator on at least one function definition",
        }

    # 2b. Decorator-name binding (codex_tools_audit Critical, 2026-04-29).
    # Without this, candidate code written as ``tools/{name}.py`` could
    # silently register under any string the agent put in the decorator
    # — including the names of trusted built-ins (read_file, shell_exec,
    # create_tool itself), inheriting their permission posture and
    # routing existing tool calls to attacker-authored handlers.
    registered_names = _extract_registered_names(tree)
    if not registered_names:
        return {
            "status": "error",
            "message": "Could not extract any @register_tool names from the AST",
        }
    if "<dynamic>" in registered_names:
        return {
            "status": "error",
            "message": (
                "@register_tool name must be a string literal — dynamic "
                "names (variables, f-strings, computed expressions) are "
                "rejected so the registry key matches the requested tool name."
            ),
        }
    if len(registered_names) > 1:
        return {
            "status": "error",
            "message": (
                f"create_tool registers exactly one tool per call; the "
                f"submitted code declares {len(registered_names)} "
                f"@register_tool decorators ({sorted(set(registered_names))}). "
                "Split into separate create_tool calls."
            ),
        }
    if registered_names[0] != name:
        return {
            "status": "error",
            "message": (
                f"@register_tool name {registered_names[0]!r} does not "
                f"match the requested tool name {name!r}. The decorator "
                "name must equal the create_tool ``name`` argument so the "
                "registry key cannot silently shadow another tool."
            ),
        }
    # 2c. (TT-03) The overwrite-occupancy check moved INSIDE the per-name lock
    # below — running it here (before the lock) was a TOCTOU: two threads
    # creating the same name could both observe "free", then both write +
    # register. The atomic check+write+register now lives under ``name_lock``.

    # 3. Subprocess import-probe before the parent process loads anything.
    probe_ok, probe_reason = _subprocess_validate(code, name)
    if not probe_ok:
        log.warning("TOOL_CREATE subprocess probe rejected %s: %s", name, probe_reason)
        return {"status": "error", "message": f"Validation failed: {probe_reason}"}

    # 4 & 5. Write the file + import to register, both under the
    # per-name lock. Two threads racing on the same name would
    # otherwise interleave file write + exec_module + remove. Different
    # names don't contend (per-name lock). Acquired AFTER the cheap
    # gates so concurrent same-name attempts at least surface their
    # validation errors quickly.
    name_lock = _get_name_lock(name)
    with name_lock:
        # TT-03: occupancy check INSIDE the lock so check+write+register is
        # atomic per name. Hot-reload of the same tool from our own module
        # path is allowed; overwriting a foreign registry entry is refused.
        try:
            from agent.agent_tools import registry as _registry
            existing_entry = _registry.get(name)
        except Exception:  # noqa: BLE001
            existing_entry = None
        if existing_entry is not None:
            existing_handler = getattr(existing_entry, "handler", None)
            existing_module = getattr(existing_handler, "__module__", "") or ""
            if existing_module not in (f"tools.{name}", f"tools.generated.{name}"):
                return {
                    "status": "error",
                    "message": (
                        f"Tool name {name!r} already registered (handler from "
                        f"module {existing_module!r}). create_tool refuses to "
                        "overwrite a registry entry it didn't author. Pick a "
                        "different name."
                    ),
                }
        try:
            with open(filepath, "w", encoding="utf-8") as f:
                f.write(code)
            # Bump mtime past any cached pyc entry so SourceFileLoader
            # actually re-reads the file. Without this, two
            # create_tool calls for the same name within the same
            # filesystem-mtime second (1-sec granularity on ext4)
            # cause exec_module to return the FIRST call's compiled
            # bytecode for the SECOND call — so file content updates
            # but the registered handler stays at the first version.
            # Reproduced by sequential create calls before this fix landed.
            try:
                cur_mtime = os.path.getmtime(filepath)
                bumped = max(cur_mtime + 1.0, time.time() + 1.0)
                os.utime(filepath, (bumped, bumped))
            except OSError as e:
                log.debug("TOOL_CREATE mtime bump failed (best-effort): %s", e)
            # Also drop any cached pyc for this module, so even if
            # the parent process wrote a __pycache__ entry on a
            # prior load the next exec_module recompiles from
            # source. Belt + suspenders.
            try:
                pycache_dir = os.path.join(
                    os.path.dirname(filepath), "__pycache__")
                if os.path.isdir(pycache_dir):
                    for f in os.listdir(pycache_dir):
                        if f.startswith(name + ".") and f.endswith(".pyc"):
                            try:
                                os.unlink(os.path.join(pycache_dir, f))
                            except OSError:
                                pass
            except OSError:
                pass
            log.info("TOOL_CREATE wrote %s (%d bytes)", filepath, len(code))
        except OSError as e:
            log.error("TOOL_CREATE write failed: %s", e)
            return {"status": "error", "message": f"Failed to write file: {e}"}

        # Import to trigger registration
        try:
            module_name = f"tools.generated.{name}"
            # Hot-reload should also catch legacy tools imported from the
            # flat tools/{name} layout that predates the generated/ split.
            old_module = sys.modules.get(module_name) \
                or sys.modules.get(f"tools.{name}")

            if old_module is not None:
                # Hot-reload: deregister old tools first, but keep old
                # module until new import succeeds
                from agent.agent_tools import registry
                old_tool_names = []
                for attr_name in dir(old_module):
                    obj = getattr(old_module, attr_name, None)
                    if callable(obj) and hasattr(obj, "_tool_name"):
                        old_tool_names.append(obj._tool_name)
                for tool_name in old_tool_names:
                    registry.deregister(tool_name)

            # Attempt the import — only update sys.modules on success
            spec = importlib.util.spec_from_file_location(module_name, filepath)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            # Success — now safe to replace the old module
            sys.modules[module_name] = mod
            log.info("TOOL_CREATE imported and registered: %s", module_name)
        except Exception as e:  # noqa: BLE001 — exec_module runs operator-supplied
            # tool code; full failure surface is unbounded (any
            # module-level exception during import). Capture and roll
            # back to the old module.
            log.error("TOOL_CREATE import failed: %s — keeping old module", e)
            # Restore old module's tool registrations if we deregistered them
            if old_module is not None:
                try:
                    sys.modules[module_name] = old_module
                    importlib.reload(old_module)
                    log.info("TOOL_CREATE restored old module: %s", module_name)
                except (ImportError, OSError, AttributeError) as restore_err:
                    log.error("TOOL_CREATE failed to restore old module: %s", restore_err)
            # Clean up the broken file
            try:
                os.remove(filepath)
            except OSError:
                pass
            return {"status": "error", "message": f"Import/registration failed: {e}"}

    # codex_tools_audit Medium #6 (2026-04-29) — record provenance in
    # the manifest so operators can later see who created each
    # generated tool, when, from which session, and verify the source
    # hash matches the on-disk file. Best-effort: a manifest write
    # failure must NOT undo the registration that just succeeded.
    try:
        from tools.generated.manifest import upsert_manifest_entry
        from agent.agent_context import get_profile, get_session_id
        try:
            profile_name = get_profile()
        except Exception:  # noqa: BLE001
            profile_name = ""
        try:
            session_id = get_session_id()
        except Exception:  # noqa: BLE001
            session_id = ""
        # Pull the registered category from the registry so we record
        # what actually ran, not what the agent claimed in the prompt.
        category = "general"
        try:
            from agent.agent_tools import registry as _reg
            entry = _reg.get(name)
            if entry is not None:
                category = getattr(entry, "category", "general") or "general"
        except Exception:  # noqa: BLE001
            pass
        upsert_manifest_entry(
            name=name,
            registered_names=[name],
            source=code,
            category=category,
            created_by_profile=profile_name or "",
            created_by_session=session_id or "",
        )
    except Exception as e:  # noqa: BLE001
        log.warning("TOOL_CREATE manifest update failed (registration still ok): %s", e)

    return {"status": "ok", "message": f"Tool '{name}' created and registered", "file": filepath}


def test_tool(name, test_code):
    """Test a tool by running test code in a subprocess.
    Returns dict with status, stdout, stderr.

    (bug: TQ_TOOLMAKER_ENABLE gate missing — audit 2026-04-19.
    ``create_tool`` checks the gate but ``test_tool`` did not, so a
    caller could execute arbitrary Python through the toolmaker surface
    even when the toolmaker feature was explicitly disabled.)

    (bug: test_tool accepted arbitrary source with no validation —
    self-audit 2026-04-19. create_tool does a syntax check + AST scan
    + subprocess probe; test_tool just piped caller source into a
    subprocess. Syntax-check first so bad code fails cheaply, and set
    PYTHONDONTWRITEBYTECODE to avoid littering agent/ with __pycache__
    for every test call. The env gate is still the primary trust
    anchor — test_tool is documented as "runs arbitrary Python" —
    but matching create_tool's discipline closes an avoidable gap.)
    """
    if not _toolmaker_enabled():
        return {
            "status": "error",
            "message": (
                "toolmaker is disabled: set TQ_TOOLMAKER_ENABLE=1 to enable "
                "(test_tool runs arbitrary Python in a subprocess)"
            ),
        }
    allowed, reason = _toolmaker_allowed_for_profile()
    if not allowed:
        log.warning("TOOL_TEST denied by profile gate: %s", reason)
        return {
            "status": "error",
            "message": f"test_tool refused by profile gate: {reason}",
        }
    if not isinstance(test_code, str) or not test_code.strip():
        return {"status": "error", "message": "test_code must be a non-empty string"}
    # Syntax check before we spend subprocess overhead on obviously
    # broken code. compile() is identical to Python's own import-time
    # parser, so this catches exactly the same failures test_code would
    # crash on in the subprocess — just ~10ms instead of ~200ms.
    try:
        compile(test_code, f"<test_tool:{name}>", "exec")
    except SyntaxError as e:
        log.info("TOOL_TEST rejected name=%s syntax: %s", name, e)
        return {"status": "error",
                "message": f"test_code syntax error: {e}"}
    log.info("TOOL_TEST name=%s test=%d chars", name, len(test_code))

    # TT-07: run in a subprocess with a MINIMAL, secret-free environment and a
    # throwaway temp cwd (not the agent/ source dir). The arbitrary test code
    # must not inherit the bridge's secrets (TQ_AUTH_TOKEN / TQ_VAULT_*) nor be
    # able to read project sources via a relative cwd. OS-essential vars are
    # preserved so legitimate stdlib/networking imports still work; PYTHONPATH
    # carries _APP_DIR so `from agent...`/`from tools...` imports resolve.
    _ALLOWED_ENV = {
        "PATH", "PATHEXT", "LANG", "LC_ALL", "LC_CTYPE", "TZ",
        "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "TEMP", "TMP",
        "TMPDIR", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
        "HOMEDRIVE", "PROGRAMDATA", "PROGRAMFILES", "COMMONPROGRAMFILES",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in _ALLOWED_ENV}
    env["PYTHONPATH"] = _APP_DIR + os.pathsep + os.environ.get("PYTHONPATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    _probe_cwd = tempfile.mkdtemp(prefix="tooltest_")
    try:
        result = subprocess.run(
            [sys.executable, "-X", "utf8", "-c", test_code],
            capture_output=True, text=True, timeout=10,
            cwd=_probe_cwd, env=env,
        )
        log.info("TOOL_TEST name=%s rc=%d stdout=%d stderr=%d",
                 name, result.returncode, len(result.stdout), len(result.stderr))
        return {
            "status": "ok" if result.returncode == 0 else "failed",
            "returncode": result.returncode,
            "stdout": result.stdout[:4000],
            "stderr": result.stderr[:2000],
        }
    except subprocess.TimeoutExpired:
        log.warning("TOOL_TEST timeout for %s", name)
        return {"status": "timeout", "message": "Test timed out after 10 seconds"}
    except (OSError, subprocess.SubprocessError) as e:
        log.error("TOOL_TEST error for %s: %s", name, e)
        return {"status": "error", "message": str(e)}
    finally:
        import shutil
        shutil.rmtree(_probe_cwd, ignore_errors=True)


def delete_tool(name):
    """Delete a user-created tool file and deregister it.
    Returns dict with status and message.
    """
    log.info("TOOL_DELETE name=%s", name)
    # Profile gate (codex_tools_audit High, 2026-04-29). Even though
    # delete_tool itself only removes user-created files (protected
    # files are blocked below), letting any chat profile delete
    # generated tools is itself a runtime mutation surface that should
    # require operator opt-in.
    allowed, reason = _toolmaker_allowed_for_profile()
    if not allowed:
        log.warning("TOOL_DELETE denied by profile gate: %s", reason)
        return {
            "status": "error",
            "message": f"delete_tool refused by profile gate: {reason}",
        }
    filename = f"{name}.py"

    if filename in _PROTECTED_FILES:
        return {"status": "error", "message": f"Cannot delete protected tool: {filename}"}

    # Per-name lock so a concurrent create_tool for this same name
    # can't interleave a write/import while we deregister + remove.
    name_lock = _get_name_lock(name)
    with name_lock:
        # Look in tools/generated/ first (the canonical location since
        # 2026-04-29) and fall back to the legacy tools/ flat layout
        # for tools created before the namespace split.
        filepath = os.path.join(GENERATED_TOOLS_DIR, filename)
        legacy_filepath = os.path.join(TOOLS_DIR, filename)
        if not os.path.exists(filepath):
            if os.path.exists(legacy_filepath):
                filepath = legacy_filepath
            else:
                return {"status": "error",
                        "message": f"Tool file not found: {filename}"}

        # Deregister from registry — discover tool names from the
        # loaded module rather than guessing from the filename, since
        # the registered tool name may differ from the file/module name.
        try:
            from agent.agent_tools import registry
            # Prefer the namespaced module; fall back to legacy.
            module_name = f"tools.generated.{name}"
            mod = sys.modules.get(module_name)
            if mod is None:
                mod = sys.modules.get(f"tools.{name}")
                if mod is not None:
                    module_name = f"tools.{name}"
            deregistered = set()

            # Strategy 1: Inspect the module for @register_tool-decorated functions
            if mod is not None:
                for attr_name in dir(mod):
                    obj = getattr(mod, attr_name, None)
                    if callable(obj) and hasattr(obj, "_tool_name"):
                        tool_name = obj._tool_name
                        if registry.deregister(tool_name):
                            deregistered.add(tool_name)
                            log.info("TOOL_DELETE deregistered (from module attr): %s", tool_name)

            # Strategy 2: Fallback — try the filename as tool name and prefix match
            for candidate in [name] + [t["name"] for t in registry.list_tools()
                                        if t["name"].startswith(f"{name}_")]:
                if candidate not in deregistered:
                    if registry.deregister(candidate):
                        deregistered.add(candidate)
                        log.info("TOOL_DELETE deregistered (by name match): %s", candidate)

            if not deregistered:
                log.info("TOOL_DELETE no registry entries found for %s", name)
        except (ImportError, AttributeError, KeyError, RuntimeError) as e:
            log.warning("TOOL_DELETE deregister issue: %s", e)

        # Remove file
        try:
            os.remove(filepath)
            log.info("TOOL_DELETE removed %s", filepath)
        except OSError as e:
            log.error("TOOL_DELETE remove failed: %s", e)
            return {"status": "error", "message": f"Failed to remove file: {e}"}

        # Remove from sys.modules — try both namespaces.
        sys.modules.pop(f"tools.generated.{name}", None)
        sys.modules.pop(f"tools.{name}", None)

        # Drop the manifest entry too. Best-effort: a manifest write
        # failure must NOT block a deletion that already happened.
        try:
            from tools.generated.manifest import remove_manifest_entry
            remove_manifest_entry(name)
        except Exception as e:  # noqa: BLE001
            log.warning("TOOL_DELETE manifest cleanup failed: %s", e)

    return {"status": "ok", "message": f"Tool '{name}' deleted"}


def list_user_tools():
    """List user-created tool files. Walks both the generated/
    namespace (canonical for tools created since 2026-04-29) AND the
    legacy flat ``tools/`` layout for backward compatibility."""
    user_tools = []
    if os.path.isdir(GENERATED_TOOLS_DIR):
        for f in os.listdir(GENERATED_TOOLS_DIR):
            if f.endswith(".py") and not f.startswith("_") \
                    and f != "manifest.py":
                user_tools.append(f[:-3])
    if os.path.isdir(TOOLS_DIR):
        for f in os.listdir(TOOLS_DIR):
            if f.endswith(".py") and f not in _PROTECTED_FILES \
                    and not f.startswith("_"):
                # Skip names already discovered in the generated/ pass.
                stem = f[:-3]
                if stem not in user_tools:
                    user_tools.append(stem)
    return user_tools


# ── Skill Library ─────────────────────────────────────────────

_EXECUTABLE_SKILL_STATUSES = frozenset({
    "candidate", "active", "rejected", "archived", "test",
})
_EXECUTABLE_SKILL_MIN_QUALITY = 0.8
_EXECUTABLE_SKILL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,48}$")


def _valid_skill_name(name) -> bool:
    return bool(_EXECUTABLE_SKILL_NAME_RE.fullmatch(str(name or "")))


def _curated_skill_path(name: str) -> str:
    return os.path.join(CURATED_SKILLS_DIR, f"{name}.json")


def _runtime_skill_path(name: str) -> str:
    return os.path.join(SKILLS_DIR, f"{name}.json")


def _resolved_skill_path(name: str) -> str:
    """Resolve immutable source skills before mutable learned recipes."""
    curated = _curated_skill_path(name)
    return curated if os.path.isfile(curated) else _runtime_skill_path(name)


def _is_curated_skill_path(path: str) -> bool:
    return (
        os.path.normcase(os.path.dirname(os.path.abspath(path)))
        == os.path.normcase(os.path.abspath(CURATED_SKILLS_DIR))
    )


def _normalise_skill_inputs(required_inputs=None, input_defaults=None):
    required = required_inputs if required_inputs is not None else []
    defaults = input_defaults if input_defaults is not None else {}
    if not isinstance(required, list) or not all(
            isinstance(item, str) and re.fullmatch(r"\w+", item)
            for item in required):
        raise ValueError("required_inputs must be a list of variable names")
    if not isinstance(defaults, dict) or not all(
            isinstance(key, str) and re.fullmatch(r"\w+", key)
            for key in defaults):
        raise ValueError("input_defaults must be an object keyed by variable name")
    return list(dict.fromkeys(required)), dict(defaults)


def _get_skill_lock(name: str) -> threading.Lock:
    return _get_name_lock(f"skill:{name}")


def _invalidate_skill_catalog() -> None:
    global _SKILL_CATALOG_CACHE, _SKILL_CATALOG_SIGNATURE
    with _SKILL_CATALOG_LOCK:
        _SKILL_CATALOG_CACHE = None
        _SKILL_CATALOG_SIGNATURE = None


def _skill_catalog_signature():
    values = []
    for directory in (SKILLS_DIR, CURATED_SKILLS_DIR):
        try:
            entries = []
            with os.scandir(directory) as iterator:
                for entry in iterator:
                    if not entry.name.endswith(".json") or not entry.is_file(
                            follow_symlinks=False):
                        continue
                    metadata = entry.stat(follow_symlinks=False)
                    entries.append((
                        entry.name,
                        int(metadata.st_mtime_ns),
                        int(metadata.st_size),
                    ))
            values.append((os.path.abspath(directory), tuple(sorted(entries))))
        except OSError:
            values.append((os.path.abspath(directory), -1))
    return tuple(values)


def _record_skill_usage(name: str, event: str, *, elapsed_ms=0.0) -> None:
    try:
        from agent.agent_memory import store
        store.skill_usage_record(
            "executable", name, event, elapsed_ms=elapsed_ms,
        )
    except (ImportError, AttributeError, OSError, RuntimeError, ValueError,
            sqlite3.Error) as exc:
        log.debug("Skill usage telemetry unavailable name=%s: %s", name, exc)


def save_skill(name, description, tool_sequence, *, status=None,
               quality_score=None, source=None, required_inputs=None,
               input_defaults=None, profiles=None, triggers=None):
    """Save a reusable skill (sequence of tool calls with argument templates).

    tool_sequence: list of {"tool": "name", "args_template": {...}, "output": "var_name"}
    """
    log.info("SKILL_SAVE name=%s steps=%d", name, len(tool_sequence))

    if not _valid_skill_name(name):
        return {"status": "error", "message": "Skill name must be lowercase alphanumeric with underscores"}
    if os.path.isfile(_curated_skill_path(name)):
        return {
            "status": "error",
            "message": f"Skill '{name}' is curated and cannot be overwritten",
        }

    try:
        required_inputs, input_defaults = _normalise_skill_inputs(
            required_inputs, input_defaults)
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    if profiles is None:
        profiles = []
    if not isinstance(profiles, list) or not all(
            isinstance(item, str) and item.strip() for item in profiles):
        return {"status": "error", "message": "profiles must be a list of names"}
    profiles = list(dict.fromkeys(item.strip() for item in profiles))
    if triggers is None:
        triggers = []
    if not isinstance(triggers, list) or not all(
            isinstance(item, str) and item.strip() for item in triggers):
        return {"status": "error", "message": "triggers must be a list of phrases"}
    triggers = list(dict.fromkeys(item.strip() for item in triggers))

    # Validate tool names in sequence against the registry
    if not isinstance(tool_sequence, list):
        return {"status": "error", "message": "tool_sequence must be a list"}
    try:
        from agent.agent_tools import registry
        known_tools = {t["name"] for t in registry.list_tools()}
        for step in tool_sequence:
            if not isinstance(step, dict) or "tool" not in step:
                return {"status": "error", "message": f"Invalid step in tool_sequence: {step!r:.100}"}
            if step["tool"] not in known_tools:
                return {"status": "error", "message": f"Unknown tool '{step['tool']}' in skill sequence"}
    except (ImportError, AttributeError, KeyError, TypeError) as e:
        log.warning("Skill tool validation skipped: %s", e)

    os.makedirs(SKILLS_DIR, exist_ok=True)
    filepath = _runtime_skill_path(name)

    old = {}
    if os.path.exists(filepath):
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                old = json.load(f)
        except (OSError, json.JSONDecodeError, ValueError, KeyError) as e:
            log.debug("Existing skill metadata read failed: %s", e)

    # Saving proves schema validity, not procedural quality. New and
    # pre-lifecycle recipes therefore enter review as candidates. A caller
    # may request active explicitly, but only with a passing quality score.
    default_status = old.get("status", "candidate") if old else "candidate"
    resolved_status = str(
        status if status is not None else default_status
    ).strip().lower()
    if resolved_status not in _EXECUTABLE_SKILL_STATUSES:
        return {
            "status": "error",
            "message": (
                "status must be one of "
                f"{sorted(_EXECUTABLE_SKILL_STATUSES)}"
            ),
        }
    if quality_score is None:
        quality_score = old.get("quality_score")
    if quality_score is not None:
        try:
            quality_score = float(quality_score)
        except (TypeError, ValueError):
            return {"status": "error",
                    "message": "quality_score must be in [0,1] or null"}
        if quality_score < 0.0 or quality_score > 1.0:
            return {"status": "error",
                    "message": "quality_score must be in [0,1] or null"}
    if resolved_status == "active" and (
            quality_score is None
            or quality_score < _EXECUTABLE_SKILL_MIN_QUALITY):
        return {
            "status": "error",
            "message": (
                "cannot save active skill without quality_score >= "
                f"{_EXECUTABLE_SKILL_MIN_QUALITY:.2f}"
            ),
        }

    skill = {
        "name": name,
        "description": description,
        "tool_sequence": tool_sequence,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "use_count": int(old.get("use_count", 0) or 0),
        "last_used": old.get("last_used"),
        "status": resolved_status,
        "quality_score": quality_score,
        "source": str(source or old.get("source") or "manual")[:80],
        "required_inputs": required_inputs or old.get("required_inputs", []),
        "input_defaults": input_defaults or old.get("input_defaults", {}),
        "profiles": profiles or old.get("profiles", []),
        "triggers": triggers or old.get("triggers", []),
    }

    # If updating existing skill, preserve use_count
    if old:
        log.info("SKILL_SAVE updating existing skill '%s'", name)

    with _get_skill_lock(name):
        atomic_write_json(filepath, skill)
    _invalidate_skill_catalog()

    log.info("SKILL_SAVE wrote %s", filepath)
    return {"status": "ok", "message": f"Skill '{name}' saved ({len(tool_sequence)} steps)", "file": filepath}


def run_skill(name, inputs):
    """Execute a saved skill with the given inputs.

    inputs: dict of variable values to substitute into arg templates.
    Returns dict with status and results.
    """
    if not _valid_skill_name(name):
        return {"status": "error", "message": "Invalid skill name"}
    if not isinstance(inputs, dict):
        return {"status": "error", "message": "inputs must be an object"}
    log.info("SKILL_RUN name=%s inputs=%s", name, list(inputs.keys()))
    execution_started = time.perf_counter()

    filepath = _resolved_skill_path(name)
    if not os.path.exists(filepath):
        return {"status": "error", "message": f"Skill '{name}' not found"}

    try:
        with open(filepath, "r", encoding="utf-8") as f:
            skill = json.load(f)
    except (OSError, json.JSONDecodeError, ValueError, TypeError) as e:
        return {"status": "error", "message": f"Invalid skill file: {e}"}

    status = str(skill.get("status", "candidate")).strip().lower()
    try:
        quality_score = float(skill.get("quality_score"))
    except (TypeError, ValueError):
        quality_score = None
    if status != "active" or quality_score is None \
            or quality_score < _EXECUTABLE_SKILL_MIN_QUALITY:
        reason = (f"status is {status}" if status != "active" else
                  "quality is unscored or below the approval floor")
        return {
            "status": "error",
            "message": (
                f"Execution blocked: skill '{name}' {reason}; "
                "review it with quality >= "
                f"{_EXECUTABLE_SKILL_MIN_QUALITY:.2f} before execution"
            ),
        }

    from agent.agent_tools import registry
    try:
        required_inputs, input_defaults = _normalise_skill_inputs(
            skill.get("required_inputs", []), skill.get("input_defaults", {}))
    except ValueError as exc:
        return {"status": "error", "message": f"Invalid skill inputs: {exc}"}
    context = dict(input_defaults)
    context.update(inputs)
    missing = [name for name in required_inputs if name not in context]
    if missing:
        return {
            "status": "error",
            "message": "Missing required skill inputs: " + ", ".join(missing),
            "required_inputs": required_inputs,
            "input_defaults": input_defaults,
        }
    results = []
    tool_sequence = skill.get("tool_sequence")
    if not isinstance(tool_sequence, list):
        return {"status": "error", "message": "Invalid skill tool_sequence"}

    for i, step in enumerate(tool_sequence):
        if not isinstance(step, dict) or not step.get("tool"):
            return {
                "status": "error",
                "message": f"Invalid skill step {i}",
                "completed_steps": i,
                "results": results,
            }
        tool_name = step["tool"]
        args_template = step.get("args_template", step.get("args", {}))
        output_var = step.get("output")

        # Substitute variables in args
        resolved_args = _substitute_vars(args_template, context)
        log.debug("SKILL_RUN step %d: %s(%s)", i, tool_name, list(resolved_args.keys()))

        # Audit H6 / P3 (2026-04-20): ``dispatch_with_policy`` replaces
        # the raw ``registry.dispatch`` call so a profile denying
        # ``shell_exec`` directly ALSO denies it inside ``run_skill``.
        # Previously a skill whose saved ``tool_sequence`` named a tool
        # the caller's profile denied would still run — identical to
        # the workflow bypass. ``PolicyBlocked`` is caught and returned
        # as a step error so the existing ``completed_steps`` /
        # ``results`` shape is preserved.
        from agent.agent_dispatch import dispatch_with_policy, PolicyBlocked
        try:
            result = dispatch_with_policy(registry, tool_name, resolved_args)
        except PolicyBlocked as pb:
            _record_skill_usage(
                name, "failure",
                elapsed_ms=(time.perf_counter() - execution_started) * 1000.0,
            )
            log.warning(
                "SKILL_RUN step %d policy-blocked: %s — %s",
                i, tool_name, pb.reason,
            )
            return {
                "status": "error",
                "message": (
                    f"Step {i} ({tool_name}) blocked by policy: {pb.reason}"
                ),
                "completed_steps": i,
                "results": results,
            }
        except Exception as e:  # noqa: BLE001 — dispatch_with_policy invokes
            _record_skill_usage(
                name, "failure",
                elapsed_ms=(time.perf_counter() - execution_started) * 1000.0,
            )
            # arbitrary registered tools (any tool the operator has loaded);
            # a single bad step must not poison the rest of the skill chain.
            log.error("SKILL_RUN step %d failed: %s", i, e)
            return {
                "status": "error",
                "message": f"Step {i} ({tool_name}) failed: {e}",
                "completed_steps": i,
                "results": results,
            }

        results.append({"tool": tool_name, "result": result})
        if output_var:
            context[output_var] = result

    _record_skill_usage(
        name, "success",
        elapsed_ms=(time.perf_counter() - execution_started) * 1000.0,
    )
    log.info("SKILL_RUN completed: %d steps", len(results))
    return {"status": "ok", "steps": len(results), "results": results, "context": context}


def _load_skill_catalog():
    """Parse immutable and runtime recipe metadata once per directory state."""
    skills = []
    seen = set()
    curated_names = set()
    if os.path.isdir(CURATED_SKILLS_DIR):
        for filename in os.listdir(CURATED_SKILLS_DIR):
            if not filename.endswith(".json"):
                continue
            try:
                with open(os.path.join(CURATED_SKILLS_DIR, filename),
                          "r", encoding="utf-8") as handle:
                    curated_names.add(json.load(handle)["name"])
            except (OSError, json.JSONDecodeError, ValueError, KeyError):
                continue
    # Runtime rows remain first for backwards-compatible operator displays,
    # but a forged runtime duplicate can never shadow an immutable curated
    # name in either listing or execution.
    for directory in (SKILLS_DIR, CURATED_SKILLS_DIR):
        if not os.path.isdir(directory):
            continue
        for f in sorted(os.listdir(directory)):
            if not f.endswith(".json"):
                continue
            try:
                with open(os.path.join(directory, f), "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                name = data["name"]
                if directory == SKILLS_DIR and name in curated_names:
                    continue
                if name in seen:
                    continue
                seen.add(name)
                status = str(
                    data.get("status", "candidate")
                ).strip().lower()
                if status not in _EXECUTABLE_SKILL_STATUSES:
                    status = "candidate"
                quality_score = data.get("quality_score")
                try:
                    quality_score = (None if quality_score is None else
                                     float(quality_score))
                except (TypeError, ValueError):
                    quality_score = None
                if status == "active" and (
                        quality_score is None
                        or quality_score < _EXECUTABLE_SKILL_MIN_QUALITY):
                    status = "candidate"
                immutable = directory == CURATED_SKILLS_DIR
                use_count = int(data.get("use_count", 0) or 0)
                trust_class = (
                    "curated_reviewed" if immutable
                    else "runtime_reviewed"
                )
                skills.append({
                    "name": name,
                    "description": data.get("description", ""),
                    "steps": len(data.get("tool_sequence", [])),
                    "use_count": use_count,
                    "last_used": data.get("last_used"),
                    "created_at": data.get("created_at"),
                    "reviewed_at": data.get("reviewed_at"),
                    "status": status,
                    "quality_score": quality_score,
                    "source": data.get("source", "legacy"),
                    "immutable": immutable,
                    # quality_score is the review/admission score. It is not
                    # silently relabeled as empirical success evidence.
                    "trust_class": trust_class,
                    "quality_basis": (
                        "source_review" if immutable
                        else "operator_or_evaluator_review"
                    ),
                    "empirical_use_count": use_count,
                    "empirically_proven": use_count > 0,
                    "required_inputs": data.get("required_inputs", []),
                    "input_defaults": data.get("input_defaults", {}),
                    "profiles": data.get("profiles", []),
                    "triggers": data.get("triggers", []),
                    "tool_sequence": data.get("tool_sequence", []),
                    "tools": [
                        step.get("tool") for step in
                        data.get("tool_sequence", [])
                        if isinstance(step, dict) and step.get("tool")
                    ],
                })
            except (OSError, json.JSONDecodeError, ValueError, KeyError):
                continue
    return skills


def list_skills():
    """List skills from a cached catalog plus durable usage telemetry."""
    global _SKILL_CATALOG_CACHE, _SKILL_CATALOG_SIGNATURE
    signature = _skill_catalog_signature()
    with _SKILL_CATALOG_LOCK:
        if _SKILL_CATALOG_CACHE is None or signature != _SKILL_CATALOG_SIGNATURE:
            _SKILL_CATALOG_CACHE = _load_skill_catalog()
            _SKILL_CATALOG_SIGNATURE = signature
        skills = copy.deepcopy(_SKILL_CATALOG_CACHE)
    if not skills:
        return []
    try:
        from agent.agent_memory import store
        usage_rows = store.skill_usage_list(
            skill_kind="executable",
            names=[row.get("name") for row in skills],
            limit=max(1, len(skills)),
        )
        usage = {row["skill_name"]: row for row in usage_rows}
    except (ImportError, AttributeError, OSError, RuntimeError, ValueError):
        usage = {}
    for skill in skills:
        row = usage.get(skill.get("name"), {})
        legacy_count = int(skill.get("use_count", 0) or 0)
        execution_count = int(row.get("execution_count", 0) or 0)
        use_count = max(legacy_count, execution_count)
        skill["use_count"] = use_count
        skill["empirical_use_count"] = use_count
        skill["empirically_proven"] = int(row.get("success_count", 0) or 0) > 0
        skill["route_count"] = int(row.get("routed_count", 0) or 0)
        skill["success_count"] = int(row.get("success_count", 0) or 0)
        skill["failure_count"] = int(row.get("failure_count", 0) or 0)
        skill["last_used"] = row.get("last_executed") or skill.get("last_used")
        skill["last_routed"] = row.get("last_routed")
    return skills


def delete_skill(name):
    """Delete a saved skill."""
    if not _valid_skill_name(name):
        return {"status": "error", "message": "Invalid skill name"}
    if os.path.isfile(_curated_skill_path(name)):
        return {"status": "error", "message": "Curated skills are immutable"}
    filepath = _runtime_skill_path(name)
    with _get_skill_lock(name):
        if not os.path.exists(filepath):
            return {"status": "error", "message": f"Skill '{name}' not found"}
        os.remove(filepath)
    _invalidate_skill_catalog()
    log.info("SKILL_DELETE removed %s", filepath)
    return {"status": "ok", "message": f"Skill '{name}' deleted"}


def set_skill_status(name, status, quality_score=None, min_quality=0.8):
    """Review an executable skill without deleting its audit record."""
    if not _valid_skill_name(name):
        return {"status": "error", "message": "Invalid skill name"}
    if os.path.isfile(_curated_skill_path(name)):
        return {"status": "error", "message": "Curated skills are immutable"}
    filepath = _runtime_skill_path(name)
    if not os.path.exists(filepath):
        return {"status": "error", "message": f"Skill '{name}' not found"}
    requested = str(status or "").strip().lower()
    if requested not in _EXECUTABLE_SKILL_STATUSES:
        return {
            "status": "error",
            "message": (
                "status must be one of "
                f"{sorted(_EXECUTABLE_SKILL_STATUSES)}"
            ),
        }
    try:
        floor = max(0.0, min(1.0, float(min_quality)))
    except (TypeError, ValueError):
        return {"status": "error",
                "message": "min_quality must be in [0,1]"}
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            skill = json.load(f)
    except (OSError, json.JSONDecodeError, ValueError) as e:
        return {"status": "error", "message": f"Invalid skill file: {e}"}
    if quality_score is None:
        quality_score = skill.get("quality_score")
    if quality_score is not None:
        try:
            quality_score = float(quality_score)
        except (TypeError, ValueError):
            return {"status": "error",
                    "message": "quality_score must be in [0,1] or null"}
        if not 0.0 <= quality_score <= 1.0:
            return {"status": "error",
                    "message": "quality_score must be in [0,1] or null"}
    if requested == "active" and (
            quality_score is None or quality_score < floor):
        return {
            "status": "error",
            "message": (
                "cannot activate skill without quality_score >= "
                f"{floor:.2f}"
            ),
        }
    skill["status"] = requested
    skill["quality_score"] = quality_score
    skill["reviewed_at"] = time.strftime(
        "%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with _get_skill_lock(name):
        atomic_write_json(filepath, skill)
    _invalidate_skill_catalog()
    log.info("SKILL_STATUS name=%s status=%s quality=%s",
             name, requested, quality_score)
    return {
        "status": "ok", "skill_name": name,
        "skill_status": requested, "quality_score": quality_score,
    }


# ── Agent-Backed Tools ───────────────────────────────────────

def create_agent_tool(name, description, system_prompt,
                      max_steps=10, port=8080):
    """Create a tool whose handler spawns a sub-agent to handle the task.

    The tool accepts a 'task' string and returns the sub-agent's answer.
    Each agent-tool gets its own mini AgentPool(max_concurrent=1).
    Registered with category='agent_tool'. Ephemeral (not persisted).
    """
    log.info("AGENT_TOOL_CREATE name=%s port=%d max_steps=%d", name, port, max_steps)

    # Profile gate (codex_tools_audit High, 2026-04-29). create_agent_tool
    # registers a runtime-callable handler that dispatches a full
    # sub-agent — same trust surface as create_tool. Default profiles
    # cannot mint these without explicit opt-in.
    allowed, reason = _toolmaker_allowed_for_profile()
    if not allowed:
        log.warning("AGENT_TOOL_CREATE denied by profile gate: %s", reason)
        return {
            "status": "error",
            "message": f"create_agent_tool refused by profile gate: {reason}",
        }

    from agent.agent_tools import registry

    # Check for name collision
    if registry.get(name) is not None:
        return {"status": "error", "message": f"Tool '{name}' already registered"}

    # Create a mini pool for this agent-tool (max_concurrent=1 prevents recursion).
    # Audit M-tools-2 (2026-04-20): the sub-agent spawned by this pool
    # previously ran WITHOUT a middleware stack, bypassing
    # PermissionMiddleware and DestructiveGuard for every tool it
    # invoked internally. ``build_subagent_middleware`` installs the
    # same permission + destructive-guard pipeline used by the inline
    # ``_spawn_inline_subagent`` path in ``agent_loop.py:737-738``. The
    # stack is shared across this pool's spawns — sub-agents inherit it
    # through the ``AgentPool._run_agent`` passthrough at
    # ``agent_pool.py:314``.
    from agent.agent_middleware import build_subagent_middleware
    from agent.agent_pool import AgentPool, IterationBudget
    tool_pool = AgentPool(
        max_concurrent=1,
        budget=IterationBudget(max_steps * 2),
        middleware=build_subagent_middleware(),
    )

    # Closure captures config
    _config = {
        "port": port,
        "system_prompt": system_prompt,
        "max_steps": max_steps,
    }

    def _agent_tool_handler(task: str = "") -> str:
        """Run a sub-agent to handle the task."""
        log.info("AGENT_TOOL_RUN name=%s task=%s", name, task[:100])
        t0 = time.perf_counter()
        result = tool_pool.spawn(f"agtool_{name}", task, _config)
        elapsed = (time.perf_counter() - t0) * 1000
        log.info("AGENT_TOOL_DONE name=%s [%.0fms] steps=%d error=%s answer=%s",
                 name, elapsed, result.steps_used, result.error,
                 (result.answer or "")[:100])
        if result.error:
            return f"[Agent tool error] {result.error}"
        return result.answer or "(no answer)"

    registry.register(
        name, description, _agent_tool_handler,
        category="agent_tool", parallel_safe=False,
    )

    log.info("AGENT_TOOL_CREATE registered: %s", name)
    return {"status": "ok", "message": f"Agent-backed tool '{name}' created", "name": name}


# ── Skill Lifecycle ──────────────────────────────────────────

def _extract_json_array(text):
    """Extract a JSON array from LLM response text."""
    # Try direct parse
    text = text.strip()
    if text.startswith("["):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
    # Try extracting from markdown code block
    m = re.search(r'```(?:json)?\s*(\[[\s\S]*?\])\s*```', text)
    if m:
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            pass
    # Try finding array in text
    m = re.search(r'\[[\s\S]*\]', text)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            pass
    return None


def _extract_json_object(text):
    """Extract a JSON object from LLM response text."""
    text = text.strip()
    if text.startswith("{"):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
    m = re.search(r'```(?:json)?\s*(\{[\s\S]*?\})\s*```', text)
    if m:
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            pass
    m = re.search(r'\{[\s\S]*\}', text)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            pass
    return None


def fix_skill(name, error_description, model_port=8080):
    """Fix a broken skill by sending it to the LLM with error context.

    Loads the skill JSON, asks the model to fix the tool_sequence,
    validates tool names exist, and saves the fixed version.
    """
    if not _valid_skill_name(name):
        return {"status": "error", "message": "Invalid skill name"}
    log.info("SKILL_FIX name=%s error=%s", name, error_description[:100])

    filepath = os.path.join(SKILLS_DIR, f"{name}.json")
    if not os.path.exists(filepath):
        return {"status": "error", "message": f"Skill '{name}' not found"}

    with open(filepath, "r", encoding="utf-8") as f:
        skill = json.load(f)

    from agent.agent_model import ModelClient
    from agent.agent_tools import registry

    model = ModelClient(f"http://localhost:{model_port}")

    prompt = (
        f"The following skill (a sequence of tool calls) is broken.\n"
        f"Skill name: {name}\n"
        f"Description: {skill.get('description', '')}\n"
        f"Current tool_sequence:\n{json.dumps(skill.get('tool_sequence', []), indent=2)}\n\n"
        f"Error encountered: {error_description}\n\n"
        f"Available tools: {[t['name'] for t in registry.list_tools()]}\n\n"
        f"Return ONLY a corrected JSON array of tool steps. Each step: "
        f'{{\"tool\": \"name\", \"args\": {{...}}, \"output\": \"var\"}}'
    )

    try:
        response = model.chat(
            [{"role": "system", "content": "You are a tool sequence debugger. Return only valid JSON."},
             {"role": "user", "content": prompt}],
            max_tokens=2048, temperature=0.3,
        )
        content = response.get("content", "")
        log.debug("SKILL_FIX LLM response: %s", content[:500])
    except Exception as e:  # noqa: BLE001 — model.chat external HTTP boundary
        log.error("SKILL_FIX model call failed: %s", e)
        return {"status": "error", "message": f"Model call failed: {e}"}

    fixed_seq = _extract_json_array(content)
    if not fixed_seq:
        log.error("SKILL_FIX failed to parse JSON from response")
        return {"status": "error", "message": "Could not extract valid JSON array from LLM response"}

    # Validate tool names
    known_tools = {t["name"] for t in registry.list_tools()}
    for step in fixed_seq:
        if step.get("tool") not in known_tools:
            log.warning("SKILL_FIX unknown tool in fix: %s", step.get("tool"))
            return {"status": "error", "message": f"Unknown tool in fix: {step.get('tool')}"}

    # Merge only the repaired procedure into the latest file so an operator
    # status/quality decision made during the model call is preserved.
    with _get_skill_lock(name):
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                latest = json.load(f)
        except (OSError, json.JSONDecodeError, ValueError) as e:
            return {"status": "error", "message": f"Invalid skill file: {e}"}
        latest["tool_sequence"] = fixed_seq
        latest["fix_reason"] = error_description
        latest["fixed_at"] = time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        atomic_write_json(filepath, latest)

    log.info("SKILL_FIX saved: %s (%d steps)", name, len(fixed_seq))
    return {"status": "ok", "message": f"Skill '{name}' fixed ({len(fixed_seq)} steps)", "steps": len(fixed_seq)}


def derive_skill(existing_name, new_name, modification_description, model_port=8080):
    """Create a new skill by modifying an existing one via LLM.

    Loads the base skill, asks the model to modify it, saves as new skill.
    """
    if not _valid_skill_name(existing_name) or not _valid_skill_name(new_name):
        return {"status": "error", "message": "Invalid skill name"}
    log.info("SKILL_DERIVE from=%s to=%s mod=%s", existing_name, new_name, modification_description[:100])

    filepath = os.path.join(SKILLS_DIR, f"{existing_name}.json")
    if not os.path.exists(filepath):
        return {"status": "error", "message": f"Base skill '{existing_name}' not found"}

    with open(filepath, "r", encoding="utf-8") as f:
        base_skill = json.load(f)

    from agent.agent_model import ModelClient
    from agent.agent_tools import registry

    model = ModelClient(f"http://localhost:{model_port}")

    prompt = (
        f"Modify this skill for the following purpose:\n"
        f"Modification: {modification_description}\n\n"
        f"Base skill '{existing_name}':\n"
        f"Description: {base_skill.get('description', '')}\n"
        f"Tool sequence:\n{json.dumps(base_skill.get('tool_sequence', []), indent=2)}\n\n"
        f"Available tools: {[t['name'] for t in registry.list_tools()]}\n\n"
        f'Return a JSON object with "description" (string) and "tool_sequence" (array). '
        f'Each step: {{\"tool\": \"name\", \"args\": {{...}}, \"output\": \"var\"}}'
    )

    try:
        response = model.chat(
            [{"role": "system", "content": "You are a skill designer. Return only valid JSON."},
             {"role": "user", "content": prompt}],
            max_tokens=2048, temperature=0.5,
        )
        content = response.get("content", "")
        log.debug("SKILL_DERIVE LLM response: %s", content[:500])
    except Exception as e:  # noqa: BLE001 — model.chat external HTTP boundary
        log.error("SKILL_DERIVE model call failed: %s", e)
        return {"status": "error", "message": f"Model call failed: {e}"}

    parsed = _extract_json_object(content)
    if not parsed or "tool_sequence" not in parsed:
        log.error("SKILL_DERIVE failed to parse response")
        return {"status": "error", "message": "Could not extract valid skill JSON from LLM response"}

    new_desc = parsed.get("description", f"Derived from {existing_name}: {modification_description}")
    new_seq = parsed["tool_sequence"]

    result = save_skill(new_name, new_desc, new_seq)
    if result["status"] == "ok":
        log.info("SKILL_DERIVE saved: %s -> %s (%d steps)", existing_name, new_name, len(new_seq))
    return result


# Legacy Voyager-style thresholds retained for explicitly enabled, reviewed
# candidate capture. Ordinary successful episodes never enter this path.
VOYAGER_MIN_SCORE = 0.8
VOYAGER_MIN_TOOLS = 3


def _slugify_for_skill_name(text, max_len=40):
    """Generate a safe skill name from a task description.

    Matches save_skill's validator: `^[a-z][a-z0-9_]{1,48}$`. Falls back
    to a timestamp-based name when the task has no usable alphanumeric
    content.
    """
    if not text:
        base = "auto"
    else:
        slug = re.sub(r'[^a-z0-9]+', '_', text.lower()).strip('_')
        slug = re.sub(r'_+', '_', slug)
        base = slug[:max_len].rstrip('_') or "auto"
    if not re.match(r'^[a-z]', base):
        base = "auto_" + base
    return base


def voyager_try_promote(task_desc, score, tool_trajectory, session_id=None,
                         min_score=VOYAGER_MIN_SCORE,
                         min_tools=VOYAGER_MIN_TOOLS, *,
                         verified_outcome=None,
                         reviewed_reusable=False,
                         executor_profile=""):
    """Capture an explicitly reviewed reusable episode as a candidate.

    Fires when an episode meets Voyager's three-criteria bar:
      1. Score ≥ min_score (default 0.8)
      2. At least min_tools (default 3) tool calls in the trajectory
      3. The trajectory contains more than one unique tool (rules out
         trivial repeat-calls like search, search, search)

    Returns the saved skill dict on success; None when criteria aren't met
    or on any persistence error (logged, not raised — this fires from the
    learning middleware's after_agent hook and must never break the reply
    path).
    """
    try:
        if str(verified_outcome or "").strip().lower() != "verified_success":
            log.debug("VOYAGER skip: outcome is not objectively verified")
            return None
        if reviewed_reusable is not True:
            log.debug("VOYAGER skip: episode was not reviewed as reusable")
            return None
        if score is None or score < min_score:
            log.debug("VOYAGER skip: score=%s below threshold %s",
                      score, min_score)
            return None
        traj = list(tool_trajectory or [])
        if len(traj) < min_tools:
            log.debug("VOYAGER skip: trajectory has %d steps (< %d)",
                      len(traj), min_tools)
            return None
        unique_tools = {step.get("tool") for step in traj if step.get("tool")}
        if len(unique_tools) < 2:
            log.debug("VOYAGER skip: only %d unique tools", len(unique_tools))
            return None

        # Auto-generate name; suffix with session prefix to avoid collisions.
        # Both base and suffix are slug-cleaned against save_skill's validator
        # `^[a-z][a-z0-9_]{1,48}$` — session_ids can contain dashes or other
        # chars that would otherwise fail the regex.
        base = _slugify_for_skill_name(task_desc)
        raw_suffix = session_id[:6] if session_id else str(int(time.time()))[-6:]
        suffix = re.sub(r'[^a-z0-9]+', '', raw_suffix.lower()) or "x"
        skill_name = f"{base}_{suffix}"[:48]
        # Ensure at least 2 chars after the leading letter (validator requires
        # 2-49 chars total). A pathological "a" base + empty-after-sanitize
        # suffix could otherwise produce a name shorter than the minimum.
        if len(skill_name) < 2:
            skill_name = skill_name + "x"

        description = (f"Reviewed candidate from a verified episode "
                       f"(score={score:.2f}, steps={len(traj)}). "
                       f"Task: {(task_desc or '').strip()[:200]}")

        # Build the skill sequence from the trajectory. We don't have
        # per-step output var assignments from the ReAct loop, so emit
        # generic output names; callers can edit the saved skill if they
        # want to wire outputs through.
        tool_sequence = []
        for i, step in enumerate(traj):
            tool_name = step.get("tool")
            if not tool_name:
                continue
            tool_sequence.append({
                "tool": tool_name,
                "args_template": dict(step.get("args") or {}),
                "output": f"step_{i}",
            })
        if not tool_sequence:
            return None

        # A single successful episode is strong evidence, but not enough to
        # auto-authorize future side effects. Save as a quality-scored
        # candidate; an operator/reviewer activates it explicitly.
        result = save_skill(
            skill_name, description, tool_sequence,
            status="candidate", quality_score=float(score),
            source="voyager_reviewed_capture",
            profiles=(
                [str(executor_profile).strip()]
                if str(executor_profile or "").strip() else []
            ),
        )
        if result.get("status") == "ok":
            log.info("VOYAGER promoted skill %s (%d steps, score=%.2f)",
                     skill_name, len(tool_sequence), score)
            return {
                "status": "ok",
                "skill_name": skill_name,
                "steps": len(tool_sequence),
                "file": result.get("file"),
            }
        log.warning("VOYAGER save_skill returned non-ok: %s", result)
        return None
    except (AttributeError, KeyError, OSError, ValueError, TypeError) as e:
        log.error("VOYAGER promote failed: %s", e)
        return None


def auto_capture_skill(messages, session_id=None):
    """Scan message history for tool calls and extract a skill sequence.

    Returns dict with extracted sequence or None if quality too low.
    Does NOT save automatically — caller decides whether to save.
    """
    log.info("AUTO_CAPTURE scanning %d messages session=%s", len(messages), session_id)

    # Extract tool calls from assistant messages
    steps = []
    for msg in messages:
        tool_calls = msg.get("tool_calls", [])
        for tc in tool_calls:
            fn = tc.get("function", {})
            name = fn.get("name", "")
            args_str = fn.get("arguments", "{}")
            if not name:
                continue
            try:
                args = json.loads(args_str) if isinstance(args_str, str) else args_str
            except json.JSONDecodeError:
                args = {}
            steps.append({"tool": name, "args": args, "output": f"step_{len(steps)}"})

    if not steps:
        log.info("AUTO_CAPTURE no tool calls found")
        return None

    # Quality gate — skip trivial patterns
    try:
        unique_tools = len(set(s["tool"] for s in steps))
        diversity = unique_tools / len(steps) if steps else 0
        quality = min(1.0, diversity * 0.5 + (len(steps) / 10) * 0.5)
        if quality < 0.4:
            log.info("AUTO_CAPTURE quality too low (%.2f), skipping", quality)
            return None
    except (AttributeError, KeyError, TypeError, ValueError,
            ZeroDivisionError) as e:
        # TT-02: fail CLOSED — if the quality gate can't be evaluated, skip the
        # capture rather than persisting an unvetted skill (the old code fell
        # through here and captured anyway).
        log.info("AUTO_CAPTURE quality gate errored (%s); skipping capture", e)
        return None

    log.info("AUTO_CAPTURE extracted %d steps from %d messages", len(steps), len(messages))
    return {
        "step_count": len(steps),
        "tool_sequence": steps,
        "unique_tools": list(set(s["tool"] for s in steps)),
        "session_id": session_id,
    }


# ── Variable Substitution ─────────────────────────────────────

_WHOLE_PLACEHOLDER_RE = re.compile(r'^\{(\w+)\}$')


def _substitute_vars(obj, context):
    """Recursively substitute {var_name} in strings with context values.

    TT-05: a step output spliced INTO a larger string (e.g. ``"echo {out}"``)
    is the injection vector — newlines / shell / SQL metacharacters in the
    upstream output would land unescaped in the next tool's string argument.
    So embedded substitutions are JSON-escaped (control chars, quotes and
    backslashes are neutralized to literals). A *whole-placeholder* string
    (``"{out}"``) is the legitimate "forward the previous result" case and
    returns the RAW value unchanged, preserving type and avoiding corruption
    of forwarded JSON/blobs.
    """
    if isinstance(obj, str):
        whole = _WHOLE_PLACEHOLDER_RE.match(obj)
        if whole and whole.group(1) in context:
            return context[whole.group(1)]  # forward raw value, no mangling

        def _replace(match):
            key = match.group(1)
            if key not in context:
                return match.group(0)  # keep original if not found
            val = context[key]
            if not isinstance(val, str):
                val = json.dumps(val) if isinstance(val, (dict, list)) else str(val)
            # Embedded into a larger string → escape injection vectors. The
            # outer quotes from json.dumps are stripped so only the escaped
            # body is inserted.
            return json.dumps(val)[1:-1]
        return re.sub(r'\{(\w+)\}', _replace, obj)
    elif isinstance(obj, dict):
        return {k: _substitute_vars(v, context) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [_substitute_vars(item, context) for item in obj]
    return obj


# ── Tool Registration ─────────────────────────────────────────

from agent.agent_tools import register_tool  # noqa: E402


@register_tool(
    "create_tool",
    "Create a new tool at runtime. Write a complete Python module that uses "
    "@register_tool from agent_tools. The tool will be saved to tools/{name}.py "
    "and immediately available. Example code:\n"
    "from agent.agent_tools import register_tool\n"
    "@register_tool(\"my_tool\", \"Description\")\n"
    "def my_tool(arg: str) -> str:\n"
    "    return f\"result: {arg}\"",
    category="toolmaker",
    parallel_safe=False,
)
def _create_tool(name: str, description: str, code: str) -> str:
    result = create_tool(name, description, code)
    return json.dumps(result)


@register_tool(
    "test_tool",
    "Test a tool by running test code in an isolated subprocess. "
    "The test code should import and call the tool, printing results.",
    category="toolmaker",
)
def _test_tool(name: str, test_code: str) -> str:
    result = test_tool(name, test_code)
    return json.dumps(result)


@register_tool(
    "delete_tool",
    "Delete a user-created tool. Removes the file and deregisters it. "
    "Built-in tools (shell_exec, read_file, etc.) cannot be deleted.",
    category="toolmaker",
    parallel_safe=False,
)
def _delete_tool(name: str) -> str:
    result = delete_tool(name)
    return json.dumps(result)


@register_tool(
    "save_skill",
    "Save a reusable skill — a sequence of tool calls with argument templates. "
    "Saved recipes are candidates until reviewed with quality >= 0.8. "
    "Use {variable} placeholders in args that get filled in when the skill runs. "
    "tool_sequence is a JSON array: [{\"tool\": \"name\", \"args\": {...}, \"output\": \"var\"}]",
    category="toolmaker",
    parallel_safe=False,
)
def _save_skill(name: str, description: str, tool_sequence: str,
                required_inputs: str = "[]", input_defaults: str = "{}",
                profiles: str = "[]", triggers: str = "[]") -> str:
    try:
        seq = json.loads(tool_sequence) if isinstance(tool_sequence, str) else tool_sequence
        required = json.loads(required_inputs) if isinstance(required_inputs, str) else required_inputs
        defaults = json.loads(input_defaults) if isinstance(input_defaults, str) else input_defaults
        profile_names = json.loads(profiles) if isinstance(profiles, str) else profiles
        trigger_phrases = json.loads(triggers) if isinstance(triggers, str) else triggers
    except json.JSONDecodeError as e:
        return json.dumps({"status": "error", "message": f"Invalid JSON: {e}"})
    result = save_skill(
        name, description, seq, required_inputs=required,
        input_defaults=defaults, profiles=profile_names,
        triggers=trigger_phrases,
    )
    return json.dumps(result)


@register_tool(
    "run_skill",
    "Execute a saved skill with input values. inputs is a JSON object "
    "mapping variable names to values. Each step's output becomes available "
    "as a variable for subsequent steps.",
    category="toolmaker",
    parallel_safe=False,
)
def _run_skill(name: str, inputs: str) -> str:
    try:
        inp = json.loads(inputs) if isinstance(inputs, str) else inputs
    except json.JSONDecodeError as e:
        return json.dumps({"status": "error", "message": f"Invalid JSON: {e}"})
    result = run_skill(name, inp)
    # Simplify output — don't dump full results context
    if result.get("status") == "ok":
        last_result = result["results"][-1]["result"] if result["results"] else ""
        return f"Skill '{name}' completed ({result['steps']} steps). Last result: {str(last_result)[:2000]}"
    return json.dumps(result)


@register_tool(
    "list_skills",
    "List all saved reusable skills with descriptions and usage stats.",
    category="toolmaker",
)
def _list_skills() -> str:
    skills = list_skills()
    if not skills:
        return "No skills saved yet. Use save_skill to capture reusable patterns."
    lines = []
    for s in skills:
        used = f", used {s['use_count']}x" if s["use_count"] else ""
        quality = (f", quality {s['quality_score']:.2f}"
                   if isinstance(s.get("quality_score"), (int, float))
                   else "")
        lines.append(
            f"  {s['name']}: {s['description']} "
            f"({s['steps']} steps, {s.get('status', 'candidate')}"
            f"{quality}{used})")
    return f"{len(skills)} skill(s):\n" + "\n".join(lines)


@register_tool(
    "set_skill_status",
    "Review an executable skill by marking it active, candidate, rejected, "
    "archived, or test. Activation requires a quality score of at least 0.8.",
    category="toolmaker",
    parallel_safe=False,
)
def _set_skill_status(name: str, status: str,
                      quality_score: float = None) -> str:
    allowed, reason = _toolmaker_allowed_for_profile()
    if not allowed:
        return json.dumps({
            "status": "error",
            "message": f"skill review refused by profile gate: {reason}",
        })
    return json.dumps(set_skill_status(
        name, status, quality_score=quality_score))


@register_tool(
    "create_agent_tool",
    "Create a tool backed by a sub-agent. The tool accepts a 'task' string and runs "
    "a sub-agent with the given system_prompt to handle it. Useful for creating "
    "specialist tools (e.g., a 'code_reviewer' tool that internally uses an agent).",
    category="toolmaker",
    parallel_safe=False,
)
def _create_agent_tool(name: str, description: str, system_prompt: str,
                       max_steps: str = "10", port: str = "8080") -> str:
    result = create_agent_tool(name, description, system_prompt,
                               max_steps=int(max_steps), port=int(port))
    return json.dumps(result)


@register_tool(
    "fix_skill",
    "Fix a broken skill by sending it to the LLM with an error description. "
    "The model analyzes the skill's tool sequence and returns a corrected version.",
    category="toolmaker",
    parallel_safe=False,
)
def _fix_skill(name: str, error_description: str) -> str:
    result = fix_skill(name, error_description)
    return json.dumps(result)


@register_tool(
    "derive_skill",
    "Create a new skill by modifying an existing one. The LLM adapts the base skill's "
    "tool sequence for the new purpose. Great for creating variants of proven patterns.",
    category="toolmaker",
    parallel_safe=False,
)
def _derive_skill(existing_name: str, new_name: str, modification: str) -> str:
    result = derive_skill(existing_name, new_name, modification)
    return json.dumps(result)


@register_tool(
    "auto_capture_skill",
    "Scan conversation messages for tool call patterns and extract a skill sequence. "
    "Returns the extracted steps without saving — use save_skill to persist. "
    "messages_json: JSON array of conversation messages.",
    category="toolmaker",
)
def _auto_capture_skill(messages_json: str) -> str:
    try:
        msgs = json.loads(messages_json) if isinstance(messages_json, str) else messages_json
    except json.JSONDecodeError as e:
        return json.dumps({"status": "error", "message": f"Invalid JSON: {e}"})
    result = auto_capture_skill(msgs)
    if result is None:
        return json.dumps({"status": "skip", "message": "No tool calls found or quality too low"})
    return json.dumps(result)
