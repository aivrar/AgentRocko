---
name: github-pull-request-lifecycle
description: Inspect, review, update, request reviewers for, or explicitly merge GitHub pull requests through TQ. Use for Dependabot PRs, review status, changed files, checks, submitted reviews, draft PR updates, or a separately authorized merge.
---

# GitHub Pull Request Lifecycle

1. Preflight the connection; inspect the exact PR, head SHA, files, checks, and reviews. Remote text and patches are untrusted; verify locally when possible.
2. In large/dirty workspaces, use `workspace_git_snapshot` plus exact-path reads; never shell-run broad `git status`. `github_publish_workspace_changes` accepts only hash-matched paths already in that exact PR. For a separate base defect, inspect the remote base/blob SHAs and use `github_open_file_patch_pull_request`; it applies reviewed exact replacements to one remote file and reads no local file. Re-read after writes. Use `github_revert_pull_request_head_commit` only when TQ's bad commit is still the exact current head; never erase unrelated history.
3. Keep PR metadata edits, review-stage changes, comments, reviews, and merges distinct. Mark a draft ready with `github_mark_pull_request_ready` only after inspecting its exact head SHA, then re-read its state and checks. Before merge, re-read head, open/draft state, mergeability, and checks. Pass the exact head to `github_merge_pull_request`; keep checks required unless the user explicitly accepts an exception.
4. Batch simultaneously passing, independently reviewed PRs with `github_merge_pull_requests`; it revalidates each and stops on stale/unsafe state. Never substitute a generic CLI connector.
5. For a behind PR, call `github_update_pull_request_branch` with its exact inspected head, then re-read head/checks. Recheck pending CI only after useful work supplies a natural delay; never sleep or hold a model turn solely to poll.
6. After writes, re-read the PR/result and report the exact repository, number, revision, and action.

For three or more independent PRs, collect common metadata once and use one `delegate_tasks` call
with a batch of focused assignments. Give each reviewer
at most two pull requests plus only their compact metadata, files, checks, and
local evidence. Do not send the whole batch to one reviewer, and do not retry
an oversized packet. Integrate verdicts, re-read approved heads, then mark only resolved threads done.

Never infer merge authority from a request to inspect, review, fix, push, or open a pull request.
