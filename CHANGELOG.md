# Changelog

All notable changes to Agent Rocko are documented in this file.
Versioning follows semantic versioning (`MAJOR.MINOR.PATCH`). Source updates track `__version__` and local git tags; `pyproject.toml` wheel metadata bumps on full portable/rootfs builds.

## [0.1.52] - 2026-12-26 (source update — Windows x64 binaries unchanged from v0.1.51)

### Added
- **Session-to-Skills Distiller & Shareable Role/Skill Packs v1:** Added `role_packs.py`, `role_packs_application.py`, and `ui/role-packs-panel.js` (`Work → Role Packs` plus the `Chat → Manage → Distill Skills & Role Pack` shortcut and mediated `history.read` / `orchestrators.manage` actions). Separates local identity (birth stories, private chats, local paths, emails, private repo slugs, personal model routes, and secrets) from portable craft (`SKILL.md` candidates staged inert through Value Check + sanitized `lessons.jsonl` + optional `knowledge.jsonl`). Supports both `skill_pack` (`topic:agent-rocko-skill`) and `role_pack` (`topic:agent-rocko-role`), milestone seasoning trackers, offline `.rocko-role.zip` export/import, exact GitHub commit-SHA pre-flight, and non-destructive `v1.0.0 → v1.1.0` merge upgrades.
- **8th Official MIT Rocko App — Rocko Code IDE (`v0.1.0`):** Published and interlinked **[Rocko Code IDE](https://github.com/aivrar/rocko-code-ide)** — a VS Code Dark+-inspired co-driven codebase workbench inside Canvas (`39/39` unit/UI checks, `14/14` live tools, green CI).

### Fixed & Improved
- **Non-Blocking Role Packs Previews:** Removed synchronous `execution_archive.ensure_fresh(max_passes=2)` calls from interactive Role Packs read/preview paths (`role_packs.py`), eliminating `12–30s` FTS/event-log scans on large `events.sqlite3` stores (`~46–213 ms` live response times on `955 MiB` stores).
- **Verified Green Across the Board:** **19/19 green Linux CI** ([run `51905608576`](https://github.com/aivrar/AgentRocko/actions/runs/51905608576)) across Python 3.11, 3.13, and 3.14 (`2,100/2,100` UI tests, `Ruff` clean), live Playwright UI verification (`0` console/page/HTTP errors), [Role & Skill Packs Wiki](https://github.com/aivrar/AgentRocko/wiki/Role-and-Skill-Packs), and Diary [Entry #74](https://github.com/aivrar/AgentRocko/discussions/8#discussioncomment-20754087) & [Entry #75](https://github.com/aivrar/AgentRocko/discussions/8#discussioncomment-20760591).

## [0.1.51] - 2026-12-25

### Fixed & Improved
- **Instant Cold-Boot Chat via Persistent Head-Validated Transcript Tail Cache:** Added an atomic (`0600`), cryptographically head-validated transcript tail disk cache under `<state_root>/harness/transcript-tail-cache/` keyed on `(capsule_id, stream_id, snapshot_sequence, snapshot_head_sha256, limit)` (`orchestrator_fabric.py`), cutting cold-disk Master Rocko chat opening on a dropped Linux page cache from `>100s` (timeout) to **`~5.4s` zero-click** while refreshing live `follow_up_suggestions` and failing closed on any head change or corruption. Also enabled completed/failed/cancelled notification turns to cache cleanly, pinned `_read_head_fast()` inside `read_snapshot()`, and added single-flight coalescing + 32-entry in-memory LRU cache + `first_chat_available()` short-circuit.
- **Cold-Boot Background Scanner Stagger & UI Auto-Recovery:** Staggered cold-boot `log_index` (`serve`-only `35s` hold), workflow history scans (`25s`), `self_index_monitor` (`45s`), CLI prewarm (`45s`), and resource retention (`90s`) past initial chat open (`cli.py`, `log_index.py`, `orchestration_workflow_runtime.py`, `native_cli_startup.py`). Removed the misleading infinite loading spinner on stopped `CONVERSATION UNAVAILABLE` cards (`ui/app.css`) and added automatic recovery retries on transient cold-boot timeouts without requiring a manual *Retry conversation* click (`ui/app.js`).
- **Interruptible Shutdown on Large Implementation Index:** Wired `stopping` progress-handler interruption through `ImplementationGraphIndex.ensure_open()` and `_initialize()` (`implementation_graph.py`, `self_index_monitor.py`) so `PRAGMA quick_check` on large index DBs aborts cleanly during `system.shutdown` instead of triggering `409 system.shutdown.incomplete` or latching false open errors.
- **Rocko Apps Disable/Enable Action Fix & Ecosystem Update:** Fixed clicking **Disable** on installed Rocko Apps (previously sent `action: "disable"` which returned HTTP 400) across both backend (`rocko_apps_application_services.py`) and UI (`ui/apps-panel.js`), and bumped **[Rocko Torrent](https://github.com/aivrar/rocko-torrent)** to **`v0.1.1`** with clean SQLite/lock handle closing.
- **Verified Green Across the Board:** **18/18 green Linux CI** across Python 3.11, 3.13, and 3.14 (`2,099/2,099` UI tests, `1,492/1,492` self-build tests), all `16/16` primary routes and `7/7` official Rocko Apps verified live with `0` console/page/HTTP errors, and Diary [Entry #73](https://github.com/aivrar/AgentRocko/discussions/8#discussioncomment-20750369) published.

## [0.1.50] - 2026-12-25

### Added
- **Rocko Apps Ecosystem Expansion (7 Official MIT Apps):** Published and cross-linked **[Rocko Torrent](https://github.com/aivrar/rocko-torrent)** (`v0.1.0` — BitTorrent & open-weight model downloader with multi-source search, magnet/`.torrent` support, optional seeding, and SHA-256 verification) and **[Rocko Train Studio](https://github.com/aivrar/rocko-train-studio)** (`v0.1.0` — full-spectrum local trainer for LLM QLoRA/DoRA/DPO/GRPO, VLM, ACE-Step 1.5 music LoRA, TTS, Whisper, diffusion, and embeddings with live VRAM budgets and GGUF LoRA export) alongside [App Manager](https://github.com/aivrar/rocko-app-manager) (`v1.2.0`), [Rocko DAW](https://github.com/aivrar/rocko-daw) (`v0.2.3`), [3D Studio](https://github.com/aivrar/rocko-3d-studio) (`v0.1.0`), [LoRA Studio](https://github.com/aivrar/rocko-lora-studio) (`v0.1.0`), and [Talking Studio](https://github.com/aivrar/rocko-talking-studio) (`v0.1.0`) — all with dedicated hero banners, GitHub Wikis, release zips, and `agentrocko.com` interlinking.
- **Antigravity CLI Worker & Reviewer Transport:** Enabled Antigravity CLI (`agy`) worker and independent reviewer transport in Linux bootstrap (`start.sh`) for Gemini Neon / Helium multi-agent lanes.

### Fixed & Improved
- **Automatic Crash & Power-Off Recovery + Clean Shutdown:** Added automatic startup release of orphaned `workflow-coordinator` leases via job-lock proof (`orchestration_workflow_runtime.py`), bounded newest-first startup scanning (`_NEWEST_SCAN_PAGES = 4`) honoring foreground chat yield and fresh-work priority, and a 10-second clean-join stop timeout in `SelfIndexMonitor.stop()` (`self_index_monitor.py`) so intentional and ungraceful restarts recover cleanly without manual lease cleanup.
- **Cold-Boot Startup Speed & Conversation Load Resilience:** Added a schema v2 per-branch `operation_directory` startup cache keyed on `operation_graph.created` (`product_operation_contracts.py` — cutting cold operation-directory restore from ~98s to ~40s), staggered cold-boot background scans (`ar-routing-rebind` 15s, `workflow_completion_delivery` 12s, `schedule_dispatch_service` 20s), and hardened UI cold-boot retries (`SESSION_TIMEOUT_MS = 15000`, 15s authorized-capsule reads, and `openConversationPatiently` retrying cold-boot `502`/`503`/`504`/transport/network errors in `ui/application-client.js` and `ui/app.js`).
- **Rocko Apps Canvas & Media Reliability:** Allowed opaque-origin sandboxed Canvas iframes to load app CSS and ES modules cleanly (`served_ui.py`), added an O(1) Apps list size cache (`rocko_apps_host.py`), and aligned ComfyUI preview fallbacks and Wan 2.2 `format.codec` outputs.

## [0.1.49] - 2026-12-23

### Added
- **Rocko Apps v1.5 Runner & App Builder v1.2:** Added durable background jobs (`app_jobs` SQLite table + `start_job`/`jobs`/`job`/`cancel_job`), H2 GPU lease hooks (`gpu.use`, `resources.gpu`, `resources.min_vram_mb`, `resources.max_timeout_seconds`), per-app Python runtimes under `<state_root>/apps/.runtimes/python`, `allow_source_builds`, lock-free subprocess execution (`rocko_apps_contracts.py`, `rocko_apps_venv.py`, `rocko_apps_host.py`, `rocko_apps_application_services.py`), and upgraded bundled `rocko-app-manager` to `v1.2.0` with visual App Builder + GPU/VRAM/timeout/Python controls.
- **Native Creative Engine Completeness (ACE-Step, Stable Audio Control, Chatterbox VC):**
  - Added path-free, artifact-backed ACE-Step LoRA training (`train_lora` → `/infer/ace_train_lora`), smart custom ACE-Step Base checkpoint resolution (`ace-base` / `ace-xl-base` full `extract`/`lego`/`complete` tasks), and strict `240s` audio-mode duration alignment (`omni_generic_generation.py`, `omni_private_worker.py`, `omni_engine_catalog.py`, `ace_step_loaders.py`, `omni_worker.py`).
  - Wired optional Stable Audio Lab Control inputs (`control_audio_artifact_id`, `control_sample_rate`, `control_type`, `control_strength`) for native Control-family models (`audio_lab_loaders.py`, `omni_generic_generation.py`, `omni_worker.py`).
  - Wired native Chatterbox Voice Conversion (`mode: "voice_conversion"` reusing Chatterbox's existing `s3gen.safetensors` + `conds.pt` weights via CAS artifacts, replacing archived `Seed-VC`) across `tts_engine_registry.py`, `tts_static_planning.py`, `tts_private_api.py`, `tts_application_services.py`, `tts_api_server.py`, and `tts_worker.py`.
- **On-Demand Shared ML Runtime Unblock (Designed by Core Engineering):** Added `Activation.available_groups()` (`python_environment_use.py`), `observe_system_media_core()` (`mixed_rootfs_runtime.py`), `SharedGroupActivationDriver` + `shared_group_activations()` (`component_packs.py`), and `activatable_group_ids` projection (`component_application_services.py`) so native Omni & TTS optional packs recognize on-demand `python-set-cp314.lock.json` groups and verified OS `system.media-core` tools without requiring a full rootfs rebuild.

## [0.1.48] - 2026-12-23

### Added
- **Rocko Apps v1 Plug-and-Play Ecosystem:** Added isolated workspace apps under `apps/<app-id>/` with closed `rocko-app.json` v1 contracts (`rocko_apps_contracts.py`), a 3-tier shared-base + isolated-`.venv` overlay runtime (`rocko_apps_venv.py` — Tier 0 no venv, Tier 1 read-only shared Rocko component `.pth` links, Tier 2 isolated `apps/<app-id>/.venv` reusing shared heavy libs unless `isolate_from_shared: true`), per-app isolated SQLite (`data/app.sqlite3`), atomic `.staging` installs, 1-click `.trash` uninstalls (`rocko_apps_host.py`), and `apps.read` / `apps.actions` mediated services (`rocko_apps_application_services.py`, discovery `142`, routing policy `2.167.0`).
- **Sandboxed Canvas Apps UI & Dual Human + Agent Co-Driving:** Added `ui/apps-panel.js` and `/apps/<app-id>/*` dynamic-origin app-scoped CSP routes (`served_ui.py`), running each app inside a strict opaque-origin iframe (`sandbox="allow-scripts allow-forms allow-downloads"`, no `allow-same-origin`) with a `postMessage` bridge so humans and agents co-drive the same app state safely with optimistic revision checks (`409 apps.revision_conflict`).
- **Connected GitHub App Search, Wrap & Clean Publishing:** Wired `build_connector_github_publisher` and `build_connector_github_searcher` into `RockoAppsHost` + `github_search_repositories` in `connectors/providers.py`, enabling live `topic:agent-rocko-app` search, `wrap_github` repo wrapping, secret-scanned `publish_preview`, and 1-click GitHub publishing with automatic AI `Co-Authored-By:` stripping.
- **Flagship Starter App (`Rocko App Manager`) & Live Wiki Guide:** Added bundled Tier 0 `rocko-app-manager` (`src/agent_rocko/bundled_apps/rocko-app-manager/`, published live to `https://github.com/aivrar/rocko-app-manager` with `MIT` license and `agent-rocko-app` topic) and proved the full live publish → delete → GitHub search → preflight → re-install → Canvas + SQLite loop, documented in `docs/wiki/Rocko-Apps.md` and the live GitHub Wiki.

## [0.1.47] - 2026-12-23

### Added
- **Hard Code-Level Git/GitHub AI Attribution Filter:** Added `git_attribution_filter.py` wired into both `GitHubAdapter.execute()` (covering all 17 GitHub write operations) and `ReviewedGitPublication` (`mediated_git_publication.py`). Automatically strips AI `Co-Authored-By:` / `Signed-off-by:` trailers (Claude, Anthropic, Codex, OpenAI, Gemini, Grok, Copilot, etc.) and standalone `Generated with Claude Code` footers from commit messages, PR titles/bodies, issues, discussions, and release notes while leaving file contents, normal prose, and human co-authors untouched.
- **Revision-Validated Operation-Graph Startup Cache:** Added `events.operation-graph-directory-cache.json` in `product_operation_contracts.py` validated against `context_history_revision()`, `harness_streams` count, `max(rowid)` of `harness_events`, and active branch DB `(size, mtime_ns)` + WAL signatures so `restore_durable_graph_projection_sources()` skips scanning hundreds of scattered B-tree pages across large `events.sqlite3` files and branch DBs on cold restarts (~57s → <0.2s on cache hit) while preserving exact page batching and instant invalidation on any write.

### Fixed & Improved
- **Plain-English Schedule & Retirement Approval Cards:** Updated `ui/app.js` so `update_schedule` clearly displays *"Update existing schedule `<id>`"* (*"Modifies an existing schedule — does not create a new one."* + plain-English cadence/status/instructions preview), `create_schedule` displays *"Create new schedule `<id>`"*, and `retire_capsules` surfaces the `Request tag` (`command_id`) beneath the listed agents.
- **Workspace Master-Kind Parity:** Included `master_orchestrator` alongside `master` and `sub_orchestrator` in unbound external folder/checkpoint checks in `workspace_experiment_application_services.py` while preserving strict peer snapshot isolation.

## [0.1.46] - 2026-12-22

### Added
- **Multi-Head Consensus (One Agent, One DB):** Added `multi_head_consensus.py`, 5 persisted `consensus.*` settings (`consensus.mode`, `consensus.width`, `consensus.pool_scope`, `consensus.tie_breaker`, `consensus.rejected_retention`) across `app`, `user`, and `capsule` scopes with 100% UI ↔ Master Rocko chat parity, and `ui/consensus-controls.js` + Chat Message Options per-message selector + turn receipt pill. Fans one agent's turn across 2–4 parallel thinking heads (Finder + Adversarial Skeptic or Parallel Best-of-N across cloud, multi-slot local, or single-slot local sequential fallback) strictly in memory, committing only the 1 accepted winner to the agent's isolated DB so rejected drafts never pollute chat history, memory, or archive.
- **Adaptive Dashboard Levels & Upgraded Canvas/Browser Splits:** Added `ui/dashboard-layout.js` and 6 persisted `appearance.*` settings (`appearance.dashboard_level`, `appearance.show_sidebar`, `appearance.show_workspace_header`, `appearance.show_secondary_tabs`, `appearance.compact_composer`, `appearance.canvas_layout`) with automatic window-width adaptation (`Focus` ≤ 1119px, `Standard` 1120–1439px, `Full` ≥ 1440px), a topbar `View` switcher pill/popover, a compact 1-click composer permissions pill in Focus mode, and 4 Canvas/Browser layouts (`Canvas Focus` 70/30, `Balanced` 50/50, `Stacked` top/bottom, and `Full Pane`).

### Fixed & Improved
- **Eliminated Full-Auto Stops Timeout Banner:** Added a zero-SQLite `stops_only=true` fast path on `orchestrators.read?action=execution_grants` (`task_execution_authorization.py`, `orchestrator_application_services.py`, `application_service_http.py`, `api_contracts.py`) so the Full-auto chat warning banner reads in-memory startup switches in <1 ms instead of scanning `events.sqlite3`, added a per-stream single-flight scan lock and batched `turn_effect_counts()` in `standing_autonomous_grants.py` plus batched `read_correlations()` in `TaskExecutionAuthorization.status()`, and added `fullAutoStopsStatus()` + automatic timeout retry in `ui/execution-grant-panel.js`.
- **Static UI Asset Allowlist:** Registered `/ui/dashboard-layout.js`, `/ui/consensus-controls.js`, `/ui/role-links-panel.js`, and `/ui/capsule-tree.js` in `served_ui.py`.

## [0.1.45] - 2026-12-22

### Added
- **Per-Capsule Memory DBs & FTS5 Shared Lessons Library (Step A):** Sharded `CapsuleMemoryStore` into per-capsule SQLite databases (`memory_capsules/<sha256>.sqlite3`) with lazy creation, legacy fallback/migration, whole-file retirement purge, and clone/transfer support. Added `shared_lessons.py` (FTS5 `porter unicode61` + BM25 Shared Lessons Library) with role/topic/category/tag/scope filters, multi-sort (`relevance`, `recent`, `usefulness`, `title`), facets, and user-configurable sharing/trigger policy.
- **Fast FTS5/BM25 Execution Archives, Skill Mining & Role Archive Access (Step B):** Added a derived sibling FTS5 sidecar (`*.fts.sqlite3`) with secret guarding, BM25 ranking + porter stemming, bounded non-blocking `ensure_fresh()`, pure `mine_skills` pattern mining (`execution_archive_mining.py`), default own-archive `history.read` for new roles, and cross-role `capsule_ids` reads under explicit `read_content` grants.
- **Formal Learned Skills & Mandatory Value Check Gate (Step C):** Added `skill_learning_policy.py` (`strict_ui` / `ask_card` / `free_reign`, atomic UTC-day auto-trigger cap), `skill_value_check.py` (non-bypassable novelty, redundancy, clarity, secret, and prompt-injection check emitting a mandatory user warning on every trigger including `free_reign`), `skill_auto_trigger.py`, and `skill_promotion.py` for chat-driven promotion of auto-lessons and mined archive patterns into inert skill candidates.
- **UI ↔ Master Rocko Parity & Chat-Driven Permissions (Step D):** Added `permission_blend_plan.py` (`strict`, `blended`, `full_auto_free_reign`), `settings_plan_hash` / `standing_grant_plan_hash`, approved-card paths in `endpoint_configuration_service.py` (`endpoints.harness_save`) and `standing_autonomous_grants.py` (`grant_from_card`), and matching card formatters in `ui/conversation-client.js`, while keeping raw secret/token/auth surfaces UI-only.
- **Role Isolation 10/10 & Atomic Two-Way Connect Roles (Step E):** Added `role_links.py`, atomic batch graph events (`agent_graph.visibility_granted_batch` / `visibility_revoked_batch`), `connect_roles` / `disconnect_roles` / `role_links` with least-privilege presets (`message`, `message_read`, `message_read_archive`), non-transitivity, preservation of parent/child & user grants, and `ui/role-links-panel.js`.
- **Sub-Sub-Orchestrators & Multi-Level Tree UI (Step F):** Full multi-level nesting (`Master → Sub-Orq → Sub-Sub-Orq → Workers`) with per-capsule isolated event + memory DBs at every depth, ancestor `model_route_ref` inheritance (`resolve_inherited_model_route_ref`), optional local-person `private_to_user` sub-orchestrators, and recursive cycle-guarded `ui/capsule-tree.js`.

## [Unreleased]

Changes on `main` since `v0.2.0` (`baca987`), up to `5d68ed4`.

### Added
- **Community GitHub reporting:** a sanitized `github.report_upstream_bug` tool with its own Approval Card, which records `local_ui_approved`, plus issue/PR templates and `CONTRIBUTING.md` on the upstream allowlist. Upstream fix PRs now support chunked GitHub reads and surgical patch PRs for large files.
- **Canvas and Live Browser:** an upgraded "display anything" Canvas and an interactive Windows Edge WebView2 Live Browser. Also a served `canvas-renderers.js`, a CSP-safe local media bridge, and Unsplash/Pexels/Pixabay (ImageBuddy) photo URLs in Canvas.
- **Inference engines:** the Project Maya engine (`inference.maya`), Magnitude `api_version` 2 support (including model-store flags), the Strata 0.1.75.1 `strata-q4-lite` shape engine with auto-selection, q4_lite-compiled GGUF binaries for Qwen4 GGUF models, and an SGLang `skip_server_warmup` option for cold Ampere JIT compilation.
- **Dynamic engine install tools** (discovery `140`), with resolver fixes for Strata v0.2.28 and tqLLM v2.0.0, and support for the Strata 0.1.73 `engine-component.json` layout.
- **Orchestrator governance:** master/sub-orchestrator parity is enforced, upward permission changes are blocked, and only the master orchestrator or the user may restart or update the application. New remote provider limits are hot-added live, and agents can be parented under owned sub-orchestrators.
- **ComfyUI:** qualified `omni_bridge` multi-GPU nodes are exposed to isolated ComfyUI runtimes, with bytecode writes disabled.

### Fixed & Improved
- **Startup and storage performance:** a covering index for `session_routing_fingerprint`, built off the startup critical path on large databases. Also no redundant SQLite `journal_mode` write locks on hot connect paths, and a higher default `busy_timeout`.
- **Runtime updates:** bounded worker stderr tails and failure notes when background runtime updates fail. The default timeout for large CUDA native assets is now 1200 s, progress fsyncs are throttled to 2 s, pinned cu13 math wheels are staged for lean-image CUDA source builds, and pack/runtime verification is faster and runs in parallel.
- **Strata/Qwen4:** the Strata native binary is probed with `--version` (avoiding an upstream `--help` crash). Also fixed: the IQ pack `--spec` requirement, the Shard 2 PLE lookup, mmap PLE IO, and the 40x256 expert profile.
- **Sub-orchestrators and CLI agents:** wide sub-orchestrator capabilities are honored in recursive tool registries. Trailing strict review JSON is extracted for multi-turn CLI reviewers, Grok's inner Landlock sandbox is disabled when the AR MCP bridge is attached, and `ExecutionSourceReader` is bounded per tool receipt.
- **Reliability hardening rounds:**
  - Comfy: wait/preview/startup cleanup, lock-busy mapped to HTTP 409.
  - Speech: thread admission and lease release on maintenance errors.
  - Memory: SQLite lock handling.
  - Proxy relay: shutdown guards.
  - Self-build: corrupt-journal handling.
  - Resource broker: dead-owner activity recovery at shutdown.
  - VME: API/UI parity, transition counting, and per-device GPU encoder probe handling.
  - Omni: `/proc/meminfo` fallback.
  - Finished media: cancel races.
  - Also: `model_bind` timeouts, and the guards for VME audio, TTS, Omni and Browser.
- **UI:** GPU-composited animations, Workflows label spacing, and the JSON report import banner.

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
