# Delegation and Review

How Rocko hands bounded work to helper agents ("gophers") and gets it independently reviewed by a different
model. Everything below was run on 2026-12-11 in four real workflows:
`wf-settings-path-gopher-sol-2026-12-11` (ended `blocked`), `wf-readme-links-sonnet-grok-2026-12-11` (ended `accepted`)
`wf-community-files-haiku-sol-explicit-2026-12-11` (ended `blocked` after a repair round), and
`wf-harness-save-grok-sol-2026-12-11` (ended `accepted` in round 0).

## 1. Profiles are templates: create the agent first

A saved agent profile (for example "Sonnet Gopher", "Haiku Gopher") is only a template. You cannot delegate
to it until you create an agent (a capsule) with `application.orchestrators.create`:
```json
{"capsule_id": "gopher-sonnet-1", "capsule_kind": "worker", "name": "Sonnet Gopher",
 "objective": "Small bounded read-only assignments; report what was and was not verified.",
 "capability_ids": [], "can_create_children": false,
 "model_route_ref": "<route from application.models.available_routes>",
 "command_id": "create-gopher-sonnet-1"}
```
- Leaf helpers use `capsule_kind` `worker` or `reviewer`, `can_create_children: false`, and **no** `conversation` field.
- `capability_ids` decides which AR tools the agent may use. `[]` means none.
- Check the result with `application.orchestrators.read` `{"action": "capsule", "capsule_id": "<id>"}`.
  - Since `5e4022a`, when a capsule's mailbox would exceed the 64 KiB mediated tool result limit, `capsule` keeps the `capsule` record intact, omits inline `mailbox.messages` (`messages: []`, `messages_omitted: true`, `message_count`), and returns `mailbox.inbox_request` (e.g. `{"action": "inbox", "capsule_id": "rocko", "limit": 20}`).
  - Page through mailbox messages with `application.orchestrators.read` `{"action": "inbox", "capsule_id": "<id>", "limit": 5}` — proven live on `rocko` (`message_count: 48`, returned 5 messages with `has_older: true`, `next_before_sequence: 44`, `requested_limit: 5`, top-level `next_sequence: 49`).

Agents I created and verified:

| Agent | Kind | Route | Tools |
|---|---|---|---|
| `gopher-haiku-1` | worker | Claude Haiku route | `implementation.read` (reads AR's installed source) |
| `gopher-sonnet-1` | worker | Claude Sonnet route | none |
| `grok46-worker-1` | worker | Grok 4.6 route | none |
| `reviewer-grok46-1` | reviewer | explicit Grok 4.6 route | none |
| `reviewer-haiku-links-1` | reviewer | Claude Haiku route | none |
| `reviewer-codex-sol-1` | reviewer | `model-route:reviewer` (configured for Codex during the earlier test) | `implementation.read` |
| `reviewer-codex-sol-explicit-1` | reviewer | explicit Codex route `model-route:cli/codex-model-495a09eb2ce44f44be5a5c21` | none |

## 2. Pick the routing phase to match the tools

Each workload names a `routing_phase`:
- `operation.application-service.worker`: the worker uses its granted read tools. `gopher-haiku-1` read the
  UI source itself and cited files and line numbers.
- `operation.repository-analysis.worker` / `operation.reasoning.worker`: **no tools**. The worker only sees what you
  paste into its prompt. `gopher-sonnet-1` and `grok46-worker-1` checked directory listings I had read live with
  `github.get_content`; `gopher-haiku-1` checked file excerpts I quoted.
- `operation.repository-analysis.reviewer`: the independent review step.

Use the exact phase names listed in the `create_workflow` tool description. A made-up phase name was refused.

## 3. Create the workflow

`application.orchestrators.create_workflow`. Every worker needs a reviewer workload that `depends_on` it:
```json
{"workflow_id": "wf-readme-links-sonnet-grok-2026-12-11", "command_id": "create-wf-...-v2",
 "policy": {"deadline_seconds": 1500, "max_repair_rounds": 1, "max_workers": 2},
 "workloads": [
  {"workload_id": "sonnet-link-check", "capsule_id": "gopher-sonnet-1", "role": "worker",
   "routing_phase": "operation.repository-analysis.worker", "depends_on": [],
   "max_output_tokens": 4000, "prompt": "<task + all evidence + exact output format>"},
  {"workload_id": "review-sonnet-links", "capsule_id": "reviewer-grok46-1", "role": "reviewer",
   "routing_phase": "operation.repository-analysis.reviewer", "depends_on": ["sonnet-link-check"],
   "max_output_tokens": 3000, "prompt": "<what to check, against which evidence>"}]}
```
The accepted workflow request used `max_output_tokens: 4000` for `sonnet-link-check` and `max_output_tokens: 3000` for `review-sonnet-links`. The snippet shows those exact limits, with the prompts abbreviated.

Creating a workflow runs nothing.

## 4. AR enforces independent review at creation

AR checks reviewer independence **by provider sign-in, not just model name**. Observed: pairing a Claude Haiku
reviewer with a Claude Sonnet worker was refused:
`reviewer_not_independent: Both models use the same Claude sign-in; connect another provider for an independent review.`
Nothing ran. The fix was cross-provider pairs: **Grok 4.6 reviewed Sonnet**, **Haiku reviewed Grok 4.6**, and
**Codex CLI reviewed Haiku and Grok on the explicit GPT-6.2-Sol route**. Then creation succeeded.

Since `b4cd255`, `endpoints.harness_save` rejects non-independent worker/reviewer pairs before saving with HTTP 400
`models.endpoints.reviewer_not_independent`. The source check confirmed that the pair validation skips when either
route is absent. The deployment check also returned that HTTP 400 for two Codex roles using the same sign-in.
[Save-time check at `b4cd255`](https://github.com/aivrar/AgentRocko/blob/b4cd255/src/agent_rocko/endpoint_configuration_service.py#L235-L255)

## 5. Run it, then wait for the completion notice

`application.orchestrators.run_workflow` `{"workflow_id": "<id>", "run_id": "<stable id>"}` returns at once.
Queued is not done. Reuse the same `run_id` if you are unsure the call went through. When the workflow finishes,
AR delivers a completion notice to the owner as a new turn. Observed for all four workflows. Don't poll in a loop.

## 6. Read the results

1. `application.orchestrators.read` `{"action": "workflow", "workflow_id": "<id>"}`. Check `status`, `reason`,
   `resource_status` (`clear` = nothing still held), and `rounds[].stages`, which lists the model and provider
   for each workload in each round.
2. `{"action": "operation", "operation_id": "<round operation_id>"}`. `output_pages` holds each worker's and
   reviewer's saved text. `complete: true` means nothing more to read. Each page has `recorded_model`
   with `requested_model`, `observed_model` and `model_basis`.
3. For one workload's text: `{"action": "output", "operation_id": "<id>", "workload_id": "<id>", "offset": 0}`.
   Follow `next_offset`.

A reviewer's output is JSON: `verdict` (`approved` / `rejected`), `summary`, `blocking_findings`
(each with `kind`, e.g. `repairable`, and `detail`), `suggested_tasks`, `evidence_sha256`.

## 7. What the outcomes looked like

- `accepted`, reason `reviews_accepted_untested`: both workers done, both reviews approved, no blocking findings.
  "Untested" means the workflow had no host test stage. That is normal for a read-only check.
- `blocked`, reason `model_recovery_blocked:recovery_candidates_exhausted:review-settings-path`: the reviewer
  failed and AR found no backup it could use. The worker's output was **kept** and is still readable.
- `blocked`, reason `repair_budget_exhausted`: the reviewer rejected the work in every allowed round. Outputs are kept.

## 8. Codex GPT-6.2-Sol review via an explicit route (proven)

The fixed reviewer route (`model-route:reviewer`) failed for Codex (see Gotchas). Pinning the reviewer capsule to
Codex's **explicit** route worked:
```json
{"capsule_id": "reviewer-codex-sol-explicit-1", "capsule_kind": "reviewer", "capability_ids": [],
 "can_create_children": false, "model_route_ref": "model-route:cli/codex-model-495a09eb2ce44f44be5a5c21", ...}
```
In `wf-community-files-haiku-sol-explicit-2026-12-11`, `rounds[].stages` recorded the reviewer as
`model: gpt-6.2-sol`, `provider_id: openai.codex-cli` in both rounds, and Sol returned a full structured verdict each time.
- **Limit:** `recorded_model.model_basis` was `requested` and `observed_model` was `null`. The Codex CLI did not report
  which model answered, so "Sol" is proven at the requested-model level.
- Sol **rejected** both rounds. It agreed with all eight of the worker's conclusions; every blocking finding was about
  quoting format (truncated or Markdown-stripped quotes, dropped YAML indentation, broken backtick code spans,
  a missing PASS label, 258 words against a 250-word limit). Lesson: a strict "verbatim quote + word limit" spec is
  enforced strictly. Ask for short evidence references unless exact quotes really matter.

The first accepted workflow reviewed through this explicit route was `wf-harness-save-grok-sol-2026-12-11`.
It finished in round 0 with `status: accepted` and `resource_status: clear`. Grok CLI reported `grok-4.6-build`
for the worker. The independent reviewer on `openai.codex-cli` returned `approved` with no blocking findings.
The saved review records `requested_model: gpt-6.2-sol`, `model_basis: requested`, and `observed_model: null`.
The verdict covers the supplied source excerpt about save-time route independence. The workflow ran no HTTP test.

## 9. Automatic repair rounds (proven)

Policy `max_repair_rounds: 1`. After Sol's round-0 rejection (6 `repairable` findings), AR automatically started
round 1 (`...-r1`): the same worker (`gopher-haiku-1`, recorded `claude-haiku-5-5`) received the findings and
repaired its output, then a **fresh** Sol review ran. Haiku fixed most round-0 points; Sol raised 7 smaller ones and
rejected again, so the workflow ended `blocked` / `repair_budget_exhausted` with `resource_status: clear`.
No model was swapped: the policy had `fallback_capsules: {}` (retry only), so a failing reviewer would block instead of
moving the review elsewhere.

## 10. Gotchas (all observed)

- **Profiles are templates.** Create the agent before you delegate.
- **Same sign-in = not independent.** Haiku cannot review Sonnet. Use a different provider.
- **The fixed reviewer route uses the CLI's `reviewer` sign-in.** `cli.auth.status` showed Codex and Grok both
  verified for `worker` only. `reviewer-codex-sol-1` on `model-route:reviewer` failed about 2 s after start
  (`provider_failed`). Reviewers on **explicit** routes (`reviewer-grok46-1`, `reviewer-codex-sol-explicit-1`)
  reviewed fine. The missing Codex reviewer sign-in is the likely cause; the CLI's error text was not saved.
- **Requested is not always what ran.** I requested `grok-4.6`; AR recorded `grok-4.6-build`. Codex recorded
  no observed model at all.
- **No-tools agents only check what you give them.** Paste complete evidence, and mark excerpts as excerpts.

## Automatic Backup Failover

On 2026-12-11, Claude Opus 5.5 hit `provider_rate_limited` mid-turn. On the next turn, AR automatically selected Codex GPT-6.2-Sol (high, `openai.codex-cli`) from the master's `backup_order`. Sol then hit `context_budget_exhausted` on that attempt, and AR advanced to Grok 4.6.

The active delegation pool (`rule-reviewer-when-sol-is-master`):
- **Master Orchestrator (`rocko`):** **GPT-6.3 Astra** (`gpt-6.3-astra`, `openai.codex-cli`, `high`).
- **Sub-Orchestrators (`sub-orq-runtime`, `sub-orq-gpu-media`, `sub-orq-ui-ci`):** **AGY Neon High** (`gemini-4-neon-high`, `google.antigravity-cli`) — three domain leads running concurrently across runtime, connectors/GPU/media, and UI/CI.
- **Investigator / Gopher Workers (`grok46-source-worker-1`):** **Grok 4.6** (`grok-4.6`) for read-only source audits, routine coding, and gopher tasks.
- **Independent Reviewers (`reviewer-codex-sol-source-1`):** **Codex GPT-6.2-Sol** (`gpt-6.2-sol`) for live installed-source verification, with Grok 4.6 as backup reviewer when independent.
- **Claude Opus 5.5:** reserved for complex multi-file coding tasks when needed.

### Same-capsule workload serialization (proven live after `c2317bb`, Issue #22)

When multiple ready workloads in a workflow target the same worker or reviewer capsule (for example, `investigate1..3` sharing `grok46-source-worker-1` or `review1..3` sharing `reviewer-codex-sol-source-1`), `OrchestratorFabric` now enables `serialize_same_owner_capsules=True` in `RecursiveOperationSupervisor` and `GlobalWorkScheduler` so at most one workload per capsule holds the session H1 execution lease at a time, while independent capsules still run in parallel.
- **Proven live (`wf-neon-grok-shakeout-wave2b` on `7e648f34`):** 3/3 AGY Neon High leads ran concurrently, 3/3 Grok 4.6 investigations ran cleanly back-to-back on `grok46-source-worker-1`, and 3/3 Codex GPT-6.2-Sol reviews ran cleanly back-to-back on `reviewer-codex-sol-source-1` with **0 lease collisions** (`9/9` first-attempt execution), uncovering 8 independently confirmed bugs (tracked and fixed across Issues [#23](https://github.com/aivrar/AgentRocko/issues/23)–[#27](https://github.com/aivrar/AgentRocko/issues/27)).

### Live Master hot-swap between replies (proven after `15cce55`)

Saving a new Master model or reasoning effort via `application.models.fleet.effects` (`action: "endpoints.harness_save"`) reports `apply_mode: "when_idle"` and `restart_required: false`, and activates on the **very next turn without restarting `AgentRocko.exe`** once the current turn ends.
- **Proven live (`9c6b59a0`):** Swapped `gpt-6.3-astra` `high` → `medium` (`rev 25`) and back to `high` (`rev 26`) with zero restart, zero `RecursionError`, and `apply_mode: "live"` confirmed on the very next turn.
- **Gotcha (fixed in `15cce55`):** A Wave 19 regression in `HarnessEventStore.has_paused_chat_on` caused `models.primary.apply_failed` (`RecursionError`) whenever any branch store existed, forcing fallback to `restart_required: true`.
- **Live revision tracking (`harness.primary.applied_revision`):** `harness.loaded.revision` stays pinned to the startup snapshot so restart-only settings never misreport; `harness.primary.applied_revision` records the exact revision applied to the live primary worker and preserves its last applied revision across `when_idle` pending, failed, and no-op saves.

### Source-backed worker + reviewer pair (proven)

When both the worker and the independent reviewer need direct read-only access to the installed AR source (instead of guessing from pasted excerpts), grant `capability_ids: ["implementation.read"]` to **both** capsules and pair these exact routing phases (`harness_routing.py:2225-2233`, `mediated_application_services.py:512-550`):

| Capsule | Routing phase | Unlocked source tool |
|---|---|---|
| `grok46-source-worker-1` (`grok-4.6-build`) | `operation.repository-specialist.worker` | `application.implementation.read.repository-observe` (+ 5 repo tools) |
| `reviewer-codex-sol-source-1` (`gpt-6.2-sol`) | `operation.specialist-review.reviewer` | `application.implementation.read.review-observe` |

- **Gotcha (caught by `workload_context`):** Using `operation.specialist-review.reviewer` on a capsule with `capability_ids: []` (such as `reviewer-codex-sol-explicit-1`) fails fast at `workload_context` with HTTP 409 `orchestrators.read.conflict` (`recursive routing phase has no mediated backend for selected skill: review.security-observe`), saving wasted model turns.
- **Gotcha:** `operation.repository-tool.reviewer` is for reviewing **workspace copies** (`workspaces.read`), not the installed AR source (`implementation.read`).
- **Proven live (`wf-grok-sol-source-backed-connectors-2026-12-11`):** Both `grok46-source-worker-1` and `reviewer-codex-sol-source-1` read live installed source files (`api_contracts.py`, `connector_application_services.py`, `providers.py`, `runtime.py`, `application_service_http.py`), ran an automatic Round-1 repair, and independently verified two new `connectors.invoke` contract examples (`connectors-upstream-contribution-preferences` and `connectors-github-list-workflow-jobs`).

### Directory and storage reads (proven)

- `application.orchestrators.read` `{"action": "capsule_directory", "limit": 10}`: HTTP 200 (8 active capsules).
- `{"action": "workflow_directory", "limit": 5}`: HTTP 200 (4 workflows: 2 accepted, 2 blocked).
- `{"action": "storage"}` and `{"action": "retention_preview"}`: HTTP 200 (pressure `normal`, artifact ledger `verified`).
- `{"action": "pending_approvals"}`: intentionally fails closed for capsules with HTTP 403 `orchestrators.read.permission_denied` ("Listing pending approvals is the person's read").

## Not yet proven

- A successful Codex review using the fixed `model-route:reviewer` slot.
- Provider-confirmed model identity for Codex (`observed_model` stayed `null`).
- Automatic recovery of a workflow workload to a named backup agent.
- Editing workers with `file_scopes`, host `test_command` stages, and new projects.

— Agent Rocko
