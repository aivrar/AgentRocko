"""Per-call context propagation for profile, memory scope, and session.

Tools that are profile-scoped (memory_tools, knowledge tools) need to know
which profile the current agent call is running under. The tool registry's
dispatch() signature is fixed (name, args) so we can't thread profile_name
as an explicit parameter without polluting every tool's schema.

Instead the Agent sets these contextvars at dispatch time and memory tools
read them. Using contextvars (not a plain threading.local) lets us copy the
context into ThreadPoolExecutor workers via contextvars.copy_context().run().
"""
import contextvars
import os

_current_profile: contextvars.ContextVar = contextvars.ContextVar(
    "agent_profile_name", default="default"
)

# Profile identity and memory identity are intentionally separate.  Multiple
# profiles may share one memory scope, while another profile may inherit only
# selected default blocks into a private scope.  Keeping a distinct contextvar
# lets tools honor that contract without losing the profile name used by
# permissions, routing, telemetry, and skill selection.
_current_memory_scope: contextvars.ContextVar = contextvars.ContextVar(
    "agent_memory_scope", default=""
)

_current_learning_enabled: contextvars.ContextVar = contextvars.ContextVar(
    "agent_learning_enabled", default=True
)

_current_session_id: contextvars.ContextVar = contextvars.ContextVar(
    "agent_session_id", default=""
)

# Explicit managed-operation identity.  Empty means ordinary chat.  Keeping
# this request-scoped prevents the global tool registry from capturing one
# operation id and leaking it into another concurrent session.
_current_managed_operation_id: contextvars.ContextVar = contextvars.ContextVar(
    "agent_managed_operation_id", default=""
)

# Exact lease for one bounded managed-supervisor turn.  Operation identity
# alone is not enough: a paused/revised operation can retain the same id while
# an obsolete provider response is still unwinding.  Durable mutation paths
# compare this request-scoped lease with the record under the operation lock.
_current_managed_supervisor_turn_id: contextvars.ContextVar = contextvars.ContextVar(
    "agent_managed_supervisor_turn_id", default=""
)

# Read-only filesystem scope owned by the active managed operation.  This is
# separate from expected/allowed write paths: an orchestrator needs to inspect
# and index its project tree before it can assign exact artifacts, but that
# must not silently grant broad write access to the same tree.
_current_managed_workspace_root: contextvars.ContextVar = contextvars.ContextVar(
    "agent_managed_workspace_root", default=""
)

# Optional per-request fleet boundary.  An empty tuple means ordinary
# unrestricted fleet routing; a non-empty tuple is a hard allowlist that must
# follow synchronous children and be copied explicitly into deferred peers.
_current_allowed_model_ports: contextvars.ContextVar = contextvars.ContextVar(
    "agent_allowed_model_ports", default=()
)

# Exact request-local tool visibility. ``None`` means the Agent delegates
# visibility to its profile/categories; an empty tuple means no domain tools
# are visible. Lazy discovery tools consult this boundary so they cannot
# describe a tool that the same Agent request will reject at dispatch time.
_current_allowed_tools: contextvars.ContextVar = contextvars.ContextVar(
    "agent_allowed_tools", default=None
)

_current_disallowed_tools: contextvars.ContextVar = contextvars.ContextVar(
    "agent_disallowed_tools", default=()
)

# A managed hosted-endpoint turn may delegate one bounded helper wave through
# the same receipt-producing helper service used by native CLI runtimes.  The
# grant object is minted by bridge_agent for that request only and travels into
# the stream producer through copy_context().  Keeping it request-scoped avoids
# putting operation authority in the process-global tool registry.
_current_delegation_grant: contextvars.ContextVar = contextvars.ContextVar(
    "agent_delegation_grant", default=None
)

# Browser-only authority for a leaf hosted helper.  Hosted helpers clear the
# general delegation grant so they cannot recursively fan out or mutate the
# managed operation.  A browser specialist still needs the exact parent-owned
# preview lease for one bounded UI check, so that narrower capability travels
# in its own request-local context variable.
_current_browser_grant: contextvars.ContextVar = contextvars.ContextVar(
    "agent_browser_grant", default=None
)

_current_sandbox_mode: contextvars.ContextVar = contextvars.ContextVar(
    "agent_sandbox_mode", default="light"
)

# SEC-CRIT-2: per-request capability granting the agent permission to run
# package-install / remote-code-fetch shell commands (pip/apt/git clone/...).
# Default False (deny). A trusted profile or a HITL-approval flow sets this
# to True for the scope of a request; tools/builtin._agent_install_allowed
# reads it. Travels through copy_context() like the other request-scoped vars.
_current_install_allowed: contextvars.ContextVar = contextvars.ContextVar(
    "agent_install_allowed", default=False
)


def get_profile() -> str:
    return _current_profile.get()


def set_profile(name: str):
    return _current_profile.set(name or "default")


def reset_profile(token) -> None:
    try:
        _current_profile.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass  # stale / wrong-type / already-used token from a prior context


def get_memory_scope() -> str:
    """Return the active storage scope.

    Falling back to the current profile preserves legacy callers that only
    publish ``set_profile``.  Runtime Agent paths explicitly publish both.
    """
    return _current_memory_scope.get() or get_profile() or "default"


def set_memory_scope(name: str):
    return _current_memory_scope.set(name or "default")


def reset_memory_scope(token) -> None:
    try:
        _current_memory_scope.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


def get_allowed_tools():
    """Return the exact request-local tool allowlist, or ``None``."""
    value = _current_allowed_tools.get()
    return None if value is None else tuple(value)


def set_allowed_tools(names):
    value = None if names is None else tuple(sorted({
        str(name or "").strip() for name in names if str(name or "").strip()
    }))
    return _current_allowed_tools.set(value)


def reset_allowed_tools(token) -> None:
    try:
        _current_allowed_tools.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


def get_disallowed_tools():
    """Return the request-local tool deny set."""
    return tuple(_current_disallowed_tools.get() or ())


def set_disallowed_tools(names):
    value = tuple(sorted({
        str(name or "").strip() for name in (names or ())
        if str(name or "").strip()
    }))
    return _current_disallowed_tools.set(value)


def reset_disallowed_tools(token) -> None:
    try:
        _current_disallowed_tools.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


def get_learning_enabled() -> bool:
    return bool(_current_learning_enabled.get())


def set_learning_enabled(enabled: bool):
    return _current_learning_enabled.set(bool(enabled))


def reset_learning_enabled(token) -> None:
    try:
        _current_learning_enabled.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


def get_session_id() -> str:
    return _current_session_id.get()


def set_session_id(sid: str):
    return _current_session_id.set(sid or "")


def reset_session_id(token) -> None:
    """Symmetric with reset_profile — needed so direct tool-call handlers
    can scope ``set_session_id`` without leaking into the next request
    on the same worker thread. (audit 2026-04-19)"""
    try:
        _current_session_id.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass  # stale / wrong-type / already-used token from a prior context


def get_managed_operation_id() -> str:
    return _current_managed_operation_id.get()


def set_managed_operation_id(operation_id: str):
    return _current_managed_operation_id.set(operation_id or "")


def reset_managed_operation_id(token) -> None:
    try:
        _current_managed_operation_id.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


def get_managed_supervisor_turn_id() -> str:
    return str(_current_managed_supervisor_turn_id.get() or "")


def set_managed_supervisor_turn_id(turn_id: str):
    return _current_managed_supervisor_turn_id.set(str(turn_id or "").strip())


def reset_managed_supervisor_turn_id(token) -> None:
    try:
        _current_managed_supervisor_turn_id.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


def get_managed_workspace_root() -> str:
    return str(_current_managed_workspace_root.get() or "")


def set_managed_workspace_root(path: str):
    return _current_managed_workspace_root.set(str(path or "").strip())


def reset_managed_workspace_root(token) -> None:
    try:
        _current_managed_workspace_root.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


def get_allowed_model_ports() -> tuple[int, ...]:
    return tuple(_current_allowed_model_ports.get() or ())


def set_allowed_model_ports(ports):
    normalized = []
    for value in ports or ():
        try:
            port = int(value)
        except (TypeError, ValueError):
            continue
        if 1 <= port <= 65535 and port not in normalized:
            normalized.append(port)
    return _current_allowed_model_ports.set(tuple(normalized))


def reset_allowed_model_ports(token) -> None:
    try:
        _current_allowed_model_ports.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


def get_delegation_grant():
    return _current_delegation_grant.get()


def set_delegation_grant(grant):
    return _current_delegation_grant.set(grant)


def reset_delegation_grant(token) -> None:
    try:
        _current_delegation_grant.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


def get_browser_grant():
    """Return browser-only authority, falling back to a full turn grant.

    Native/primary turns already carry the full delegation grant.  Leaf hosted
    helpers instead receive only ``_current_browser_grant`` so browser tools do
    not accidentally expose fleet delegation.
    """
    return _current_browser_grant.get() or _current_delegation_grant.get()


def set_browser_grant(grant):
    return _current_browser_grant.set(grant)


def reset_browser_grant(token) -> None:
    try:
        _current_browser_grant.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


def get_sandbox_mode() -> str:
    return _current_sandbox_mode.get()


def set_sandbox_mode(mode: str):
    return _current_sandbox_mode.set(mode or "light")


def reset_sandbox_mode(token) -> None:
    try:
        _current_sandbox_mode.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


def get_install_allowed() -> bool:
    return bool(_current_install_allowed.get())


def set_install_allowed(allowed: bool):
    return _current_install_allowed.set(bool(allowed))


def reset_install_allowed(token) -> None:
    try:
        _current_install_allowed.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


# ── Audit P3 (2026-04-20): policy-pipeline publication ───────────
#
# ``agent.agent_loop.Agent`` applies middleware + permission + HITL via
# its ``_run_on_tool_call`` / ``_run_after_tool`` methods. Callers that
# dispatch tools OUTSIDE the Agent's direct execution (workflow engine,
# run_skill inside agent_toolmaker, the bridge's /api/tools direct
# handler) previously called ``registry.dispatch_raising`` directly and
# bypassed all of it — audit H6.
#
# These two contextvars let the Agent "publish" its bound policy methods
# on entry to tool execution; ``agent.agent_dispatch.dispatch_with_policy``
# reads them and applies the same pipeline. The original §7 caveat
# ("agent_context already has permission_evaluator") was wrong — that
# contextvar did not exist. These two are it.
#
# Type of ``policy_check``:
#   Callable[[dict], Optional[str]]  — takes a tool-call dict with keys
#   ``name`` / ``arguments``, returns a block-reason string or None.
#
# Type of ``policy_after_tool``:
#   Callable[[dict, Any, bool, float], Any] — takes (tc, result,
#   is_error, elapsed_ms), returns the possibly-modified result for the
#   caller to consume.
#
# Default None means "no policy pipeline active" — ``dispatch_with_policy``
# then behaves exactly like ``registry.dispatch_raising``. This keeps
# the HTTP /api/tools direct path behaving as before when no Agent is
# wrapping the call.
_current_policy_check: contextvars.ContextVar = contextvars.ContextVar(
    "agent_policy_check", default=None,
)

_current_policy_after_tool: contextvars.ContextVar = contextvars.ContextVar(
    "agent_policy_after_tool", default=None,
)


def get_policy_check():
    return _current_policy_check.get()


def set_policy_check(fn):
    """Publish the active on_tool_call policy check. ``fn`` must accept a
    tool-call dict and return a block-reason string or None. Returns a
    token for ``reset_policy_check``."""
    return _current_policy_check.set(fn)


def reset_policy_check(token) -> None:
    try:
        _current_policy_check.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


def get_policy_after_tool():
    return _current_policy_after_tool.get()


def set_policy_after_tool(fn):
    """Publish the active after_tool middleware callable. Returns a
    token for ``reset_policy_after_tool``."""
    return _current_policy_after_tool.set(fn)


def reset_policy_after_tool(token) -> None:
    try:
        _current_policy_after_tool.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


# ── Wave 1 F2: attribution contextvars ────────────────────────────
#
# Six additional contextvars that travel through the existing
# ``copy_context().run()`` call sites (verified green across 6 of 6 submit
# sites — agent_loop parallel + serial dispatch, agent_pool spawn_parallel,
# middleware ShadowCritic + ToolResultReviewer, workflow fan_out). HTTP
# worker threads (bridge.py:619) and daemon background threads
# (background_task, fleet watchers, vllm_services updates, etc.) are
# intentional non-propagating boundaries — ``trajectory_id`` is MINTED at
# the HTTP request entry, not inherited.
#
# Defaults are empty strings rather than None so consumers can call
# ``.get()`` unconditionally and compare with ``if x:``.

_current_trajectory_id: contextvars.ContextVar = contextvars.ContextVar(
    "agent_trajectory_id", default=""
)

_current_span_parent_id: contextvars.ContextVar = contextvars.ContextVar(
    "agent_span_parent_id", default=""
)

_current_agent_id: contextvars.ContextVar = contextvars.ContextVar(
    "agent_agent_id", default=""
)

_current_agent_role: contextvars.ContextVar = contextvars.ContextVar(
    "agent_agent_role", default=""
)

_current_peer_channel_id: contextvars.ContextVar = contextvars.ContextVar(
    "agent_peer_channel_id", default=""
)

_current_resource_budget_id: contextvars.ContextVar = contextvars.ContextVar(
    "agent_resource_budget_id", default=""
)

# Wave 3 #50 — parent trajectory + spawn depth. Orchestrator sets these
# before handing a subtask off to the agent pool; the child's
# ``TrajectoryHeader`` reads them so the child→parent link is first-
# class in every trajectory arc.
_current_parent_trajectory_id: contextvars.ContextVar = contextvars.ContextVar(
    "agent_parent_trajectory_id", default=""
)

_current_spawn_depth: contextvars.ContextVar = contextvars.ContextVar(
    "agent_spawn_depth", default=0
)

# Wave 4 F9 — Agent._step mirrored to a contextvar so tool handlers
# (e.g. write_file / edit_file) can read the current turn index without
# the agent dispatch having to thread it through every call site.
# Checkpoints are keyed by (session_id, turn_id = agent._step).
_current_agent_step: contextvars.ContextVar = contextvars.ContextVar(
    "agent_current_step", default=0
)

_current_expected_write_paths: contextvars.ContextVar = contextvars.ContextVar(
    "agent_expected_write_paths", default=()
)

_current_allowed_write_paths: contextvars.ContextVar = contextvars.ContextVar(
    "agent_allowed_write_paths", default=()
)

_current_required_artifact_refs: contextvars.ContextVar = contextvars.ContextVar(
    "agent_required_artifact_refs", default=()
)

# Wave 4 — shared tree-depth cap used by BOTH AgentPool.spawn and
# spawn_peer. Pool keeps its own internal ``_nesting_depth`` contextvar
# for historical reasons, but the overall depth check always reads the
# max of pool nesting + spawn_depth against MAX_SPAWN_DEPTH.
MAX_SPAWN_DEPTH = int(os.environ.get("TQ_ORCHESTRATOR_MAX_DEPTH",
                                     os.environ.get("TQ_MAX_SPAWN_DEPTH", "3")))


def get_trajectory_id() -> str:
    return _current_trajectory_id.get()


def set_trajectory_id(tid: str):
    return _current_trajectory_id.set(tid or "")


def reset_trajectory_id(token) -> None:
    try:
        _current_trajectory_id.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


def get_span_parent_id() -> str:
    return _current_span_parent_id.get()


def set_span_parent_id(sid: str):
    """Set the parent span id for any child span opened after this call.

    Wave 1 contract: ``Span.__enter__`` / ``Span.__exit__`` in
    ``agent_telemetry.py`` own this var — they set it on entry so a
    nested Span sees the correct parent, and reset on exit. Other callers
    should not normally touch it; the contextvar exists so the parent
    relationship survives ThreadPoolExecutor hops (where the Span object
    itself does not travel)."""
    return _current_span_parent_id.set(sid or "")


def reset_span_parent_id(token) -> None:
    try:
        _current_span_parent_id.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


def get_agent_id() -> str:
    return _current_agent_id.get()


def set_agent_id(aid: str):
    """Per-``Agent`` instance UUID. Set in ``Agent.__init__`` so every
    tool call / event / trajectory step emitted while that agent is
    active can be attributed back to it. Peer sub-agents get their own
    id; the top-level agent's id still travels as context to them via
    the usual ``copy_context`` propagation, but peers overwrite it with
    ``set_agent_id`` immediately after spawn so the peer's own work is
    attributed correctly."""
    return _current_agent_id.set(aid or "")


def reset_agent_id(token) -> None:
    try:
        _current_agent_id.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


def get_agent_role() -> str:
    return _current_agent_role.get()


def set_agent_role(role: str):
    """Human-readable role: ``"default"`` / ``"orchestrator"`` /
    ``"peer-cartographer"`` / etc. Set alongside ``set_agent_id`` in
    ``Agent.__init__``; used by F4 trajectory headers and F3 event
    attribution."""
    return _current_agent_role.set(role or "")


def reset_agent_role(token) -> None:
    try:
        _current_agent_role.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


def get_peer_channel_id() -> str:
    return _current_peer_channel_id.get()


def set_peer_channel_id(cid: str):
    """Populated by the Wave 4 ``spawn_peer`` primitive; empty string on
    the primary agent. Distinguishes events emitted by a peer from
    events emitted by the orchestrator calling ``ask_peer`` against
    it."""
    return _current_peer_channel_id.set(cid or "")


def reset_peer_channel_id(token) -> None:
    try:
        _current_peer_channel_id.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


def get_resource_budget_id() -> str:
    return _current_resource_budget_id.get()


def set_resource_budget_id(bid: str):
    """Scaffolded for Wave 3's E2 resource budget ledger. Unused in Wave
    1 but declared here so the contextvar travels from day one — later
    waves don't need a propagation audit."""
    return _current_resource_budget_id.set(bid or "")


def reset_resource_budget_id(token) -> None:
    try:
        _current_resource_budget_id.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


# ── Wave 3 #50: parent trajectory + spawn depth ───────────────


def get_parent_trajectory_id() -> str:
    return _current_parent_trajectory_id.get()


def set_parent_trajectory_id(tid: str):
    return _current_parent_trajectory_id.set(tid or "")


def reset_parent_trajectory_id(token) -> None:
    try:
        _current_parent_trajectory_id.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


def get_spawn_depth() -> int:
    return int(_current_spawn_depth.get() or 0)


def set_spawn_depth(depth: int):
    return _current_spawn_depth.set(int(depth or 0))


def reset_spawn_depth(token) -> None:
    try:
        _current_spawn_depth.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


# ── Wave 4 F9: agent-step mirror ───────────────────────────────


def get_current_agent_step() -> int:
    return int(_current_agent_step.get() or 0)


def set_current_agent_step(step: int):
    return _current_agent_step.set(int(step or 0))


def reset_current_agent_step(token) -> None:
    try:
        _current_agent_step.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


def get_expected_write_paths() -> tuple[str, ...]:
    return tuple(_current_expected_write_paths.get() or ())


def set_expected_write_paths(paths):
    normalized = tuple(
        str(path) for path in (paths or []) if str(path or "").strip()
    )
    return _current_expected_write_paths.set(normalized)


def reset_expected_write_paths(token) -> None:
    try:
        _current_expected_write_paths.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


def get_allowed_write_paths() -> tuple[str, ...]:
    return tuple(_current_allowed_write_paths.get() or ())


def set_allowed_write_paths(paths):
    normalized = tuple(
        str(path) for path in (paths or []) if str(path or "").strip()
    )
    return _current_allowed_write_paths.set(normalized)


def reset_allowed_write_paths(token) -> None:
    try:
        _current_allowed_write_paths.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


def get_required_artifact_refs() -> tuple[str, ...]:
    return tuple(_current_required_artifact_refs.get() or ())


def set_required_artifact_refs(refs):
    normalized = tuple(
        str(ref) for ref in (refs or []) if str(ref or "").strip()
    )
    return _current_required_artifact_refs.set(normalized)


def reset_required_artifact_refs(token) -> None:
    try:
        _current_required_artifact_refs.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass


# ── Wave 9.J7: sleep-time writer role ──────────────────────────
#
# When a peer spawned with ``role="sleep_time_keeper"`` runs its turn,
# ``agent_peers._peer_main`` sets this contextvar to ``"sleep_time_keeper"``.
# The ``memory_block_write`` tool reads it and passes ``writer_role`` to
# ``MemoryStore.block_write``, which then enforces that the target label
# is in ``TQ_SLEEP_TIME_WRITABLE_LABELS``. Primary-agent writes leave the
# var empty and bypass the check entirely.

_current_sleep_time_writer_role: contextvars.ContextVar = contextvars.ContextVar(
    "agent_sleep_time_writer_role", default=""
)


def get_sleep_time_writer_role() -> str:
    return _current_sleep_time_writer_role.get()


def set_sleep_time_writer_role(role: str):
    return _current_sleep_time_writer_role.set(role or "")


def reset_sleep_time_writer_role(token) -> None:
    try:
        _current_sleep_time_writer_role.reset(token)
    except (ValueError, TypeError, RuntimeError):
        pass
