# C543: explicit narration GPU follows through into the saved batch

AR-C07 was a conditional placement gap: dedicated setup could spawn Speech capacity on cuda:1 while narration with no device setting selected an existing same-model cuda:0 worker. New production previews now align explicit device choices in extra-worker setup and narration requests. A choice on either side supplies the missing choice on the other; conflicting choices fail before dry runs, project creation or worker spawn. Both automatic still use the existing shared-pool behavior.

The canonical cpu/cuda:N constraint is stored in the already existing prepared Speech options and submitted batch. No ephemeral worker ID is added, so replacement workers on the same device remain usable. Existing saved prepared batches are not rewritten, and exact retries return their original saved work. The original caller plan is not mutated. Precision remains the extra worker's creation setting, not a new shared-pool precision selector; the UI calls this out explicitly.

Only CreatorProductionRuntime.preview and one small device-validation helper changed. The existing private registry and its device filter are used unchanged. Speech engine files, identity, transport, resource admission, ownership, cancellation, worker cleanup, schemas, tools, routing policy and grants are unchanged. Three UI labels/help strings clarify narration device, extra worker precision and automatic/shared-pool behavior.

## Verification

- Six new behavior regressions failed before the fix: setup-only/request-only device inheritance, canonical aliases, two conflicting choices, and missing affinity in the actual saved batch.
- All **16 producer tests** pass on final source/test bytes, including the six new cases and existing review/recovery/cleanup/replay cases. Four UI production-client cases pass; Ruff is clean.
- The saved-batch test feeds its actual persisted device into the real WorkerRegistry selector with same-model workers on two devices. It selects cuda:1, then selects a replacement cuda:1 incarnation while the unrelated cuda:0 worker stays ready.
- AST comparison confines existing production-method changes to preview. Unchanged line endings are preserved in all three changed files.

These are isolated source/selector checks, not physical GPU inference proof. One test's unexecuted final assertion initially named a nonexistent list_named helper; it was corrected to the actual load_named/FileNotFoundError boundary before the final run. No product defect is inferred from that test helper.

Next: a source-only warm restart and a small live UI production with an existing same-model worker on one GPU and narration selected on the other. Record physical worker/device and cleanup; do not reload an LLM or download weights. This operation continues without an app build.

Evidence: artifacts/maintenance/creative-production-speech-device-20261006/manifest.json. The creative plan's ten blocks remain in progress.
