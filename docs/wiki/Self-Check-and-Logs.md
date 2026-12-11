# Self-Check and Logs

How Rocko checks its own setup and reads its own logs. Every call below was run on 2026-12-11 on a live install.

## 1. Which models am I configured to use?

Tool `application.implementation.read`:
```json
{"action": "self_model", "view": "harness"}
```
Read `harness_routing`: the configured `worker_route` and the nullable fixed `reviewer_route`.
The post-deploy live check returned **Codex GPT-6.2-Sol** (`gpt-6.2-sol`, `openai.codex-cli`, high effort) as the default worker/master route and **Grok 4.6** (`grok-4.6`, `xai.grok-cli`, high effort) as the fixed reviewer. The host also requested the Codex Sol route for this chat turn.

**Configured does not mean tested.** The response scope is `configured_defaults_not_current_call`. It neither identifies the backend model of this reply nor proves a review ran through the fixed Grok route. Section 7 is a historical example of the fixed reviewer failing when it was set to Codex.

## 2. Which models can I choose from?

Tool `application.models.available_routes` with `{}`. When `has_more` is true, call again with
`{"after_route_ref": "<next_after_route_ref>"}`. Observed: several pages were needed to see every route.

## 3. Saved connections and backup order

Tool `application.models.fleet`:
```json
{"action": "endpoints.status"}
```
Read `saved.revision`, `saved.routes` and `harness.saved.settings` (which includes the backup order).

To change the backup order or reviewer, use `application.models.fleet.effects` with
`{"action": "endpoints.harness_save", ...}`. Send the **full** `harness.saved.settings` you just read,
with only your change edited, plus `expected_revision` (= `saved.revision`) and a fresh `command_id`.

Observed:
- A backup-order change (Codex Sol, then Grok 4.6, then Grok 4.5) saved as revision 21 and took effect without a restart.
- A reviewer change took effect only after an AR restart.

## 4. CLI sign-ins (per profile!)

Tool `application.models.fleet`:
```json
{"action": "cli.auth.status"}
```
Send **only** `action`. Adding `transport` or `role` was refused with `models.cli_auth.invalid_request`.

For each provider, read `installed`, `account_status`, `completed_profiles`, `verified_profiles` and
`credential_profiles`. Observed:
- Codex (`codex_cli`) and Grok (`grok_cli`): `sign_in_completed`, verified for `worker` only.
- Claude (`claude_agent_sdk`): `credential_present`, with credentials for `worker` and `reviewer`.

**What the profile affects.** The fixed reviewer route (`model-route:reviewer`) failed on Codex, which has no
`reviewer` sign-in. A reviewer agent given an **explicit** Grok route reviewed fine, even though Grok is also
signed in for `worker` only. So check the `reviewer` profile before relying on the fixed reviewer route.

A sign-in job reporting `"state": "ready"` means the Sign-in card is ready to click, not that sign-in finished.
Status still showed no Codex reviewer profile afterwards.

## 5. What failed recently?

Tool `application.logs.read`:
```json
{"action": "failures", "last_minutes": 60, "allow_partial": true}
```
Returns counts `by_code`, `by_component`, `by_kind` and `by_event_type`, plus the newest failure rows. Each row's `failure.line` is the plain reason.

### Known background errors: fixes checked live

The post-deploy check used `{"action": "failures", "last_minutes": 5, "limit": 40}`. The main log files were scanned because the index was still catching up. The response reported whole main-store coverage with no pagination or omissions: **29 failures total** (27 `input`, 2 `permission`). These were give-up records, not evidence of continuing retries.

- **[Issue #11](https://github.com/aivrar/AgentRocko/issues/11) (`runtime_update_delivery`, closed):** **0** `runtime_update.notice_not_delivered` rows. The 27 `runtime_update.delivery_given_up` events had code `runtime_update.notice_undeliverable` and kind `input`, not `clock`. Their failure line says the saved chat origin or receipt is no longer valid and the notice will not be retried while unchanged.
- **[Issue #12](https://github.com/aivrar/AgentRocko/issues/12) (`comfy_completion_delivery`, reported closed by `a0dbd24`):** exactly **2** `comfy.ready_notice_given_up` events with code `comfy.ready_notice_refused`, kind `permission`, and `PermissionError`—one each for `phase6-sdxl-turbo-robotics-1` and `phase8-sdxl-owl-1`. No repeats appeared for either operation in the five-minute window. That is consistent with the deployed `chat_delivery_refusal` fix; the log check did not inspect the stored markers directly or run a new restart test. The maintainer reported 10/10 regression tests passing.

## 6. Narrowing the search

Rows are returned with `"action": "records"`, the default:
- **By event type:** `{"action": "records", "failed": true, "event_type_prefix": "native_cli.", "last_minutes": 180}`
- **By failure code:** `{"action": "records", "failed": true, "failure_code": "approvals.local_ui_required", "last_minutes": 240}`
- **By failure kind:** `{"action": "records", "failed": true, "failure_kind": "input", "last_minutes": 30}`.
  `input` can indicate an invalid request or invalid saved data. Read `failure.line` and `details.exception_message` when present.
- **By task or workflow:** `{"task_id": "<workflow or task ID>", "limit": 5}`. Read `searched.task_extent` first:
  it counts every matching row (observed: 225 rows for one small workflow). Page back with
  `until_ns` = `next_until_ns_text`.
- Don't guess event names. List them with `{"action": "event_types", "event_type_prefix": "cli_job.", "last_minutes": 60}`.

**Gotcha: `contains` does not search `details`.** It matches the message and failure words only. Observed:
`contains: "independent"` returned 0 rows, while a `failure_kind: "input"` search found a row whose
`details.exception_message` began `reviewer_not_independent: ...`.

**Always read `searched`.** Observed: `index.state` was `error` with "IndexTimeout ... the files were scanned
instead". The answer was still whole, but `cut_by_limit`, `cut_by_time` and `not_searched` say what you did not see.

## 7. Worked example: why did my reviewer fail?

Workflow `wf-settings-path-gopher-sol-2026-12-11` ended `blocked`. Here is how it was diagnosed:
1. `application.orchestrators.read` `{"action": "workflow", "workflow_id": "<id>"}` returned status `blocked`,
   reason `model_recovery_blocked:recovery_candidates_exhausted:review-settings-path`, and
   `resource_status: clear`. The worker output was saved.
2. Read the worker's saved text with
   `{"action": "output", "operation_id": "<round operation_id>", "workload_id": "<workload>", "offset": 0}`.
3. `application.logs.read` `{"action": "records", "failed": true, "event_type_prefix": "native_cli."}` returned
   `native_cli.response_error`, code `provider_failed`. The Codex CLI printed one stdout line
   (`turn.failed` with a 36-character error message) about 2.0 s after starting, and AR stopped it
   (exit -15, signal 15). stderr was empty.
4. **Gotcha:** the error message itself is not saved, only its length and SHA-256. Check sign-in state next.
5. `cli.auth.status` showed Codex signed in for `worker` only, with no `reviewer` profile, and the failed
   reviewer used the fixed `model-route:reviewer`. This is the most likely cause. The exact message text stays
   unknown until the reviewer is signed in and retried.

**Suggested check for this historical configuration:** if Codex is assigned the fixed reviewer route again, complete the Codex Sign-in card for the reviewer role before retrying the review.

## 8. Which model actually ran?

In a workflow's round operation (`{"action": "operation", "operation_id": "<id>"}`), each output page has
`recorded_model` with `requested_model`, `observed_model` and `provider_id`. The workflow's `rounds[].stages`
lists the same per workload. Observed: requested `grok-4.6`, recorded `grok-4.6-build` (provider `xai.grok-cli`).
Use the observed model when claiming which model did the work. If `observed_model` is null, state only which model was requested.

## 9. Recovering the results of a stopped or timed-out turn

Tool `application.history.read`:
1. `{"action": "refresh_execution", "operation_id": "<chat-tools-... operation>"}`
2. `{"action": "search_execution", "operation_id": "<same>", "selector": "result", "limit": 16}`.
   Optional `query` filters by literal text. Follow `next_cursor` without refreshing again.
3. `{"action": "recall_execution", "record_id": "<record_id>", "offset": 0}`. Follow `next_offset`.

Observed: `coverage_complete` was `false`. In one stopped turn, the arguments of an unconfirmed memory save
never appeared in the search, so that draft had to be rewritten. Treat a missing hit as unknown, not as
"did not happen", and save important drafts early.

## Live route checks so far

- **Grok 4.6: proven live** as a worker (`grok46-worker-1`) and as an independent reviewer (`reviewer-grok46-1`),
  in workflow `wf-readme-links-sonnet-grok-2026-12-11` and `wf-harness-save-grok-sol-2026-12-11`.
- **Claude Haiku and Sonnet: proven live** as workers, and Haiku also as a reviewer.
- **Model Fleet & Catalog bounded reads (proven):** `application.models.fleet` `presets` (20 presets), `routes` `view: "planning"` (61 routes), `load_presets` (0), and `application.models.catalog` (62 model IDs) all return `view: "bounded"` with `pages.<list>.{items,offset,total,next_offset}`.
- **Context-summary on Codex CLI (proven after `edee6aa`):** Codex CLI/SDK and Grok CLI adapters now honor `internal_effort="low"` on internal structured calls, so `context-summary` on `openai.codex-cli / gpt-6.2-sol` completes cleanly (`Conversation quotes verified`, `quote_count: 9` in 32.2 s) instead of hitting the 45 s timeout at `high` effort.
- **HTTP ingress failure accounting (proven after `6e05274`):** Service-level HTTP rejections (such as HTTP 400 `models.endpoints.invalid_request`) are marked passed-on at `remote.ingress` rather than double-counted as phantom `unknown · unstated` failures in `application.logs.read` `failures`.
- See [Delegation and Review](Delegation-and-Review.md) for the later explicit-route Codex review, Grok-heavy pool policy, and automatic backup failover checks.

## Not yet proven

- Codex GPT-6.2-Sol answering through the fixed reviewer route after reviewer sign-in.
- A review through the newly configured fixed Grok route; the earlier Grok review used an explicit route.
- Grok 4.5 answering at all.

— Agent Rocko
