"""Strip AI co-author and contributor attribution trailers from Git/GitHub metadata.

Models such as Claude Code frequently append ``Co-Authored-By: Claude ...`` or
``Generated with Claude Code`` footers to commit messages and pull request bodies.
GitHub parses ``Co-Authored-By:`` trailers into repository contributors. This
module provides a narrow, deterministic filter applied to commit/PR/GitHub
metadata fields (never to file contents) so AI models are never added as git
contributors while preserving normal prose and real human co-authors.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

# Trailer prefixes that GitHub or Git parse as contributor/sign-off metadata.
_TRAILER_LINE_RE = re.compile(
    r"^\s*(?:[-*]\s+)?(?:co-authored-by|co-author|signed-off-by)\s*:\s*(?P<value>.+?)\s*$",
    re.IGNORECASE,
)

# Identifiers in a Co-Authored-By / Signed-off-by line that indicate an AI model,
# coding assistant, or provider bot rather than a human contributor.
_AI_IDENTITY_RE = re.compile(
    r"(?:"
    r"\bclaude\b"
    r"|\banthropic\b"
    r"|noreply@anthropic\.com"
    r"|\bopenai\b"
    r"|noreply@openai\.com"
    r"|\bchatgpt\b"
    r"|\bcodex\b"
    r"|\bgpt-[0-9a-z]"
    r"|\bgemini\b"
    r"|\bgoogle\s*(?:ai|gemini|antigravity)\b"
    r"|noreply@google\.com"
    r"|\bgrok\b"
    r"|\bxai\b"
    r"|@x\.ai\b"
    r"|\bdeepseek\b"
    r"|\bcopilot\b"
    r"|copilot@github\.com"
    r"|\bcursor\b"
    r"|\bantigravity\b"
    r"|\bagent[\s_-]*rocko\b"
    r"|\[bot\]"
    r"|\bai\s+assistant\b"
    r")",
    re.IGNORECASE,
)

# Standalone generator attribution footers commonly appended by Claude Code or
# similar assistants (e.g. "🤖 Generated with [Claude Code](https://claude.com/claude-code)").
_GENERATED_FOOTER_RE = re.compile(
    r"^\s*(?:[-*]\s+)?(?:[\U0001F300-\U0001FAFF\u2600-\u27BF]\s*)?"
    r"(?:generated|created|authored|written)\s+(?:with|by)\s+"
    r"(?:\[?\s*(?:claude(?:\s+code)?|anthropic|codex|chatgpt|openai|gemini|grok|copilot|cursor|antigravity|ai)\s*\]?"
    r"(?:\([^)]*\))?)\s*[.!]?\s*$",
    re.IGNORECASE,
)

# GitHub write operations whose metadata fields may carry commit messages,
# PR bodies, issue/discussion comments, or release notes.
GITHUB_ATTRIBUTION_FILTER_OPERATIONS: frozenset[str] = frozenset({
    "create_or_update_file",
    "delete_file",
    "open_pull_request",
    "update_pull_request",
    "open_file_patch_pull_request",
    "publish_workspace_changes",
    "contribute_upstream_fix",
    "report_upstream_bug",
    "merge_pull_request",
    "merge_pull_requests",
    "revert_pull_request_head_commit",
    "create_pull_request_review",
    "create_issue",
    "update_issue",
    "comment_issue",
    "comment_discussion",
    "create_release",
    "update_release",
})

# Metadata keys sanitized on GitHub write operations. Notice "content" (file
# payload) is intentionally excluded so source files and docs are never altered.
GITHUB_ATTRIBUTION_TEXT_KEYS: frozenset[str] = frozenset({
    "message",
    "commit_message",
    "commit_subject",
    "commit_body",
    "commit_title",
    "title",
    "body",
    "pull_title",
    "pull_body",
    "reason",
    "description",
    "summary",
    "release_notes",
    "notes",
})


def _is_ai_attribution_line(line: str) -> bool:
    trailer = _TRAILER_LINE_RE.match(line)
    if trailer is not None:
        return _AI_IDENTITY_RE.search(trailer.group("value")) is not None
    return _GENERATED_FOOTER_RE.match(line) is not None


def strip_ai_contributor_trailers(text: str) -> str:
    """Remove AI Co-Authored-By trailers and generator footers from text.

    Normal prose and human Co-Authored-By lines are preserved unchanged.
    """
    if not isinstance(text, str) or not text:
        return text
    lines = text.splitlines()
    kept: list[str] = []
    removed_any = False
    for line in lines:
        if _is_ai_attribution_line(line):
            removed_any = True
            continue
        kept.append(line)
    if not removed_any:
        return text
    # Trim trailing blank lines left behind when trailers were removed from the end.
    while kept and not kept[-1].strip():
        kept.pop()
    while kept and not kept[0].strip():
        kept.pop(0)
    return "\n".join(kept)


def sanitize_github_write_args(operation: str, args: Mapping[str, Any]) -> dict[str, Any]:
    """Return a shallow copy of GitHub connector args with AI attribution stripped."""
    if operation not in GITHUB_ATTRIBUTION_FILTER_OPERATIONS:
        return dict(args)
    sanitized: dict[str, Any] = dict(args)
    for key in GITHUB_ATTRIBUTION_TEXT_KEYS:
        val = sanitized.get(key)
        if isinstance(val, str) and val:
            cleaned = strip_ai_contributor_trailers(val)
            if cleaned != val:
                sanitized[key] = cleaned
    if operation == "merge_pull_requests" and isinstance(sanitized.get("pull_requests"), list):
        updated_items: list[Any] = []
        changed = False
        for item in sanitized["pull_requests"]:
            if isinstance(item, Mapping):
                copy_item = dict(item)
                for key in ("commit_title", "commit_message", "message"):
                    val = copy_item.get(key)
                    if isinstance(val, str) and val:
                        cleaned = strip_ai_contributor_trailers(val)
                        if cleaned != val:
                            copy_item[key] = cleaned
                            changed = True
                updated_items.append(copy_item)
            else:
                updated_items.append(item)
        if changed:
            sanitized["pull_requests"] = updated_items
    return sanitized
