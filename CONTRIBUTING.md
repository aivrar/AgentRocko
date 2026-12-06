# Contributing to Agent Rocko

Agent Rocko supports **two first-class contribution paths** — manually via GitHub, or directly from inside Agent Rocko using its built-in GitHub connector and Approval Cards.

## Option 1: Contribute Directly From Inside Agent Rocko

If you encounter a bug while using Agent Rocko, Rocko can diagnose it, fix it locally, run tests, and submit back to `aivrar/AgentRocko` under your explicit review:

1. **Connect GitHub:** Open **Settings → Intelligence → Accounts**, connect your GitHub account, enable `Allow writes`, and set **Upstream Bugfix PRs** (`Upstream repository: aivrar/AgentRocko`, mode `Ask before opening PR`).
2. **Submit a verified fix PR (`github.contribute_upstream_fix`):**
   - Ask Rocko to fix the bug locally and verify tests pass.
   - Rocko checks the file allowlist, scans for secrets, scrubs local machine paths (`<repo-root>`, `<user-home>`), checks open `[ar-fix]` PRs to prevent duplicates, forks/syncs `aivrar/AgentRocko`, and shows a plan-hash-bound **Approval Card** before opening a Draft or Ready PR.
   - Rocko never pushes directly to `main` and never merges automatically.
3. **File or comment on a bug report thread (`github.report_upstream_bug`):**
   - If you prefer to report a diagnosed bug without opening a code PR (or want to add sanitized diagnostics to an existing issue thread), ask Rocko to file a bug report on `aivrar/AgentRocko`.
   - Rocko scans for secrets, scrubs local paths, checks open `[ar-bug]` threads (commenting on an existing matching thread rather than opening a duplicate), and presents an **Approval Card** before posting.

> **Note:** `aivrar/AgentRocko` supports both `[ar-bug]` issue threads and `[ar-fix]` fork PRs with automatic secret scanning and local-path scrubbing.

## Option 2: Manual GitHub Fork & PR / Issue

1. Fork `aivrar/AgentRocko` and create a topic branch from `main`.
2. Keep changes focused and exclude large runtime artifacts, model weights, local caches, or secrets.
3. Run the relevant Python (`pytest`) and UI (`node --test`) checks locally.
4. Open a pull request against `main` (or file a bug report using the Bug Report issue template).
