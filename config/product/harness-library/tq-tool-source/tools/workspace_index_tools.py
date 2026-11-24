"""Agent tools for the shared, bounded workspace index."""
from __future__ import annotations

import json
import os
import sqlite3

from agent.agent_tools import register_tool
from agent.workspace_index import (
    WorkspaceIndexError,
    get_workspace_index,
    prune_workspace_indexes,
)
from tools.builtin import (
    _active_managed_workspace_root,
    _managed_workspace_scope,
    _validate_agent_read_path as _validate_agent_path,
)


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _root(value: str) -> str:
    requested = str(value or "").strip()
    managed_root = _active_managed_workspace_root()
    if managed_root:
        # Tool schemas historically advertised /opt/app as their default.
        # Hosted workers therefore sent that literal even while attached to a
        # different managed workspace.  Bind omitted/schema-default roots to
        # the operation root and reject cross-workspace catalog access.
        if not requested or requested == "/opt/app":
            requested = managed_root
        scope_root, _prefix = _managed_workspace_scope(requested)
        if scope_root is None:
            raise WorkspaceIndexError(
                "workspace root is outside the active managed workspace"
            )
    validated = _validate_agent_path(requested)
    if validated is None:
        raise WorkspaceIndexError("workspace root is outside the allowed filesystem scope")
    if not os.path.isdir(validated):
        raise WorkspaceIndexError("workspace root is not a directory")
    return validated


def _error(exc: Exception) -> str:
    return _json({"ok": False, "error": str(exc)})


_WORKSPACE_SEARCH_MODE_ALIASES = {
    "auto": "all",
    "any": "all",
    "hybrid": "all",
    "mixed": "all",
    "file": "path",
    "files": "path",
    "filename": "path",
    "filenames": "path",
    "name": "path",
    "pathname": "path",
    "content": "text",
    "contents": "text",
    "code": "text",
    "fulltext": "text",
    "full_text": "text",
    "symbols": "symbol",
    "identifier": "symbol",
    "definition": "symbol",
    "relations": "relation",
    "reference": "relation",
    "references": "relation",
    "import": "relation",
    "imports": "relation",
    "dependency": "relation",
    "dependencies": "relation",
}


def _workspace_search_mode(value: str) -> str:
    mode = str(value or "all").strip().casefold().replace("-", "_")
    return _WORKSPACE_SEARCH_MODE_ALIASES.get(mode, mode)


@register_tool(
    "workspace_index",
    "Inspect, refresh, verify, optimize, or prune one shared workspace catalog. "
    "action=status and action=verify are read-only; "
    "action=refresh performs one bounded scan that honors Git ignores, skips vendor/"
    "generated/cache/output trees, indexes metadata broadly, and indexes text only "
    "within explicit file, byte, and time budgets. For a focused question, search "
    "the durable catalog first and refresh only after an empty/stale result. Use "
    "status before broad repository or archive exploration instead of repeatedly "
    "walking the tree.",
    category="filesystem",
    parallel_safe=False,
)
def workspace_index(
    root: str = "/opt/app",
    action: str = "status",
    force: bool = False,
    max_files: int = 100000,
    max_file_kb: int = 512,
    max_content_mb: int = 16,
    max_seconds: int = 8,
    include_generated: bool = False,
) -> str:
    try:
        index = get_workspace_index(_root(root))
        action_name = str(action or "status").strip().casefold()
        if action_name == "status":
            status = index.status()
            if int(status.get("files") or 0) > 0:
                next_action = (
                    "The durable catalog is queryable. Search it first; do not "
                    "refresh solely because inventory_complete is false. Refresh "
                    "once only after an empty/stale result or when the user "
                    "explicitly requires current whole-tree coverage."
                )
            else:
                next_action = (
                    "The catalog has no indexed files. Run one bounded refresh "
                    "before searching."
                )
            return _json({
                "ok": True,
                "operation": "status",
                "next_action": next_action,
                **status,
            })
        if action_name == "verify":
            return _json({"operation": "verify", **index.verify()})
        if action_name == "optimize":
            return _json({"operation": "optimize", **index.optimize()})
        if action_name == "prune":
            return _json({
                "ok": True,
                "operation": "prune",
                **prune_workspace_indexes(),
            })
        if action_name != "refresh":
            raise WorkspaceIndexError(
                "workspace_index action must be status, refresh, verify, optimize, or prune"
            )
        result = index.refresh(
            force=bool(force),
            max_files=max_files,
            max_file_bytes=max_file_kb * 1024,
            max_content_bytes=max_content_mb * 1024 * 1024,
            max_seconds=max_seconds,
            include_generated=bool(include_generated),
        )
        truncation_reason = str(result.get("truncation_reason") or "")
        if not result.get("truncated"):
            next_action = "Inventory is complete; use paginated inventory/search/read tools."
        elif truncation_reason in {"file_budget", "inventory_limit"}:
            next_action = (
                "Increase max_files within the hard clamp or index the relevant "
                "subdirectory as its own root; the same file-limited request will "
                "not reveal later paths."
            )
        elif truncation_reason == "resource_pressure":
            next_action = (
                "Do not retry immediately. Continue using the durable partial "
                "catalog and retry one bounded refresh after host I/O pressure clears."
            )
        else:
            next_action = (
                "Use the durable partial catalog for this turn. Do not call another "
                "refresh in the same turn; a later turn or bounded maintenance pass "
                "can advance coverage."
            )
        return _json({
            "ok": True,
            "operation": "refresh",
            "next_action": next_action,
            **result,
        })
    except (WorkspaceIndexError, OSError, ValueError, TypeError) as exc:
        return _error(exc)


@register_tool(
    "workspace_inventory",
    "List a workspace catalog page without walking the filesystem again. Returns an "
    "opaque next_cursor for the next stable page. Filter by prefix, kind, language, "
    "role, or Git state; excluded roots are hidden unless include_excluded=true.",
    category="filesystem",
    parallel_safe=True,
)
def workspace_inventory(
    root: str = "/opt/app",
    cursor: str = "",
    limit: int = 25,
    prefix: str = "",
    kind: str = "",
    language: str = "",
    role: str = "",
    git_state: str = "",
    include_excluded: bool = False,
) -> str:
    try:
        result = get_workspace_index(_root(root)).inventory(
            cursor=cursor,
            limit=limit,
            prefix=prefix,
            kind=kind,
            language=language,
            role=role,
            git_state=git_state,
            include_excluded=include_excluded,
        )
        if not result.get("items") and prefix and not cursor:
            result["next_action"] = (
                "The prefix filter matches repository-relative paths, not symbols "
                "or file content. Use workspace_search for a name or identifier; "
                "do not retry guessed inventory prefixes."
            )
        return _json({"ok": True, **result})
    except (WorkspaceIndexError, OSError, ValueError, TypeError, sqlite3.Error) as exc:
        return _error(exc)


@register_tool(
    "workspace_search",
    "Search the shared workspace catalog with stable cursor pagination. mode=all "
    "combines ranked path, symbol, import/reference relation, and indexed-text "
    "matches; path, symbol, relation, or text restricts the search. A zero-result "
    "text search falls back to structural symbols so large first-party source is "
    "not mistaken for missing content. Use filters to keep results task-specific. "
    "The tool reads "
    "only the bounded SQLite index and refreshes paths changed through TQ file tools.",
    category="filesystem",
    parallel_safe=True,
)
def workspace_search(
    query: str,
    root: str = "/opt/app",
    mode: str = "all",
    cursor: str = "",
    limit: int = 20,
    prefix: str = "",
    extension: str = "",
    language: str = "",
    role: str = "",
    git_state: str = "",
) -> str:
    try:
        index = get_workspace_index(_root(root))
        index_status = index.status()
        result = index.search(
            query,
            mode=_workspace_search_mode(mode),
            cursor=cursor,
            limit=limit,
            prefix=prefix,
            extension=extension,
            language=language,
            role=role,
            git_state=git_state,
        )
        result["index_status"] = index_status
        if not result.get("results") and not cursor:
            if index_status.get("refresh_needed"):
                result["next_action"] = (
                    "The catalog needs refresh, so an empty result is not proof "
                    "that the name is absent. Call workspace_index once with "
                    "action=refresh, then repeat this exact search once."
                )
            else:
                result["next_action"] = (
                    "No indexed match exists for this query. Do not repeat the same "
                    "query in another mode or rescan the workspace. Search one "
                    "distinctive related identifier from the request, or report that "
                    "the requested name is absent."
                )
        return _json({"ok": True, **result})
    except (WorkspaceIndexError, OSError, ValueError, TypeError, sqlite3.Error) as exc:
        return _error(exc)


@register_tool(
    "workspace_describe",
    "Describe one indexed workspace file without walking the tree. Returns its "
    "deterministic purpose summary, symbols, imports/references, reverse incoming "
    "connections, and related tests. Use after workspace_search identifies a likely "
    "implementation file and before reading unrelated dependencies.",
    category="filesystem",
    parallel_safe=True,
)
def workspace_describe(
    path: str,
    root: str = "/opt/app",
    limit: int = 100,
) -> str:
    try:
        index = get_workspace_index(_root(root))
        try:
            result = index.describe(path, limit=limit)
        except WorkspaceIndexError as exc:
            if "stale because the file changed" not in str(exc):
                raise
            index.refresh_dirty(event_only=True)
            result = index.describe(path, limit=limit)
            result["refreshed_stale_path"] = True
        return _json({"ok": True, **result})
    except (WorkspaceIndexError, OSError, ValueError, TypeError, sqlite3.Error) as exc:
        return _error(exc)


@register_tool(
    "workspace_read",
    "Read one bounded page from an indexed workspace file. Returns numbered lines and "
    "an opaque next_cursor whose byte offset makes sequential reads efficient even for "
    "large files. A changed file invalidates the cursor instead of returning stale data. "
    "This reads content but is not a Canvas publication gateway; when the user explicitly "
    "asks to display an existing file, call canvas_open_artifact once.",
    category="filesystem",
    parallel_safe=True,
)
def workspace_read(
    path: str,
    root: str = "/opt/app",
    cursor: str = "",
    start_line: int = 1,
    limit: int = 200,
) -> str:
    try:
        index = get_workspace_index(_root(root))
        try:
            result = index.read_page(
                path=path,
                cursor=cursor,
                start_line=start_line,
                limit=limit,
            )
        except WorkspaceIndexError as exc:
            # A first-page read is allowed one bounded incremental refresh.
            # This keeps externally edited source usable without weakening the
            # cursor contract: an actual pagination cursor remains fail-closed
            # when its snapshot changes.
            if cursor or "stale because the file changed" not in str(exc):
                raise
            index.refresh_dirty(event_only=True)
            result = index.read_page(
                path=path,
                cursor="",
                start_line=start_line,
                limit=limit,
            )
            result["refreshed_stale_path"] = True
        return _json({"ok": True, **result})
    except (WorkspaceIndexError, OSError, ValueError, TypeError, sqlite3.Error) as exc:
        return _error(exc)
