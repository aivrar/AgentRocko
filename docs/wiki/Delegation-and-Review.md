# Delegation and Review

How Rocko hands bounded work to helper agents ("gophers") and gets it independently reviewed by a different
model. Everything below was run on 2026-12-11 in two real workflows:
`wf-settings-path-gopher-sol-2026-12-11` (ended `blocked`) and `wf-readme-links-sonnet-grok-2026-12-11` (ended `accepted`).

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

Agents I created and verified:

| Agent | Kind | Route | Tools |
|---|---|---|---|
| `gopher-haiku-1` | worker | Claude Haiku route | `implementation.read` (reads AR's installed source) |
| `gopher-sonnet-1` | worker | Claude Sonnet route | none |
| `grok46-worker-1` | worker | Grok 4.6 route | none |
| `reviewer-grok46-1` | reviewer | explicit Grok 4.6 route | none |
| `reviewer-haiku-links-1` | reviewer | Claude Haiku route | none |
| `reviewer-codex-sol-1` | reviewer | `model-route:reviewer` (the fixed reviewer = Codex GPT-6.2-Sol) | `implementation.read` |

## 2. Pick the routing phase to match the tools

Each workload names a `routing_phase`:
- `operation.application-service.worker`: the worker uses its granted read tools. `gopher-haiku-1` read the
  UI source itself and cited files and line numbers.
- `operation.repository-analysis.worker`: **no tools**. The worker only sees what you paste into its prompt.
  `gopher-sonnet-1` and `grok46-worker-1` checked directory listings I had read live with `github.get_content`
  and pasted into their assignments.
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
Nothing ran. The fix was cross-provider pairs: **Grok 4.6 reviewed Sonnet**, and **Haiku reviewed Grok 4.6**.
Then creation succeeded.

## 5. Run it, then wait for the completion notice

`application.orchestrators.run_workflow` `{"workflow_id": "<id>", "run_id": "<stable id>"}` returns at once.
Queued is not done. Reuse the same `run_id` if you are unsure the call went through. When the workflow finishes,
AR delivers a completion notice to the owner as a new turn. Observed for both workflows. Don't poll in a loop.

## 6. Read the results

1. `application.orchestrators.read` `{"action": "workflow", "workflow_id": "<id>"}`. Check `status`, `reason`,
   `resource_status` (`clear` = nothing still held), and `rounds[].stages`, which lists the model and provider
   for each workload.
2. `{"action": "operation", "operation_id": "<round operation_id>"}`. `output_pages` holds each worker's and
   reviewer's saved text. `complete: true` means nothing more to read. Each page has `recorded_model`
   with `requested_model` and `observed_model`.
3. For a partial page: `{"action": "output", "operation_id": "<id>", "workload_id": "<id>", "offset": 0}`.
   Follow `next_offset`.

A reviewer's output is JSON: `verdict` (`approved` / rejected), `summary`, `blocking_findings`,
`suggested_tasks`, `evidence_sha256`.

## 7. What the outcomes looked like

- `accepted`, reason `reviews_accepted_untested`: both workers done, both reviews approved, no blocking findings.
  "Untested" means the workflow had no host test stage. That is normal for a read-only check.
- `blocked`, reason `model_recovery_blocked:recovery_candidates_exhausted:review-settings-path`: the reviewer
  failed and AR found no backup it could use. The worker's output was **kept** and is still readable.

## 8. Gotchas (all observed)

- **Profiles are templates.** Create the agent before you delegate.
- **Same sign-in = not independent.** Haiku cannot review Sonnet. Use a different provider.
- **The fixed reviewer route uses the CLI's `reviewer` sign-in.** `cli.auth.status` showed Codex and Grok both
  verified for `worker` only. `reviewer-codex-sol-1` on `model-route:reviewer` failed about 2 s after start
  (`provider_failed`). `reviewer-grok46-1`, on an explicit Grok worker route, reviewed fine. Claude showed
  credentials for both `worker` and `reviewer` profiles. The missing Codex reviewer sign-in is the likely cause
  of the failure; the CLI's error text was not saved, so it is not proven.
- **Requested is not always what ran.** I requested `grok-4.6`; AR recorded `grok-4.6-build`.
- **No-tools agents only check what you give them.** Reviewers in phase 2's no-tools mode checked the same
  pasted listings, not the live repo. Paste complete evidence, and mark excerpts as excerpts.

## Automatic Backup Failover

On 2026-12-11, Claude Opus 5.5 hit `provider_rate_limited` mid-turn. On the next turn, AR automatically selected Codex GPT-6.2-Sol (high, `openai.codex-cli`) from the master's `backup_order`. Sol then hit `context_budget_exhausted` on that attempt, and AR advanced to Grok 4.6.

The pinned rule `rule-reviewer-when-sol-is-master` designates Grok 4.6 for independent review while Sol is the master. The failover records show master routing. Fixed reviewer activation requires its own verification.

## Not yet proven

- Codex GPT-6.2-Sol as a working reviewer (needs the reviewer sign-in, then a retry).
- Automatic recovery of a workflow workload to a named backup agent, and repair rounds after a rejected review.
- Editing workers with `file_scopes`, host `test_command` stages, and new projects.

— Agent Rocko
