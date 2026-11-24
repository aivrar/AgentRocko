"""Least-privilege MCP tools for native Codex/Grok turns.

This is intentionally separate from :mod:`agent.agent_mcp_server`. Native
subscription agents receive only the fleet, browser, workspace, operation,
connector, and read-only system groups routed for the current turn. They cannot use this MCP surface to
load/unload models, inspect credentials, mutate unrelated TQ state, or
recursively spawn the outer orchestrator.

The bridge mints a random capability for one native turn and supplies it only
to this stdio process.  The capability is accepted solely by
``/api/remote/runtime/delegate`` and expires when the parent turn ends.
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any, Optional
import urllib.error
import urllib.request
from urllib.parse import urlparse

try:
    from mcp.server.fastmcp import FastMCP
except Exception as exc:  # pragma: no cover - startup produces the real hint
    FastMCP = None  # type: ignore[assignment]
    _IMPORT_ERROR = str(exc)
else:
    _IMPORT_ERROR = ""


_PATH = "/api/remote/runtime/delegate"
_MAX_RESPONSE_BYTES = 16 * 1024 * 1024

# A delegated model turn may legitimately run for several minutes, but the
# workspace inspection calls below are individually bounded by the bridge.
# Do not let one lost HTTP response hold the native CLI until the parent-turn
# timeout.  These are transport ceilings, not execution budgets: callers may
# still configure a lower global timeout through the existing environment
# setting.
_ACTION_HTTP_TIMEOUT_CEILINGS = {
    "workspace_status": 15,
    "workspace_git_snapshot": 25,
    "workspace_publication_manifest": 30,
    "workspace_inventory": 30,
    "workspace_search": 30,
    "workspace_describe": 30,
    "workspace_read": 30,
}


def _http_timeout_seconds(action: str, payload: dict[str, Any]) -> int:
    configured = max(5, min(3600, int(os.environ.get(
        "TQ_NATIVE_HELPER_HTTP_TIMEOUT_SECONDS", "305"
    ))))
    if action == "workspace_refresh":
        requested = max(1, min(60, int(payload.get("max_seconds") or 8)))
        return min(configured, requested + 10)
    ceiling = _ACTION_HTTP_TIMEOUT_CEILINGS.get(action)
    return min(configured, ceiling) if ceiling is not None else configured


def _bridge_url() -> str:
    raw = str(os.environ.get("TQ_BRIDGE_URL") or "http://127.0.0.1:10090")
    parsed = urlparse(raw)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
        or parsed.username is not None
        or parsed.password is not None
        or not parsed.port
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise RuntimeError("TQ_BRIDGE_URL must be an uncredentialed loopback HTTP URL")
    return raw.rstrip("/")


def _call(action: str, **payload: Any) -> str:
    token = str(os.environ.get("TQ_DELEGATION_TOKEN") or "").strip()
    if not token:
        return json.dumps({
            "ok": False,
            "error": "TQ scoped helpers are not enabled for this native turn",
        })
    body = json.dumps({"action": action, **payload}, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        _bridge_url() + _PATH,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        timeout = _http_timeout_seconds(action, payload)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(_MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raw = exc.read(_MAX_RESPONSE_BYTES + 1)
    except (OSError, TimeoutError) as exc:
        return json.dumps({
            "ok": False,
            "error": f"TQ scoped helper transport failed: {type(exc).__name__}",
        })
    if len(raw) > _MAX_RESPONSE_BYTES:
        return json.dumps({"ok": False, "error": "TQ scoped helper response was too large"})
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return json.dumps({"ok": False, "error": "TQ scoped helper returned invalid JSON"})
    return json.dumps(document, ensure_ascii=False)


def fleet_status(detail: str = "routing") -> str:
    """List helper routes and budget compactly, or request compact/full detail.

    ``routing`` is the normal conductor view: it contains the eligible route
    manifest and dispatch budget without repeating every assignment receipt.
    Use ``compact`` or ``full`` only when diagnosing active helper state.
    """
    return _call("status", detail=detail)


def system_resource_snapshot(include_gpu: bool = True) -> str:
    """Read one bounded CPU, memory, app-disk, and optional GPU snapshot."""
    return _call("system_resource_snapshot", include_gpu=include_gpu)


def system_health_snapshot(include_routes: bool = True) -> str:
    """Read one combined TQ resource, service, bridge, and route snapshot."""
    return _call("system_health_snapshot", include_routes=include_routes)


def system_process_snapshot(query: str = "", limit: int = 50) -> str:
    """Read a bounded process list, optionally filtered by text."""
    return _call("system_process_snapshot", query=query, limit=limit)


def system_port_snapshot(ports: str = "8080,8081,9090", timeout_ms: int = 250) -> str:
    """Check a bounded list of loopback TCP ports without changing services."""
    return _call("system_port_snapshot", ports=ports, timeout_ms=timeout_ms)


def describe_image(path: str, prompt: str = "Describe this image in detail.",
                   viewport_width: int = 0, viewport_height: int = 0) -> str:
    """Inspect one image inside the scoped workspace through TQ's vision router.

    For a viewport-qualified screenshot, pass both viewport dimensions. TQ
    verifies that they match the image pixels before recording the artifact.
    """
    return _call(
        "describe_image", path=path, prompt=prompt,
        viewport_width=viewport_width, viewport_height=viewport_height,
    )


def _connector_tool(tool_name: str, **arguments: Any) -> str:
    return _call("connector_tool", tool_name=tool_name, arguments=arguments)


def connector_list_accounts(provider: str = "") -> str:
    """List safe connector account state; never returns credentials."""
    return _connector_tool("connector_list_accounts", provider=provider)


def connector_account_health(connection_id: str) -> str:
    """Validate one connected account and return safe health metadata."""
    return _connector_tool("connector_account_health", connection_id=connection_id)


def gmail_search_messages(query: str = "", connection_id: str = "", limit: int = 20, page_token: str = "") -> str:
    return _connector_tool("gmail_search_messages", query=query, connection_id=connection_id, limit=limit, page_token=page_token)


def gmail_get_message(message_id: str, connection_id: str = "") -> str:
    return _connector_tool("gmail_get_message", message_id=message_id, connection_id=connection_id)


def gmail_create_draft(to: list[str], subject: str, body: str, cc: list[str] | None = None, bcc: list[str] | None = None, connection_id: str = "") -> str:
    return _connector_tool("gmail_create_draft", to=to, subject=subject, body=body, cc=cc, bcc=bcc, connection_id=connection_id)


def gmail_send_draft(draft_id: str, connection_id: str = "") -> str:
    return _connector_tool("gmail_send_draft", draft_id=draft_id, connection_id=connection_id)


def outlook_search_messages(query: str = "", connection_id: str = "", limit: int = 20, next_link: str = "") -> str:
    return _connector_tool("outlook_search_messages", query=query, connection_id=connection_id, limit=limit, next_link=next_link)


def outlook_get_message(message_id: str, connection_id: str = "") -> str:
    return _connector_tool("outlook_get_message", message_id=message_id, connection_id=connection_id)


def outlook_create_draft(to: list[str], subject: str, body: str, cc: list[str] | None = None, connection_id: str = "") -> str:
    return _connector_tool("outlook_create_draft", to=to, subject=subject, body=body, cc=cc, connection_id=connection_id)


def outlook_send_draft(draft_id: str, connection_id: str = "") -> str:
    return _connector_tool("outlook_send_draft", draft_id=draft_id, connection_id=connection_id)


def discord_get_channel(channel_id: str, connection_id: str = "") -> str:
    return _connector_tool("discord_get_channel", channel_id=channel_id, connection_id=connection_id)


def discord_list_channel_messages(channel_id: str, connection_id: str = "", limit: int = 20, before: str = "", after: str = "", around: str = "") -> str:
    return _connector_tool("discord_list_channel_messages", channel_id=channel_id, connection_id=connection_id, limit=limit, before=before, after=after, around=around)


def discord_send_channel_message(channel_id: str, content: str, reply_to_message_id: str = "", connection_id: str = "") -> str:
    return _connector_tool("discord_send_channel_message", channel_id=channel_id, content=content, reply_to_message_id=reply_to_message_id, connection_id=connection_id)


def telegram_get_chat(chat_id: str, connection_id: str = "") -> str:
    return _connector_tool("telegram_get_chat", chat_id=chat_id, connection_id=connection_id)


def telegram_peek_updates(connection_id: str = "", limit: int = 20) -> str:
    return _connector_tool("telegram_peek_updates", connection_id=connection_id, limit=limit)


def telegram_ack_updates_through(update_id: int, connection_id: str = "") -> str:
    return _connector_tool("telegram_ack_updates_through", update_id=update_id, connection_id=connection_id)


def telegram_send_message(chat_id: str, text: str, connection_id: str = "") -> str:
    return _connector_tool("telegram_send_message", chat_id=chat_id, text=text, connection_id=connection_id)


def x_get_post(post_id: str, connection_id: str = "") -> str:
    return _connector_tool("x_get_post", post_id=post_id, connection_id=connection_id)


def x_search_recent_posts(query: str, connection_id: str = "", limit: int = 10, next_token: str = "") -> str:
    return _connector_tool("x_search_recent_posts", query=query, connection_id=connection_id, limit=limit, next_token=next_token)


def x_create_post(text: str, reply_to_post_id: str = "", connection_id: str = "") -> str:
    return _connector_tool("x_create_post", text=text, reply_to_post_id=reply_to_post_id, connection_id=connection_id)


def github_list_repositories(connection_id: str = "", limit: int = 20, page: int = 1) -> str:
    return _connector_tool("github_list_repositories", connection_id=connection_id, limit=limit, page=page)


def github_get_repository(owner: str, repo: str, connection_id: str = "") -> str:
    return _connector_tool("github_get_repository", owner=owner, repo=repo, connection_id=connection_id)


def github_list_branches(owner: str, repo: str, connection_id: str = "", limit: int = 20, page: int = 1) -> str:
    return _connector_tool("github_list_branches", owner=owner, repo=repo, connection_id=connection_id, limit=limit, page=page)


def github_list_commits(owner: str, repo: str, ref: str = "", path: str = "", connection_id: str = "", limit: int = 20, page: int = 1) -> str:
    return _connector_tool("github_list_commits", owner=owner, repo=repo, ref=ref, path=path, connection_id=connection_id, limit=limit, page=page)


def github_list_releases(owner: str, repo: str, connection_id: str = "", limit: int = 20, page: int = 1) -> str:
    return _connector_tool("github_list_releases", owner=owner, repo=repo, connection_id=connection_id, limit=limit, page=page)


def github_search_code(query: str, owner: str = "", repo: str = "", connection_id: str = "", limit: int = 20, page: int = 1) -> str:
    return _connector_tool("github_search_code", query=query, owner=owner, repo=repo, connection_id=connection_id, limit=limit, page=page)


def github_get_content(owner: str, repo: str, path: str, ref: str = "", connection_id: str = "") -> str:
    return _connector_tool("github_get_content", owner=owner, repo=repo, path=path, ref=ref, connection_id=connection_id)


def github_list_issues(owner: str, repo: str, state: str = "open", connection_id: str = "", limit: int = 20, page: int = 1) -> str:
    return _connector_tool("github_list_issues", owner=owner, repo=repo, state=state, connection_id=connection_id, limit=limit, page=page)


def github_get_issue(owner: str, repo: str, issue_number: int, connection_id: str = "") -> str:
    return _connector_tool("github_get_issue", owner=owner, repo=repo, issue_number=issue_number, connection_id=connection_id)


def github_list_issue_comments(owner: str, repo: str, issue_number: int, connection_id: str = "", limit: int = 20, page: int = 1) -> str:
    return _connector_tool("github_list_issue_comments", owner=owner, repo=repo, issue_number=issue_number, connection_id=connection_id, limit=limit, page=page)


def github_list_pull_requests(owner: str, repo: str, state: str = "open", connection_id: str = "", limit: int = 20, page: int = 1) -> str:
    return _connector_tool("github_list_pull_requests", owner=owner, repo=repo, state=state, connection_id=connection_id, limit=limit, page=page)


def github_get_pull_request(owner: str, repo: str, pull_number: int, connection_id: str = "") -> str:
    return _connector_tool("github_get_pull_request", owner=owner, repo=repo, pull_number=pull_number, connection_id=connection_id)


def github_list_pull_request_files(owner: str, repo: str, pull_number: int, connection_id: str = "", limit: int = 20, page: int = 1) -> str:
    return _connector_tool("github_list_pull_request_files", owner=owner, repo=repo, pull_number=pull_number, connection_id=connection_id, limit=limit, page=page)


def github_get_pull_request_checks(owner: str, repo: str, pull_number: int, connection_id: str = "", limit: int = 100) -> str:
    return _connector_tool("github_get_pull_request_checks", owner=owner, repo=repo, pull_number=pull_number, connection_id=connection_id, limit=limit)


def github_list_pull_request_reviews(owner: str, repo: str, pull_number: int, connection_id: str = "", limit: int = 20, page: int = 1) -> str:
    return _connector_tool("github_list_pull_request_reviews", owner=owner, repo=repo, pull_number=pull_number, connection_id=connection_id, limit=limit, page=page)


def github_list_pull_request_requested_reviewers(owner: str, repo: str, pull_number: int, connection_id: str = "", limit: int = 20) -> str:
    return _connector_tool("github_list_pull_request_requested_reviewers", owner=owner, repo=repo, pull_number=pull_number, connection_id=connection_id, limit=limit)


def github_list_notifications(connection_id: str = "", owner: str = "", repo: str = "", all: bool = False, participating: bool = False, reason: str = "", subject_type: str = "", since: str = "", before: str = "", limit: int = 20, page: int = 1) -> str:
    return _connector_tool("github_list_notifications", connection_id=connection_id, owner=owner, repo=repo, all=all, participating=participating, reason=reason, subject_type=subject_type, since=since, before=before, limit=limit, page=page)


def github_get_notification_thread(thread_id: int, connection_id: str = "") -> str:
    return _connector_tool("github_get_notification_thread", thread_id=thread_id, connection_id=connection_id)


def github_list_discussion_categories(owner: str, repo: str, connection_id: str = "", limit: int = 20, after: str = "") -> str:
    return _connector_tool("github_list_discussion_categories", owner=owner, repo=repo, connection_id=connection_id, limit=limit, after=after)


def github_list_discussions(owner: str, repo: str, connection_id: str = "", limit: int = 20, after: str = "", category_id: str = "", answered: Optional[bool] = None) -> str:
    return _connector_tool("github_list_discussions", owner=owner, repo=repo, connection_id=connection_id, limit=limit, after=after, category_id=category_id, answered=answered)


def github_get_discussion(owner: str, repo: str, discussion_number: int, connection_id: str = "", limit: int = 20, after: str = "") -> str:
    return _connector_tool("github_get_discussion", owner=owner, repo=repo, discussion_number=discussion_number, connection_id=connection_id, limit=limit, after=after)


def github_list_workflows(owner: str, repo: str, connection_id: str = "", limit: int = 20, page: int = 1) -> str:
    return _connector_tool("github_list_workflows", owner=owner, repo=repo, connection_id=connection_id, limit=limit, page=page)


def github_list_workflow_runs(owner: str, repo: str, branch: str = "", event: str = "", status: str = "", connection_id: str = "", limit: int = 20, page: int = 1) -> str:
    return _connector_tool("github_list_workflow_runs", owner=owner, repo=repo, branch=branch, event=event, status=status, connection_id=connection_id, limit=limit, page=page)


def github_list_workflow_jobs(owner: str, repo: str, run_id: int, connection_id: str = "", limit: int = 20, page: int = 1) -> str:
    return _connector_tool("github_list_workflow_jobs", owner=owner, repo=repo, run_id=run_id, connection_id=connection_id, limit=limit, page=page)


def github_get_workflow_job_logs(owner: str, repo: str, job_id: int, connection_id: str = "", max_chars: int = 40000, tail: bool = True) -> str:
    return _connector_tool("github_get_workflow_job_logs", owner=owner, repo=repo, job_id=job_id, connection_id=connection_id, max_chars=max_chars, tail=tail)


def github_list_dependabot_alerts(owner: str, repo: str, state: str = "open", connection_id: str = "", limit: int = 20, before: str = "", after: str = "") -> str:
    return _connector_tool("github_list_dependabot_alerts", owner=owner, repo=repo, state=state, connection_id=connection_id, limit=limit, before=before, after=after)


def github_list_code_scanning_alerts(owner: str, repo: str, state: str = "open", connection_id: str = "", limit: int = 20, page: int = 1) -> str:
    return _connector_tool("github_list_code_scanning_alerts", owner=owner, repo=repo, state=state, connection_id=connection_id, limit=limit, page=page)


def github_list_secret_scanning_alerts(owner: str, repo: str, state: str = "open", connection_id: str = "", limit: int = 20, page: int = 1) -> str:
    return _connector_tool("github_list_secret_scanning_alerts", owner=owner, repo=repo, state=state, connection_id=connection_id, limit=limit, page=page)


def github_create_private_repository(owner: str, repo: str, description: str = "", gitignore_template: str = "", license_template: str = "mit", initialize: bool = True, has_wiki: bool = True, has_issues: bool = True, has_discussions: bool = False, connection_id: str = "") -> str:
    return _connector_tool("github_create_private_repository", owner=owner, repo=repo, description=description, gitignore_template=gitignore_template, license_template=license_template, initialize=initialize, has_wiki=has_wiki, has_issues=has_issues, has_discussions=has_discussions, connection_id=connection_id)


def github_create_issue(owner: str, repo: str, title: str, body: str = "", labels: Optional[list[str]] = None, connection_id: str = "") -> str:
    return _connector_tool("github_create_issue", owner=owner, repo=repo, title=title, body=body, labels=labels, connection_id=connection_id)


def github_update_issue(owner: str, repo: str, issue_number: int, title: Optional[str] = None, body: Optional[str] = None, state: Optional[str] = None, labels: Optional[list[str]] = None, connection_id: str = "") -> str:
    return _connector_tool("github_update_issue", owner=owner, repo=repo, issue_number=issue_number, title=title, body=body, state=state, labels=labels, connection_id=connection_id)


def github_comment_issue(owner: str, repo: str, issue_number: int, body: str, connection_id: str = "") -> str:
    return _connector_tool("github_comment_issue", owner=owner, repo=repo, issue_number=issue_number, body=body, connection_id=connection_id)


def github_open_pull_request(owner: str, repo: str, title: str, head: str, base: str, body: str = "", draft: bool = False, connection_id: str = "") -> str:
    return _connector_tool("github_open_pull_request", owner=owner, repo=repo, title=title, head=head, base=base, body=body, draft=draft, connection_id=connection_id)


def github_update_pull_request(owner: str, repo: str, pull_number: int, title: Optional[str] = None, body: Optional[str] = None, state: Optional[str] = None, base: str = "", connection_id: str = "") -> str:
    return _connector_tool("github_update_pull_request", owner=owner, repo=repo, pull_number=pull_number, title=title, body=body, state=state, base=base, connection_id=connection_id)


def github_mark_pull_request_ready(owner: str, repo: str, pull_number: int, expected_head_sha: str, connection_id: str = "") -> str:
    return _connector_tool("github_mark_pull_request_ready", owner=owner, repo=repo, pull_number=pull_number, expected_head_sha=expected_head_sha, connection_id=connection_id)


def github_update_pull_request_branch(owner: str, repo: str, pull_number: int, expected_head_sha: str, connection_id: str = "") -> str:
    return _connector_tool("github_update_pull_request_branch", owner=owner, repo=repo, pull_number=pull_number, expected_head_sha=expected_head_sha, connection_id=connection_id)


def github_request_pull_request_reviewers(owner: str, repo: str, pull_number: int, reviewers: Optional[list[str]] = None, team_reviewers: Optional[list[str]] = None, connection_id: str = "") -> str:
    return _connector_tool("github_request_pull_request_reviewers", owner=owner, repo=repo, pull_number=pull_number, reviewers=reviewers, team_reviewers=team_reviewers, connection_id=connection_id)


def github_create_pull_request_review(owner: str, repo: str, pull_number: int, event: str = "COMMENT", body: str = "", connection_id: str = "") -> str:
    return _connector_tool("github_create_pull_request_review", owner=owner, repo=repo, pull_number=pull_number, event=event, body=body, connection_id=connection_id)


def github_dispatch_workflow(owner: str, repo: str, workflow_id: str, ref: str, inputs: Optional[dict[str, str]] = None, connection_id: str = "") -> str:
    return _connector_tool("github_dispatch_workflow", owner=owner, repo=repo, workflow_id=workflow_id, ref=ref, inputs=inputs, connection_id=connection_id)


def github_rerun_workflow(owner: str, repo: str, run_id: int, connection_id: str = "") -> str:
    return _connector_tool("github_rerun_workflow", owner=owner, repo=repo, run_id=run_id, connection_id=connection_id)


def github_cancel_workflow(owner: str, repo: str, run_id: int, connection_id: str = "") -> str:
    return _connector_tool("github_cancel_workflow", owner=owner, repo=repo, run_id=run_id, connection_id=connection_id)


def github_create_release(owner: str, repo: str, tag_name: str, name: str = "", body: str = "", target_commitish: str = "", draft: bool = True, prerelease: bool = False, connection_id: str = "") -> str:
    return _connector_tool("github_create_release", owner=owner, repo=repo, tag_name=tag_name, name=name, body=body, target_commitish=target_commitish, draft=draft, prerelease=prerelease, connection_id=connection_id)


def github_mark_notifications_read(connection_id: str = "", owner: str = "", repo: str = "", last_read_at: str = "") -> str:
    return _connector_tool("github_mark_notifications_read", connection_id=connection_id, owner=owner, repo=repo, last_read_at=last_read_at)


def github_mark_notification_thread_read(thread_id: int, connection_id: str = "") -> str:
    return _connector_tool("github_mark_notification_thread_read", thread_id=thread_id, connection_id=connection_id)


def github_mark_notification_thread_done(thread_id: int, connection_id: str = "") -> str:
    return _connector_tool("github_mark_notification_thread_done", thread_id=thread_id, connection_id=connection_id)


def github_merge_pull_request(owner: str, repo: str, pull_number: int, expected_head_sha: str, merge_method: str = "squash", require_checks_passed: bool = True, commit_title: str = "", connection_id: str = "") -> str:
    return _connector_tool("github_merge_pull_request", owner=owner, repo=repo, pull_number=pull_number, expected_head_sha=expected_head_sha, merge_method=merge_method, require_checks_passed=require_checks_passed, commit_title=commit_title, connection_id=connection_id)


def github_merge_pull_requests(owner: str, repo: str, pull_requests: list[dict[str, Any]], merge_method: str = "squash", require_checks_passed: bool = True, stop_on_error: bool = True, connection_id: str = "") -> str:
    return _connector_tool("github_merge_pull_requests", owner=owner, repo=repo, pull_requests=pull_requests, merge_method=merge_method, require_checks_passed=require_checks_passed, stop_on_error=stop_on_error, connection_id=connection_id)


def github_publish_workspace_changes(owner: str, repo: str, pull_number: int, branch: str, expected_head_sha: str, files: list[dict[str, Any]], commit_subject: str, commit_body: str = "", connection_id: str = "") -> str:
    """Publish exact reviewed workspace files as one atomic GitHub commit."""
    return _connector_tool(
        "github_publish_workspace_changes",
        owner=owner,
        repo=repo,
        pull_number=pull_number,
        branch=branch,
        expected_head_sha=expected_head_sha,
        files=files,
        commit_subject=commit_subject,
        commit_body=commit_body,
        connection_id=connection_id,
    )


def github_revert_pull_request_head_commit(owner: str, repo: str, pull_number: int, expected_head_sha: str, commit_subject: str, commit_body: str = "", connection_id: str = "") -> str:
    """Revert the exact current head commit of one open pull request."""
    return _connector_tool(
        "github_revert_pull_request_head_commit",
        owner=owner,
        repo=repo,
        pull_number=pull_number,
        expected_head_sha=expected_head_sha,
        commit_subject=commit_subject,
        commit_body=commit_body,
        connection_id=connection_id,
    )


def github_open_file_patch_pull_request(owner: str, repo: str, base: str, expected_base_sha: str, branch: str, path: str, expected_blob_sha: str, replacements: list[dict[str, str]], commit_subject: str, pull_title: str, commit_body: str = "", pull_body: str = "", draft: bool = False, connection_id: str = "") -> str:
    """Open a remote-only one-file exact-replacement pull request."""
    return _connector_tool(
        "github_open_file_patch_pull_request",
        owner=owner,
        repo=repo,
        base=base,
        expected_base_sha=expected_base_sha,
        branch=branch,
        path=path,
        expected_blob_sha=expected_blob_sha,
        replacements=replacements,
        commit_subject=commit_subject,
        pull_title=pull_title,
        commit_body=commit_body,
        pull_body=pull_body,
        draft=draft,
        connection_id=connection_id,
    )


def fleet_team_plan(
    team_name: str,
    roles: list[dict[str, Any]],
    save_generated_presets: bool = True,
) -> str:
    """Preview exact team routes without changing the running fleet.

    Each role needs a unique name, kind, count, and either an existing preset
    or explicit provider/model. The result is authoritative for model,
    reasoning, speed tier, context, sandbox, tools, and concurrency.
    """
    return _call(
        "fleet_team_plan", team_name=team_name, roles=roles,
        save_generated_presets=save_generated_presets,
    )


def fleet_team_catalog() -> str:
    """List safe saved presets, active routes, and this session's teams."""
    return _call("fleet_team_catalog")


def fleet_team_apply(plan_id: str) -> str:
    """Apply one unchanged fleet-team preview and verify exact settings."""
    return _call("fleet_team_apply", plan_id=plan_id)


def fleet_team_status(team_id: str = "") -> str:
    """Inspect readiness and drift for this session's team or one team id."""
    return _call("fleet_team_status", team_id=team_id)


def fleet_team_release(
    team_id: str = "",
    delete_generated_presets: bool = False,
) -> str:
    """Release only unchanged routes owned by this team.

    Adopted, shared, or modified routes are preserved. Generated presets are
    retained unless deletion is explicitly requested.
    """
    return _call(
        "fleet_team_release", team_id=team_id,
        delete_generated_presets=delete_generated_presets,
    )


def delegate_task(
    task: str,
    role: str = "worker",
    profile: str = "",
    skills: Optional[list[str]] = None,
    assignment: Optional[dict[str, Any]] = None,
    checklist_ids: Optional[list[str]] = None,
    artifacts: Optional[list[str]] = None,
    required_capabilities: Optional[list[str]] = None,
    required_tools: Optional[list[str]] = None,
    route_class: str = "auto",
    preferred_port: int = 0,
    max_tokens: int = 4096,
    execution_mode: str = "advisory",
    verification_command: str = "",
    verification_network_access: bool = False,
    perspective: str = "",
    assignment_id: str = "",
) -> str:
    """Delegate one bounded supporting task while retaining final ownership.

    Put the complete supporting instruction in the required ``task`` argument.
    Roles are worker, researcher, reviewer, planner, or orchestrator. The
    reviewer role is reserved for managed review state and implies
    ``execution_mode=reviewer``; use researcher with a review profile for
    read-only advisory analysis outside that phase. Use a
    preferred port only after reading ``fleet_status``. ``route_class=auto``
    prefers Auxiliary capacity for advisory/small work and Qualified capacity
    for primary decisions, verification, and review. Set
    ``route_class=qualified`` when an otherwise-advisory assignment explicitly
    needs a Qualified route; it never names or guesses a model. An Auxiliary
    override cannot weaken a task whose durable shape requires Qualified work.
    Choose a prewritten ``profile`` and explicit installed ``skills`` when
    applicable. When no specialist is named, the canonical defaults are
    ``default`` for advisory research, ``coder-worker`` for owned-workspace
    changes, ``verification-runner`` for verification, and
    ``integration-reviewer`` for managed review. Never invent a profile name.
    Omit
    ``skills`` to use TQ's maintained automatic routing; pass an empty list only
    when the assignment deliberately requires no maintained skills. An owned
    workspace assignment must declare non-overlapping ``owned_paths`` and
    ``acceptance_criteria``. Read ``fleet_status`` assignment shape first:
    native-agent helpers can own one coherent bounded branch, while TQ-hosted
    helpers should receive one concrete independently verifiable deliverable.
    ``artifacts`` are existing validated workspace *input* files attached to
    the helper (for example images or sampled video frames for a vision
    reviewer). They are never output destinations, requested filenames,
    artifact-store IDs, or Canvas IDs. Omit ``artifacts`` when the helper is
    expected to create or capture the output itself; TQ records validated
    returned artifacts automatically.
    ``required_tools`` names exact tools that must be visible and actually
    called. A managed checklist may inject the same contract automatically;
    its receipt cannot pass when a required call is absent.
    ``advisory`` returns analysis, ``owned_workspace`` grants one bounded
    implementation branch only while a managed operation is running,
    ``verification`` runs bounded checks read-only and records a durable
    no-change receipt, and ``reviewer`` is read-only and must return the
    structured review contract.
    For ``verification`` bound to one managed checklist gate with one locked
    command, TQ fills an omitted ``verification_command``, ``read_only_paths``,
    and ``acceptance_criteria`` from that durable gate. Otherwise supply those
    fields explicitly. Do not encode or wrap executable commands in prose.
    Set ``verification_network_access=true`` only for a verification command
    that must bind or probe a local server; it is rejected unless the parent
    runtime has explicit web/browser authorization.
    ``checklist_ids`` binds the result receipt to durable task ids for scoped
    review. ``assignment_id`` is optional; when supplied it makes retries idempotent.
    Reusing it for different work is rejected.
    """
    delegated_task = {
        "task": task,
        "role": role,
        "profile": profile,
        "assignment": assignment or {},
        "checklist_ids": checklist_ids or [],
        "artifacts": artifacts or [],
        "required_capabilities": required_capabilities or [],
        "required_tools": required_tools or [],
        "route_class": route_class,
        "preferred_port": preferred_port,
        "max_tokens": max_tokens,
        "execution_mode": execution_mode,
        "verification_command": verification_command,
        "verification_network_access": verification_network_access,
        "perspective": perspective,
        "assignment_id": assignment_id,
    }
    if skills is not None:
        delegated_task["skills"] = skills
    return _call("delegate", task=delegated_task)


def delegate_tasks(tasks: list[dict[str, Any]], max_parallel: int = 0) -> str:
    """Run independent supporting tasks concurrently within the UI helper cap.

    Every list element is one complete ``delegate_task`` argument object and
    must contain its own non-empty ``task``. There is no batch-level task that
    supplies missing per-item instructions. Preserve the same per-item
    contracts as ``delegate_task``: owned work declares ``assignment``
    ``owned_paths`` plus ``acceptance_criteria``; verification declares
    ``read_only_paths`` (or ``owned_paths``), ``acceptance_criteria``,
    ``verification_command``, and ``checklist_ids``. Use a stable, distinct
    ``assignment_id`` for every item. Do not batch multiple verification
    commands bound to the same checklist id; dispatch and reconcile those
    sequentially with ``delegate_task``.
    """
    return _call("delegate_batch", tasks=tasks, max_parallel=max_parallel)


def helper_result(assignment_id: str, offset: int = 0,
                  max_chars: int = 12000) -> str:
    """Read one bounded slice of a helper's lossless stored response.

    Delegation returns a compact preview by default. Use this only when exact
    omitted evidence is needed; prefer the preview and durable checklist data.
    Pass the exact ``full_content_ref`` returned by delegation. A returned
    execution ID is also accepted, but checklist, peer, and artifact IDs are
    not. Do not repeatedly guess after an unavailable-result response.
    """
    return _call(
        "helper_result", assignment_id=assignment_id,
        offset=offset, max_chars=max_chars,
    )


def workspace_preview_start(
    script: str = "dev",
    port: int = 3000,
    timeout_ms: int = 75000,
) -> str:
    """Launch one tracked package script for this operation's browser check.

    The process runs from a disposable project-root mirror, inherits no bridge
    credential, and is stopped automatically when the native turn ends. The
    returned loopback URL is the only non-TQ private URL this turn's browser
    may open.
    """
    return _call(
        "workspace_preview_start", script=script, port=port,
        timeout_ms=timeout_ms,
    )


def workspace_preview_status(preview_id: str) -> str:
    """Read readiness and bounded startup output for an owned preview."""
    return _call("workspace_preview_status", preview_id=preview_id)


def workspace_preview_stop(preview_id: str) -> str:
    """Stop and clean up one workspace preview owned by this turn."""
    return _call("workspace_preview_stop", preview_id=preview_id)


def browser_health() -> str:
    """Check whether TQ's isolated Camoufox/Playwright browser can launch."""
    return _call("browser_health")


def browser_snapshot(
    url: str = "",
    session_id: str = "",
    share_with_canvas: bool = False,
    include_text: bool = False,
    include_iframes: bool = False,
    max_nodes: int = 500,
    max_out_bytes: int = 32768,
    timeout_ms: int = 15000,
    settle_ms: int = 0,
    viewport_width: int = 0,
    viewport_height: int = 0,
) -> str:
    """Open a public page, authenticated TQ UI, or an owned preview URL.

    Returns a bounded accessibility snapshot and a scoped ``session_id``.
    Public HTTP(S) pages are SSRF-checked. Loopback is restricted to this TQ
    bridge or the exact ready URL returned by ``workspace_preview_start``.
    The bridge master credential is applied internally and never returned.
    Pass that id back to refresh the snapshot without opening another browser,
    or reuse it with browser_observe/browser_act/browser_screenshot, then close
    it. Set ``share_with_canvas=true`` only when the user asked to leave this
    exact session interactive in TQ Canvas after the native turn completes.
    That explicit session remains subject to the normal browser TTL and Canvas
    End/session teardown; all other sessions are closed with this turn.
    For responsive qualification, provide viewport_width and viewport_height
    together when opening the session; TQ verifies and returns the actual
    viewport.
    """
    return _call(
        "browser_snapshot", url=url, session_id=session_id,
        share_with_canvas=share_with_canvas,
        include_text=include_text,
        include_iframes=include_iframes, max_nodes=max_nodes,
        max_out_bytes=max_out_bytes, timeout_ms=timeout_ms,
        settle_ms=settle_ms,
        viewport_width=viewport_width,
        viewport_height=viewport_height,
    )


def browser_observe(
    session_id: str,
    narrate: bool = False,
    max_candidates: int = 30,
    timeout_ms: int = 15000,
) -> str:
    """List actionable refs in one browser session without changing the page."""
    return _call(
        "browser_observe", session_id=session_id, narrate=narrate,
        max_candidates=max_candidates, timeout_ms=timeout_ms,
    )


def browser_act(
    session_id: str,
    ref: int = 0,
    action: str = "",
    text: str = "",
    option: str = "",
    key: str = "",
    instruction: str = "",
    timeout_ms: int = 30000,
    canvas_view: bool = True,
) -> str:
    """Act on a snapshot ref and return post-action state plus Canvas image.

    Prefer deterministic ``ref`` + ``action`` from browser_snapshot. Supported
    actions are click, fill, select_option, check, uncheck, hover, and press.
    Use instruction mode only when structural refs cannot express the action.
    When the returned failure budget is exhausted, stop browser work and
    synthesize the evidence already collected; continue in a fresh turn if
    more UI work is required. The owning runtime supplies the bounded limit.
    """
    return _call(
        "browser_act", session_id=session_id, ref=ref,
        browser_action=action, text=text, option=option, key=key,
        instruction=instruction, timeout_ms=timeout_ms,
        canvas_view=canvas_view,
    )


def browser_screenshot(
    session_id: str,
    full_page: bool = True,
    timeout_ms: int = 30000,
) -> str:
    """Capture the current browser page and return its Canvas-safe PNG path."""
    return _call(
        "browser_screenshot", session_id=session_id,
        full_page=full_page, timeout_ms=timeout_ms,
    )


def browser_close(session_id: str) -> str:
    """Close a browser session owned by this native turn."""
    return _call("browser_close", session_id=session_id)


def workspace_status() -> str:
    """Inspect coverage and freshness of this turn's scoped workspace catalog."""
    return _call("workspace_status")


def workspace_refresh(max_seconds: int = 8) -> str:
    """Refresh this turn's catalog once within TQ's hard resource bounds.

    Use only after ``workspace_status`` or a search result reports that the
    catalog needs refresh. The bridge permits at most one refresh per native
    turn and never includes generated, dependency, cache, or output trees.
    """
    return _call("workspace_refresh", max_seconds=max_seconds)


def workspace_git_snapshot(paths: Optional[list[str]] = None) -> str:
    """Read branch and tracked-change state without a slow recursive scan.

    TQ uses host Git for Windows-mounted workspaces when it is available. The
    optional paths are workspace-relative and limit status to exact files.
    """
    return _call("workspace_git_snapshot", paths=paths or [])


def workspace_publication_manifest(checklist_id: str) -> str:
    """Record one exact server-computed path/hash packet for publication.

    TQ derives the allowed paths from the named managed-operation checklist
    item. The model does not enumerate paths or write JSON itself.
    """
    return _call(
        "workspace_publication_manifest", checklist_id=checklist_id,
    )


def workspace_inventory(
    cursor: str = "",
    limit: int = 25,
    prefix: str = "",
    kind: str = "",
    language: str = "",
    role: str = "",
    git_state: str = "",
    include_excluded: bool = False,
) -> str:
    """Page scoped workspace metadata without recursively walking the tree."""
    return _call(
        "workspace_inventory", cursor=cursor, limit=limit, prefix=prefix,
        kind=kind, language=language, role=role, git_state=git_state,
        include_excluded=include_excluded,
    )


def workspace_search(
    query: str,
    mode: str = "all",
    cursor: str = "",
    limit: int = 20,
    prefix: str = "",
    extension: str = "",
    language: str = "",
    role: str = "",
    git_state: str = "",
) -> str:
    """Search paths, symbols, relations, and indexed text in the scoped workspace.

    Text-only searches that find no stored body match automatically check the
    structural symbol catalog used for large first-party source files.
    """
    return _call(
        "workspace_search", query=query, mode=mode, cursor=cursor,
        limit=limit, prefix=prefix, extension=extension, language=language,
        role=role, git_state=git_state,
    )


def workspace_describe(path: str, limit: int = 100) -> str:
    """Describe one file's purpose, symbols, connections, and related tests."""
    return _call("workspace_describe", path=path, limit=limit)


def workspace_read(
    path: str,
    cursor: str = "",
    start_line: int = 1,
    limit: int = 200,
) -> str:
    """Read one bounded, line-numbered page from a cataloged workspace file."""
    return _call(
        "workspace_read", path=path, cursor=cursor,
        start_line=start_line, limit=limit,
    )


def operation_status(detail: str = "compact",
                     item_ids: Optional[list[str]] = None) -> str:
    """Read managed state compactly, or request exact historical item cards.

    ``compact`` includes bounded execution essentials for dependency-ready
    tasks and identity/dependency edges for the remaining graph. The managed
    turn prompt already carries this view, so call this only for fresher state
    or omitted evidence. Pass specific ``item_ids`` to return only those
    complete task cards. ``full`` is for exceptional diagnostics; it returns a
    bounded summary and never exposes the raw durable record.
    """
    return _call(
        "operation_status", detail=detail, item_ids=item_ids or [],
    )


def operation_steering(mark_delivered: bool = True) -> str:
    """Read operator steering for the attached operation."""
    return _call("operation_steering", mark_delivered=mark_delivered)


def operation_update_checklist(item_id: str, status: str,
                               evidence: str = "",
                               receipt_execution_id: str = "") -> str:
    """Record evidence-backed status and acknowledge its exact helper receipt."""
    return _call(
        "operation_update_checklist", item_id=item_id,
        status=status, evidence=evidence,
        receipt_execution_id=receipt_execution_id,
    )


def operation_append_checklist(items: list[dict[str, Any]],
                               rationale: str = "",
                               enter_repair: bool = False) -> str:
    """Accept genuinely new in-scope tasks.

    During review, set ``enter_repair=True`` and pass the owner's scope
    adjudication in this tool's top-level ``rationale`` argument (not only in
    an item).  A finding bound to an existing checklist owner must reopen that
    owner with ``operation_update_checklist`` instead of appending a twin.
    """
    return _call(
        "operation_append_checklist", items=items, rationale=rationale,
        enter_repair=enter_repair,
    )


def operation_accept_review_tasks(
    task_ids: list[str], scope_adjudication_rationale: str,
) -> str:
    """Accept exact durable reviewer suggestions and enter repair atomically.

    Select ids from ``operation_status``'s current review suggestions. TQ
    copies the stored task contracts, so do not reconstruct their JSON.
    ``scope_adjudication_rationale`` must explain why the selected work is
    required by the active objective and remains inside its constraints.
    """
    return _call(
        "operation_accept_review_tasks",
        task_ids=task_ids,
        scope_adjudication_rationale=scope_adjudication_rationale,
    )


def operation_promote_advisory(advisory_ids: list[str],
                               rationale: str = "",
                               enter_repair: bool = False) -> str:
    """Promote selected non-blocking ideas within the configured budget."""
    return _call(
        "operation_promote_advisory", advisory_ids=advisory_ids,
        rationale=rationale, enter_repair=enter_repair,
    )


def operation_update_contract(contract: dict[str, Any]) -> str:
    """Refine planning task contracts, decisions, and open questions.

    Use the complete-contract form before the first Start. After Start, an
    orchestrator cannot rewrite existing item theory through this tool; use
    ``operation_refine_checklist_item`` for one bounded correction or split.
    This planning/ready/paused-only action is a hard turn boundary. Set
    require_task_contracts=true when concurrent implementation requires every
    pending item to carry acceptance_criteria and owned_paths. Submit the full
    durable task array under ``contract.checklist``. Never copy the compact
    status field ``active_checklist`` into this mutation call. Set
    ``workspace_change_policy`` to ``read_only`` for inspection/report-only
    requests and ``bounded_writes`` when the operator authorizes workspace
    changes. Verification-only checklists resolve to read_only automatically.
    The response includes ``contract_update.changed``. Treat false as a no-op;
    never claim a requested correction succeeded unless the returned canonical
    contract contains it.
    """
    return _call("operation_update_contract", contract=contract)


def operation_configure_review_policy(review_policy: dict[str, Any]) -> str:
    """Set the bounded formal-review policy during planning or ready state.

    Use this when the operator explicitly requires reviewer count, distinct
    model diversity, repair limits, or backlog/criterion gates. It changes no
    checklist item and grants no execution authority.
    """
    return _call(
        "operation_configure_review_policy", review_policy=review_policy,
    )


def operation_refine_checklist_item(
    item_id: str, updates: dict[str, Any],
) -> str:
    """Atomically refine one checklist item's contract fields.

    Use this for a post-Start pending scope/gate correction instead of
    resubmitting the complete contract. While paused it can also remove obsolete acceptance
    criteria from a passed item; implementation evidence is preserved and
    verification gates reopen for fresh proof. Identity, status, evidence, and
    stale state cannot be set directly by this tool. Exact verification
    commands are derived from ``text`` and ``acceptance_criteria``; refine
    those canonical fields rather than supplying a second command source.
    To replace one unwritten pending item with smaller focused work, pass only
    ``{"replacement_items": [item, item, ...]}``. TQ atomically preserves its
    upstream dependencies and rewires downstream items to the replacement
    leaves; do not append duplicates or pause merely to perform that split.
    """
    return _call(
        "operation_refine_checklist_item", item_id=item_id, updates=updates,
    )


def operation_transition(action: str, reason: str = "") -> str:
    """Begin review, continue a passed phase, repair, or block."""
    return _call("operation_transition", transition=action, reason=reason)


def operation_complete(summary: str = "") -> str:
    """Request completion through the durable checklist and reviewer gate."""
    return _call("operation_complete", summary=summary)


def operation_git_publish(action: str) -> str:
    """Commit, push, or verify an exact operator-approved publication plan."""
    return _call("operation_git_publish", publication_action=action)


def operation_git_checkpoint() -> str:
    """Create the exact contract-bound local-only initial checkpoint."""
    return _call("operation_git_checkpoint")


def build_server(name: str = "tq") -> Any:
    if FastMCP is None:
        raise ImportError(f"The MCP package is unavailable: {_IMPORT_ERROR}")
    server = FastMCP(name)
    selective = os.environ.get("TQ_NATIVE_SCOPED_TOOLS", "") == "1"
    enabled = lambda flag: (
        not selective or os.environ.get(flag, "") == "1"
    )
    if enabled("TQ_NATIVE_FLEET_TOOLS_ENABLED"):
        server.tool(name="fleet_status")(fleet_status)
        server.tool(name="delegate_task")(delegate_task)
        server.tool(name="delegate_tasks")(delegate_tasks)
        server.tool(name="helper_result")(helper_result)
    if enabled("TQ_NATIVE_TEAM_CONTROL_TOOLS_ENABLED"):
        server.tool(name="fleet_team_catalog")(fleet_team_catalog)
        server.tool(name="fleet_team_plan")(fleet_team_plan)
        server.tool(name="fleet_team_apply")(fleet_team_apply)
        server.tool(name="fleet_team_status")(fleet_team_status)
        server.tool(name="fleet_team_release")(fleet_team_release)
    if enabled("TQ_NATIVE_BROWSER_TOOLS_ENABLED"):
        server.tool(name="workspace_preview_start")(workspace_preview_start)
        server.tool(name="workspace_preview_status")(workspace_preview_status)
        server.tool(name="workspace_preview_stop")(workspace_preview_stop)
        server.tool(name="browser_health")(browser_health)
        server.tool(name="browser_snapshot")(browser_snapshot)
        server.tool(name="browser_observe")(browser_observe)
        server.tool(name="browser_act")(browser_act)
        server.tool(name="browser_screenshot")(browser_screenshot)
        server.tool(name="browser_close")(browser_close)
    if enabled("TQ_NATIVE_VISION_TOOLS_ENABLED"):
        server.tool(name="describe_image")(describe_image)
    if enabled("TQ_NATIVE_WORKSPACE_TOOLS_ENABLED"):
        server.tool(name="workspace_status")(workspace_status)
        server.tool(name="workspace_refresh")(workspace_refresh)
        server.tool(name="workspace_git_snapshot")(workspace_git_snapshot)
        server.tool(name="workspace_publication_manifest")(
            workspace_publication_manifest
        )
        server.tool(name="workspace_inventory")(workspace_inventory)
        server.tool(name="workspace_search")(workspace_search)
        server.tool(name="workspace_describe")(workspace_describe)
        server.tool(name="workspace_read")(workspace_read)
    if enabled("TQ_NATIVE_OPERATION_TOOLS_ENABLED"):
        server.tool(name="operation_status")(operation_status)
        server.tool(name="operation_steering")(operation_steering)
        server.tool(name="operation_update_checklist")(operation_update_checklist)
        server.tool(name="operation_append_checklist")(operation_append_checklist)
        server.tool(name="operation_accept_review_tasks")(
            operation_accept_review_tasks
        )
        server.tool(name="operation_promote_advisory")(operation_promote_advisory)
        server.tool(name="operation_update_contract")(operation_update_contract)
        server.tool(name="operation_configure_review_policy")(
            operation_configure_review_policy
        )
        server.tool(name="operation_refine_checklist_item")(
            operation_refine_checklist_item
        )
        server.tool(name="operation_transition")(operation_transition)
        server.tool(name="operation_complete")(operation_complete)
        server.tool(name="operation_git_publish")(operation_git_publish)
        server.tool(name="operation_git_checkpoint")(operation_git_checkpoint)
    if enabled("TQ_NATIVE_CONNECTOR_TOOLS_ENABLED"):
        allowed_connectors = {
            name.strip() for name in
            os.environ.get("TQ_NATIVE_CONNECTOR_TOOLS", "").split(",")
            if name.strip()
        }
        connector_functions = {
            "connector_list_accounts": connector_list_accounts,
            "connector_account_health": connector_account_health,
            "gmail_search_messages": gmail_search_messages,
            "gmail_get_message": gmail_get_message,
            "gmail_create_draft": gmail_create_draft,
            "gmail_send_draft": gmail_send_draft,
            "outlook_search_messages": outlook_search_messages,
            "outlook_get_message": outlook_get_message,
            "outlook_create_draft": outlook_create_draft,
            "outlook_send_draft": outlook_send_draft,
            "discord_get_channel": discord_get_channel,
            "discord_list_channel_messages": discord_list_channel_messages,
            "discord_send_channel_message": discord_send_channel_message,
            "telegram_get_chat": telegram_get_chat,
            "telegram_peek_updates": telegram_peek_updates,
            "telegram_ack_updates_through": telegram_ack_updates_through,
            "telegram_send_message": telegram_send_message,
            "x_get_post": x_get_post,
            "x_search_recent_posts": x_search_recent_posts,
            "x_create_post": x_create_post,
            "github_list_repositories": github_list_repositories,
            "github_get_repository": github_get_repository,
            "github_list_branches": github_list_branches,
            "github_list_commits": github_list_commits,
            "github_list_releases": github_list_releases,
            "github_search_code": github_search_code,
            "github_get_content": github_get_content,
            "github_list_issues": github_list_issues,
            "github_get_issue": github_get_issue,
            "github_list_issue_comments": github_list_issue_comments,
            "github_list_pull_requests": github_list_pull_requests,
            "github_get_pull_request": github_get_pull_request,
            "github_list_pull_request_files": github_list_pull_request_files,
            "github_get_pull_request_checks": github_get_pull_request_checks,
            "github_list_pull_request_reviews": github_list_pull_request_reviews,
            "github_list_pull_request_requested_reviewers": github_list_pull_request_requested_reviewers,
            "github_list_notifications": github_list_notifications,
            "github_get_notification_thread": github_get_notification_thread,
            "github_list_discussion_categories": github_list_discussion_categories,
            "github_list_discussions": github_list_discussions,
            "github_get_discussion": github_get_discussion,
            "github_list_workflows": github_list_workflows,
            "github_list_workflow_runs": github_list_workflow_runs,
            "github_list_workflow_jobs": github_list_workflow_jobs,
            "github_get_workflow_job_logs": github_get_workflow_job_logs,
            "github_list_dependabot_alerts": github_list_dependabot_alerts,
            "github_list_code_scanning_alerts": github_list_code_scanning_alerts,
            "github_list_secret_scanning_alerts": github_list_secret_scanning_alerts,
            "github_create_private_repository": github_create_private_repository,
            "github_create_issue": github_create_issue,
            "github_update_issue": github_update_issue,
            "github_comment_issue": github_comment_issue,
            "github_open_pull_request": github_open_pull_request,
            "github_update_pull_request": github_update_pull_request,
            "github_mark_pull_request_ready": github_mark_pull_request_ready,
            "github_update_pull_request_branch": github_update_pull_request_branch,
            "github_request_pull_request_reviewers": github_request_pull_request_reviewers,
            "github_create_pull_request_review": github_create_pull_request_review,
            "github_dispatch_workflow": github_dispatch_workflow,
            "github_rerun_workflow": github_rerun_workflow,
            "github_cancel_workflow": github_cancel_workflow,
            "github_create_release": github_create_release,
            "github_mark_notifications_read": github_mark_notifications_read,
            "github_mark_notification_thread_read": github_mark_notification_thread_read,
            "github_mark_notification_thread_done": github_mark_notification_thread_done,
            "github_publish_workspace_changes": github_publish_workspace_changes,
            "github_revert_pull_request_head_commit": github_revert_pull_request_head_commit,
            "github_open_file_patch_pull_request": github_open_file_patch_pull_request,
            "github_merge_pull_request": github_merge_pull_request,
            "github_merge_pull_requests": github_merge_pull_requests,
        }
        for tool_name, tool_function in connector_functions.items():
            if not selective or not allowed_connectors or tool_name in allowed_connectors:
                server.tool(name=tool_name)(tool_function)
    if enabled("TQ_NATIVE_SYSTEM_TOOLS_ENABLED"):
        allowed = {
            name.strip() for name in
            os.environ.get("TQ_NATIVE_SYSTEM_TOOLS", "").split(",")
            if name.strip()
        }
        system_functions = {
            "system_health_snapshot": system_health_snapshot,
            "system_resource_snapshot": system_resource_snapshot,
            "system_process_snapshot": system_process_snapshot,
            "system_port_snapshot": system_port_snapshot,
        }
        for tool_name, tool_function in system_functions.items():
            if not selective or not allowed or tool_name in allowed:
                server.tool(name=tool_name)(tool_function)
    return server


def main() -> int:
    if FastMCP is None:
        print(f"ERROR: MCP package unavailable: {_IMPORT_ERROR}", file=sys.stderr)
        return 2
    build_server().run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
