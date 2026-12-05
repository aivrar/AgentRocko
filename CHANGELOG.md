# Changelog

All notable changes to Agent Rocko are documented in this file.
Versioning follows semantic versioning (`MAJOR.MINOR.PATCH`). Source updates track `__version__` and local git tags; `pyproject.toml` wheel metadata bumps on full portable/rootfs builds.

## [0.2.0] - 2026-12-05

### Added
- **Linux Portable Support (Phase 1):** Single shared portable folder (`AgentRocko.exe` on Windows WSL2 + `agent-rocko.sh` on 64-bit Linux with rootless Podman sharing `linux/rootfs.tar.gz`).
- **Universal In-Chat Secure Token Vaulting:** Intercepts pasted provider/account tokens before model dispatch or history persistence, vaults them encrypted, and adds linear-time server-side secret guarding (`chat_secret_guard.py`) plus stale-UI revision detection (`X-Agent-Rocko-UI-Revision`).
- **Full GitHub Connector & In-Chat Approval Cards:** Added `github_create_repository`, `github_update_repository`, `github_delete_repository` (card-only + confirmation), `github_create_branch`, `github_delete_branch`, `github_create_or_update_file`, `github_delete_file`, `github_fork_repository`, `github_sync_fork`, rich `list_repositories` metadata, opt-in `allow_all_repositories`, card-only `account_access`, and human-readable Approval Cards (redacting raw file content in Request details).
- **Community Self-Healing Upstream Bugfix PRs:** Added `github_contribute_upstream_fix`, built-in skill `engineering.upstream-bugfix-pr` (routing policy `2.164.0`, discovery `139` with `138` backwards compatibility), strict file allowlist, secret/path scrubbing, paginated `[ar-fix]` duplicate-PR checks, `plan_hash`-bound Approval Cards, and configurable user/AR preferences (`off`, `ask`, `auto_draft`, `auto_ready`) in **Settings → Intelligence → Accounts → Upstream Bugfix PRs**.

### Fixed & Improved
- **Self-Probe Reliability & Speed Hardening:**
  - **Larger-window backup selection (`context_budget_exhausted`):** `chat_model_backup.py` and `model_route_selection.py` now prefer eligible backup routes with strictly larger context ceilings (evaluated in eligibility-filtered batches), falling back to equal-window routes only when none exist.
  - **Post-boot routing status stall & HTTP 429 elimination:** Optimized `read_stream_events_of_types` to an index-only sequence scan, added verified-tail `session_routing_fingerprint`, and added immutable-revision LRU caching, singleflight coalescing, and revision-bound blocker memos in `session_routing_policy_status`.
  - **Log index retention lock-stall fix:** Throttled routine `log_index.trimmed` sweeps to 15-minute cadence (or 50k-row / `cap_bytes` including WAL pressure), skipped no-op write locks, and switched post-trim checkpoints to non-blocking `PASSIVE` with partial-checkpoint retry.
  - **Mediated rollover & connector ergonomics:** Added oversized fresh recall-batch shortening, exact `request_reply_capacity` overshoot budget tightening, `32 KiB` connector effect payload cap (discovery `139`), `connectors.invoke` → `connectors.invoke.effects` cross-pointers, and self-correcting `arguments: {...}` error hints.
  - **Cold-boot USB HDD I/O speedups:** Switched startup preflight to `PRAGMA quick_check(1)`, evicted already-answered notifications from checkpoints, and gated background monitors during boot/foreground chat.
  - **Telemetry & diagnostics (`TST1`):** Added monotonic `duration_ms` on `orchestrator.chat.*` events (completed/paused/failed/cancelled), stopped misfiling HTTP 401 `ui.session_expired` as `"clock"` timeouts (now `"permission"`), closed missing `_CONTEXT_FAILURE_REASONS` (`history_window_capacity`, `saved_reply_allowance_capacity`), and added pre-schema `tool.schema` guidance on `argument_type` errors.

## [0.1.0] - 2026-11-25
- Initial lean portable foundation build (`AgentRocko-0.1.0`).
