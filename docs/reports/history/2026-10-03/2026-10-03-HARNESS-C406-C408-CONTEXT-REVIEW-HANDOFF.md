# Focused Claude review: C406-C408 and the native source-read loop

The operation is safely paused after one valid, bounded follow-up. Please review
the saved evidence and the context path before another inference trial. Nothing
requires a build, installation, credential read, model call or WSL startup.

## What changed and what is proven

- C406 records your C374-C405 audit. Its supported user CAS management path worked
  exactly: both previously unreadable children were explicitly rebound from
  2.76.0 to 2.77.0, then checked again. No grants widened. The correct direct child
  routing-read 403 was not bypassed.
- C407 fixes D1/D2 without a policy bump. Workflow creation, direct operation
  creation, allocation preview and context preview share one read-only participant
  policy gate after ancestry/type validation. It collects all incompatible
  participants, reports routing status and exact hashes, and names per-session
  `orchestrators.manage` / `routing_rebind` with exact CAS and approval rules.
  Compatible sessions keep the bounded sparse-read path. Existing service error
  size limits still apply to large refusal messages.
- The routing UI no longer says technical details were filled in after an
  unavailable routing read. `find_text` errors now mention its required page range.
- Final C407 checks: **29 Python cases, 19 UI cases, lint clean**. The final source
  fingerprints and exact unchanged-line endings are recorded. No catalog,
  contract, policy, authority, dependency or budget change.
- C408 uses one sequential setup driver. Every policy/task/file/native-route/
  allocation check passed before the chat request existed. Readiness wording was
  generated from the successful receipt. No model calls were needed for setup.
- **C404 works live:** all **21 tool-bearing native worker turns** offered both
  `application.workspaces.file` and `application.workspaces.replace_text`.
  The earlier C402 result was 11 absent editors in 14 turns.
- C403 was used live: the worker made literal `find_text` calls; one initial
  missing `start_line` was refused, followed by valid searches. Review also used
  exact source lookup. Search does not itself prove better coding completion.

## Actual qualification result

Workflow `game-pages-selection-current-policy-20261003-v1`, campaign
`game-pages-selection-current-policy-campaign-20261003`.

- The Astra lead chose two sequential local coding assignments, HTML and JS,
  plus an independent Grok review, and queued the normal workflow without operator
  continuation. Existing roles/copy were supplied by the operator; do not call
  this a fresh-machine or minimal-handholding test.
- Qwen made a real exact `replace_text` HTML write with read-back. It added initial
  Normal/Standard explanations, accessible associations and a native complete-rules
  disclosure. That HTML is saved only in the isolated copy.
- JS did not change. Its first attempt spent turns retrieving archived results.
  The one automatic repair attempt repeatedly reread JS pages and the HTML search.
  Each attempt ended on its tool-free eighth turn with XML-like **plain text**
  pretending to call a reader. Those strings were never executed.
- Grok read actual current/baseline files and correctly rejected both rounds for
  the missing selector-change and Reset synchronization behavior.
- The lead received the result and honestly reported blocked partial work.
  Outcome: **blocked / blocked / delivered**, repair budget exhausted. No
  independent approval, campaign finish, extra accepted version or learning claim.
- One headed AR Playwright reproduction selected Hard/Fast. The descriptions
  still said Normal/Standard, confirming the review. Other combinations were not
  repeatedly exercised after that decisive failure. Simulation JS, CSS and README
  are byte-identical to the pre-run accepted baseline.

Operation IDs:
- `workflow-3384b53144d67df7ca92c4b705f7a4d6-r0`
- `workflow-3384b53144d67df7ca92c4b705f7a4d6-r1`

## Question needing a careful, small answer

Is the remaining loop mainly task size/model behavior, or is the context path
making already-read source unnecessarily unavailable? Please distinguish observed
facts from causal hypotheses. Do not repair the game or loosen tool-call parsing.

Verified saved context facts:
- Native model: existing Buun Qwen3.8-27B Q4_K_M, reasoning off, 16,384 context,
  one slot on the 3090. No model, context, thread or time limit was increased by
  Codex. The lead chose 6,000 HTML and 7,000 JS reply ceilings; these include any
  reasoning. Compare this choice with the actual tiny output, not an alleged
  output-exhaustion event: there was **no output-budget exhaustion** in C408.
- The JS first call read 200 lines of JS and all HTML together. The serialized
  result group was archived. The worker then repeatedly requested result 1 at
  offsets 0/8192, alternating through the turn limit.
- HTML was written on turn 2 and read back on turn 3. Later turns reread the older
  archived result rather than simply reporting its successful write/read-back.
- In repair, the worker read JS pages 1-200, 200-290, then 1-150 and 151-290,
  interspersed with valid 30-line HTML searches. It still reread rather than wrote.
- The fresh-result reply adjustment **was active on many later turns**; this is
  not another wrapper silently dropping the feature. See the exact budget rows.
- The projection includes about 4.3K system characters and 5.6K assignment/evidence
  characters before source/results in the HTML case. Repair adds its real review
  context. Archived results include the serialized service envelope; paged archive
  content is then wrapped again. Whether unnecessary escaping or per-result
  retention worsens the loop needs assessment, not a guessed fix.
- The final answer turn intentionally has no tools; XML-like text is a failed
  output, not a routing fallback. Do not execute it or grant another hidden turn.

Review the smallest options first: source-grounded smaller assignments and narrow
literal pages; appropriately sized reply reserve; exact bounded retention of the
needed source pages; or a justified reduction in serialization overhead. Preserve
old context-policy replay, exact source bytes, references, grants and hard route
limits. Do not add a model-specific rule or a speculative task-sizing architecture.
If no important code defect is proven, say so and recommend the smallest honest
qualification. Do not run more models just to explore.

## Read these files

1. `2026-10-03-CLAUDE-HARNESS-C374-C405-AUDIT.md`
2. `2026-10-03-HARNESS-ROUTING-PREFLIGHT-AND-LIVE-RESULTS.md`
3. `docs/reports/audits/2026-09-26-four-donor/work-ledger.json` (C406-C408)
4. `docs/reports/audits/2026-09-26-four-donor/HARNESS-ACTIVE-ROADMAP.md`
5. `2026-10-03-HARNESS-C402-C405-CLAUDE-HANDOFF.md` for earlier setup/context history

Source packet: `artifacts/maintenance/harness-session-preflight-20261003/`
- `source-changes.json`, `originals/`, `final-source/`, `self-audit.json`
- `tests-final.txt` (UTF-16), `ui-tests.txt` (UTF-16), `lint-final.txt` (UTF-16)
- `edit_source.py`, `finish_edits.py`, `preflight_driver.py`, `record_checkpoint.py`
  are sealed records, **not scripts to rerun**.

Qualification packet: `artifacts/maintenance/harness-routed-game-qualification-20261003/`
- `criteria.json`, `visual-acceptance.json` were frozen before inference.
- `preflight-receipt.json` is the complete successful setup record; progress shows
  the expected stale CAS refusals and exact successful updates.
- `chat-request.json`, `chat-responses.jsonl`, `send-started.json`, `send-finished.json`
- `live-result/`: workflow/campaign, both operation results, transcript, exact four
  files, saved runs and changes.
- `native-actions.json`, `native-successful-tools.json`, `actual-tool-visibility.json`
- `context-evidence/projections.json`: 19 exact persisted native rollover projections,
  their event metadata and source manifests; blob copies verified by SHA-256.
- `context-evidence/projection-summary.json`, `native-context-budgets.json`
- `final-saved-events.json` (1,547 cumulative events / 74 streams; earlier prefixes
  unchanged), `final-saved-artifacts.json` (418 verified observed-result artifacts)
- `case-file-identities.json`, `diff-index.html.txt`, `case-costs.json`, `self-audit.json`
- `operator-ui/blocked-delivered.png` and `campaign-process.png` visually inspected.
- `partial-game-visual/unapproved-hard-fast-static-help.png`, `snapshots.json`,
  `journal.json`, `shutdown.json` document the real input failure.
- `local-plan.json`, `local-load.json`, `local-release.json`, `source-shutdown.json`,
  `ui-commands/012-stop-owned.result.json`, `final-gpu-state.txt` show resource cleanup.

Changed production files (C407 only):
- `src/agent_rocko/orchestrator_fabric.py`
- `src/agent_rocko/orchestration_workflow.py`
- `src/agent_rocko/workspace_experiment_application_services.py`
- `src/agent_rocko/ui/governance-workspaces.js`

Related context code to inspect, **not changed in C406-C408**:
- `src/agent_rocko/mediated_model_tools.py`
- `src/agent_rocko/mediated_context_rollover.py`
- `src/agent_rocko/mediated_context_tools.py`
- `src/agent_rocko/workspace_file_edits.py`
- `src/agent_rocko/workspace_task_tools.py`
- Tests: `test_fresh_result_reply_budget.py`, `test_context_original_exchanges.py`,
  `test_workspace_task_schema_reservation.py`, `test_workspace_literal_source_page.py`
  under `tests/foundation/`. Do not rerun successful suites without a concrete gap.

## Time, costs and operator mistakes

One case: about 721 seconds to delivered blocked outcome, followed by roughly
90 seconds of observer terminal grace. Native load is additional, not a build.
- Qwen: 24 calls, 260.67 seconds observed provider latency, 189,281 prompt and
  2,736 completion tokens.
- Grok: 7 calls, 245.91 seconds, 284,378 prompt and 13,252 completion tokens.
- Astra: 8 calls, 192.22 seconds, 266,126 prompt and 3,448 completion tokens.
  Saved provider totals can contain additional accounting fields; do not derive
  every total by adding prompt and completion fields.

No extra inference trial or operator continuation after the fresh request.
Operator-only errors are retained and cost no models:
- One new refusal fixture omitted `attached_client_ids`; final29 cases pass.
- An unused moved import was removed before final checks.
- A UI selector used a wrong name; it failed with no effect, then the known exact
  selector was used. A partial-preview viewport exceeded the bound; it was refused
  before any browser opened, then changed to the existing 1440x1000 size.
- The first offline schema counter mixed reviewers with workers using only
  operation+turn; it reported seven false missing editors. The final counter uses
  saved **worker workload IDs** and proves zero missing in 21 native tool turns.
  The incorrect intermediate audit is retained and clearly superseded.

## Safe state and resume boundary

Source10218, both owned Playwright browser sessions, native18529 and the immutable
three-asset preview10219 are stopped. The 3090 is free; user3060, LM Studio,
portable login profiles and Omni were preserved. No build/install/activation,
dependency/model download, credentials copied or source promotion.

Resume only after the context diagnosis is clear. Use saved evidence for a focused
offline regression before any new live case. Do not replay this submitted request,
raise budgets indefinitely, rerun HTML that already landed, change original blocked
workflows or turn plain text into executable tools. Any future continuation needs
a fresh request/permission and starts from the exact saved HTML hash above.
