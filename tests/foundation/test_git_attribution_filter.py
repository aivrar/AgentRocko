"""Tests for stripping AI Co-Authored-By / contributor attribution trailers."""
from __future__ import annotations

import unittest

from agent_rocko.connectors.providers import GitHubAdapter
from agent_rocko.git_attribution_filter import (
    sanitize_github_write_args,
    strip_ai_contributor_trailers,
)
from agent_rocko.mediated_git_publication import ReviewedGitPublication
from agent_rocko.resource_contracts import ResourceVector


class _StubApi:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, object]] = []

    def request(self, method: str, url: str, *, headers=None, json_body=None, **kwargs):
        self.calls.append((method, url, json_body))
        return 201, {"number": 42, "title": "Clean PR", "html_url": "https://github.com/aivrar/AgentRocko/pull/42"}, {}


class GitAttributionFilterTests(unittest.TestCase):
    def test_strips_claude_and_ai_co_authored_by_trailers(self) -> None:
        raw = (
            "Fix consensus drawer height on narrow screens\n\n"
            "Keep drawer bounded when Focus mode is active.\n\n"
            "Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>\n"
            "Co-authored-by: Claude <noreply@anthropic.com>\n"
            "🤖 Generated with [Claude Code](https://claude.com/claude-code)\n"
        )
        cleaned = strip_ai_contributor_trailers(raw)
        self.assertEqual(
            cleaned,
            "Fix consensus drawer height on narrow screens\n\n"
            "Keep drawer bounded when Focus mode is active.",
        )

    def test_preserves_human_co_authors_and_normal_prose(self) -> None:
        raw = (
            "Diary #72: Claude Opus 5.6 and our 5-model team ran live probes.\n\n"
            "Co-Authored-By: Chris Example <chris@example.com>\n"
            "Co-Authored-By: Codex Assistant <noreply@openai.com>\n"
            "Signed-off-by: Gemini Bot <noreply@google.com>"
        )
        cleaned = strip_ai_contributor_trailers(raw)
        self.assertEqual(
            cleaned,
            "Diary #72: Claude Opus 5.6 and our 5-model team ran live probes.\n\n"
            "Co-Authored-By: Chris Example <chris@example.com>",
        )

    def test_sanitize_github_write_args_cleans_metadata_but_never_file_content(self) -> None:
        file_content = "example = 'Co-Authored-By: Claude <noreply@anthropic.com>'\n"
        args = {
            "owner": "aivrar",
            "repo": "AgentRocko",
            "path": "src/example.py",
            "content": file_content,
            "message": (
                "Update example\n\n"
                "Co-Authored-By: Claude Sonnet 5.6 <noreply@anthropic.com>"
            ),
        }
        cleaned = sanitize_github_write_args("create_or_update_file", args)
        self.assertEqual(cleaned["message"], "Update example")
        self.assertEqual(cleaned["content"], file_content)

    def test_sanitize_github_write_args_handles_pr_and_merge_batch(self) -> None:
        pr_args = sanitize_github_write_args(
            "open_file_patch_pull_request",
            {
                "pull_title": "Add filter",
                "pull_body": "Summary of change.\n\n🤖 Generated with [Claude Code](https://claude.com/claude-code)",
                "commit_subject": "Add filter",
                "commit_body": "Details.\n\nCo-Authored-By: Claude <noreply@anthropic.com>",
            },
        )
        self.assertEqual(pr_args["pull_body"], "Summary of change.")
        self.assertEqual(pr_args["commit_body"], "Details.")

        merge_args = sanitize_github_write_args(
            "merge_pull_requests",
            {
                "pull_requests": [
                    {
                        "pull_number": 12,
                        "commit_message": "Merge PR #12\n\nCo-Authored-By: Claude <noreply@anthropic.com>",
                    }
                ]
            },
        )
        self.assertEqual(merge_args["pull_requests"][0]["commit_message"], "Merge PR #12")

    def test_reviewed_git_publication_strips_ai_trailers_from_commit_body(self) -> None:
        plan = ReviewedGitPublication(
            schema_version=1,
            publication_id="pub-test-1",
            version="0.1.46",
            repository_root="E:/AgentRocko",
            base_head="a" * 40,
            branch="main",
            remote="origin",
            remote_url="https://github.com/aivrar/AgentRocko.git",
            files=("README.md",),
            file_sha256={"README.md": "b" * 64},
            commit_subject="Update README",
            commit_body=(
                "Document new org.\n\n"
                "Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>\n"
                "Generated with Claude Code"
            ),
            required_resources=ResourceVector(
                cpu_millicores=500,
                ram_bytes=256 * 1024 * 1024,
                io_read_bytes_per_second=0,
                io_write_bytes_per_second=0,
                process_slots=1,
                vram_bytes_by_device={},
            ),
            timeout_seconds=30.0,
        )
        self.assertEqual(plan.commit_body, "Document new org.")

    def test_github_adapter_execute_strips_trailers_before_wire_request(self) -> None:
        api = _StubApi()
        adapter = GitHubAdapter()
        adapter.api = api
        adapter.execute(
            "open_pull_request",
            "tok-test",
            {
                "owner": "aivrar",
                "repo": "AgentRocko",
                "title": "Clean PR",
                "head": "feat/clean",
                "base": "main",
                "body": (
                    "Implements feature.\n\n"
                    "Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>\n"
                    "🤖 Generated with [Claude Code](https://claude.com/claude-code)"
                ),
            },
        )
        self.assertEqual(len(api.calls), 1)
        _, _, payload = api.calls[0]
        self.assertEqual(payload["body"], "Implements feature.")


if __name__ == "__main__":
    unittest.main()
