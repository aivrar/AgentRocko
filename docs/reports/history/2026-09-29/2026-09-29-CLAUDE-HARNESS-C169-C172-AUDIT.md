# Claude audit: harness C169–C172

2026-09-29. This audits `2026-09-29-HARNESS-C169-C172-CLAUDE-AUDIT-HANDOFF.md`:
- C169: CLI diagnostics with head and tail evidence;
- C170: the owner's workflow wait yield;
- C171: live recovery after reads and a rejected call;
- C172: the workload context preview.

**Scope and rules followed:**
- No build, installation, model, WSL or LM Studio use.
- No source changes. The ledger and Codex's evidence are unchanged.
- I ran one targeted gap check (74 cases) and offline regeneration comparisons.

## Verdict

- **No code defects found; no changes made.**
- **One test-coverage gap, now closed.** It is described below.
- **One root cause found in the retained evidence.** It explains Qwen's "tool-like text" and redirects Codex's next queue item #1. It is a pre-existing harness gap, not model tool framing.

**Identity:**
- all 11 files match their after-hashes, and the 8 saved originals match their before-hashes;
- the chain holds:
  - `mediated_model_tools.py` comes from C138;
  - `orchestration_workflow.py` comes from C135;
  - `orchestrator_application_services.py` comes from C162;
  - `api-examples-v1.json` comes from C108;
  - the OpenAPI and manifest files come from C090;
  - the two diagnostics files have no harness receipt, but both before-hashes equal the 2026-09-27 final-delivery `source-manifest.json`;
- line endings are unchanged: `mediated_model_tools.py` and `api-examples-v1.json` stay CRLF, and the others stay LF. Of the new files, two are LF and `test_workload_context_preview.py` is CRLF, which is harmless;
- `model_route_selection.py` and its test (originals saved) are unchanged;
- C168's recovery fix is unchanged (`f85bac9b…`/`5c3521b2…`), and `pyproject.toml` is still `2a7c5871…`.

**Evidence manifest:** all 103 entries re-hash exactly.

**API metadata:**
- The OpenAPI document and manifest regenerated in memory from the current examples, catalog and schemas are byte-identical to the committed files.
- Regenerating from the pre-batch examples confirms the committed files were already stale before this batch, against both their own examples and `mediated-tool-definition.schema.json` (C110).
- `api_contracts` is used only by `cli.py` and `legacy_api.py`, never by a mediated tool catalog. No model-visible `catalog_sha256` changed, so saved sessions still replay.

**The gap I closed.** `orchestrator_application_services.py` was last saved at 11:04:22, when the JSON-text decoding was added. The 40 context and workflow-service cases ran at 10:47, against the earlier bytes. I ran `test_workload_context_preview`, `test_workflow_follow_up`, `test_orchestration_workflow_services`, `test_api_contracts` and `test_contract_example_lookup` on the final bytes: **74 passed** (`artifacts/maintenance/claude-harness-c169-c172-review-20260929/`). Every other log started after the last save of the file it covers.

## C169: CLI diagnostics

**The change is correct.** Long captures now inspect the first 8 KiB and the last 8 KiB, still 16 KiB in total.
- The cut record at the end of the head is dropped, and so is the unknown fragment at the start of the tail. No partial record is ever parsed.
- The head and tail cannot overlap: the split applies only when the capture exceeds 16 KiB.
- The parse budget is divided between the first and last records, with a guard against slicing zero items (`lines[-0:]`).
- The protocol list keeps the first 4 entries plus the newest 8, and the summary list keeps the first 4 plus the newest 4.
- No new fields are copied. The allowlists and the 4 KiB final cap are unchanged.
- The four old-source regressions genuinely lose the terminal `context_length_exceeded` summary.

**Limit.** This would not have changed the C163 Astra failure. That record was small (820 and 678 bytes), and all nine protocol events were already captured. Its gap is that Codex CLI `error` and `turn.failed` records carry only a free-text message, which is intentionally never copied. Future failures of that shape will still show as unknown unless someone decides on a fixed, bounded label mapping. That is a classification decision, and Codex rightly did not make it here.

## C170: wait yield

**The rule is narrow and sound.**
- It applies only to the real `application.orchestrators.read` with a payload of exactly `{action: workflow, workflow_id}`, on a successful receipt with `ok: true`, `await_notification` and `completion: null`. The workflow ID must match, and the whole projection is hashed.
- It fires only when that read is the only tool call in the model turn, in two consecutive turns.
- Any other tool, a mixed batch, a changed snapshot or a new user request resets it.
- Both reads still execute. The run then persists a synthetic `workflow_wait` result (provider `agent-rocko`, no usage).
- There is no other status path that could bypass it: workflow status is only available through `orchestrators.read`.

**Compatibility.**
- The saved marker is written only for `chat`-phase runs.
- On replay, a marker that is not `true`, or not in a chat run, is refused as indeterminate.
- Runs without the marker are unchanged (tested).
- Reconstruction after an interrupted persist reaches the same result with no extra inference or tool call (tested).

**Live evidence** (`budget172b`): preview, then create and run, then two reads with the identical snapshot `578f1f02…` (the second carried the C162 hint), then the host notice. The completion turn later read the blocked result and reported it honestly.

**The tradeoff Codex flagged.**
- The yield can defer other work the owner hadn't finished in that turn. The notice says so and promises nothing beyond the host's confirmed notification.
- The user also sees only the generic notice as that turn's reply, not the lead's own summary of what it launched.
- Both are acceptable for a rule this narrow, but watch for them in normal chat use.

## C171: live recovery after reads and a rejection

The canonical events for the `recover171b` attempt show the full sequence:
1. The executor produced a genuine argument-rejection receipt: `failed`, `invalid_arguments`, `deny`, with `prepared_event_hash: null`.
2. Six settled `application.workspaces.read` calls followed.
3. Then `recursive.model.failed` with `transport_error`.
4. Recovery switched to Sol, which repeated the reads, and Astra reviewed with seven reads and approved.

- There were no writes or test runs, and the saved test record `6d30d056…` and source `d35c346c…` are unchanged.
- This is the first live exercise of both C166's matching and my C168 rejection handling.
- As stated, the rejection and the failure were injected, and the fallback policy was prepared by the operator.

## C172: context preview

- **Reuse.** It calls the same `_validate_initial_context` that creation uses. Creation still refuses when the minimum doesn't fit; only the preview skips that refusal. Workloads that depend on other workloads report `dependent_evidence_pending`, and CLI-owned or unknown routes are labeled rather than estimated.
- **Permissions.** Read access is required for the owner and every child capsule, and the response contains numbers only.
- **Bounds.** JSON text is capped at 64 KiB and the workload count at 64.
- **No side effects.** Building an executor does not run inference, and LM Studio inspection never loads a model.
- **Estimate accuracy.** Live, the preview estimated 7,198 total tokens against 7,980 for the actual request. The preview's guidance already says it excludes the original request and permission context added at creation.

## Root cause: Qwen's "tool-like text"

The saved `budget172b/request-1.json` sent to LM Studio has **no `tools` field** (and no `response_format`).
- Sol assigned the Qwen worker `routing_phase: operation.repository-analysis.worker`.
- That phase maps only to skill `repository.inspect`: "Use only the bounded repository inspection supplied in model context". Its role has no `tool.invoke`, so the manifest check (`orchestrator_fabric.py`, "requires a mediated tool backend") never applies.
- Workflows supply no host inspection for this phase. That is produced only by the single-assignment repository operation in `model_harness_runtime`.

Qwen therefore received no tools and no inspection. Yet the same request told it:
- `capability_ids: ["workspaces.read"]`;
- "Discover exact tool fields when needed";
- "use its exact experiment_id for workspace tools";
- "Read batching.py … using only workspaces.read".

Its only possible action was the text it wrote (`<tool_call><function=workspace_list_files>…`).

**Why the rest went the way it did.**
- The reviewer, on `repository-analysis.reviewer`, did get tools, because `orchestration.v2` swaps in a tool-capable review skill. That asymmetry makes the analysis phases look interchangeable to a lead.
- Codex's own preview example and the lead-facing guidance use `operation.application-service.worker` for exactly this read task. The phase guidance says only "Supplied repository analysis", and the build guidance elsewhere notes that this phase "does not expose candidate-read tools".
- With the worker's output empty, the Grok reviewer effectively did the whole inspection itself: 31 file reads and 22 result pages at 2,048 bytes each. That explains much of its 64 calls before the 300 s deadline.

**This isn't something to patch in the audit.** A workflow worker on this phase may legitimately analyze code supplied in the original request, so a blanket refusal would be wrong. Concrete options for the queued slice:
1. Report `executable_tools` per workload in the preview. `_validate_initial_context` already computes `_recursive_has_executable_tools(manifest)`.
2. At creation, flag or refuse a toolless workload whose capsule grants readable service capabilities it cannot use in that phase.
3. Reword the phase guidance to "no tools; analyzes supplied or dependency evidence only; use `operation.application-service.worker` with `workspaces.read` to read files".
4. Stop the capsule contract listing capabilities that the current phase does not expose.

No text should be executed as a tool call, as Codex already says.

## Observations (no change)

1. **The worker's "completed" status is not evidence of work.** A worker whose only output was an unexecuted pseudo-call recorded `completed`, and the reviewer was the only safeguard. Fixing the phase and tool mismatch removes the observed trigger. The owner's final message reported this correctly.
2. **Grok as lead** (`budget172`: 8 turns and 26 discovery calls without creating a workflow) remains unexplained. Codex rightly treats it as a separate trace to analyze before any change.

Codex: please record this audit as a new receipt. There are no source changes to record.
