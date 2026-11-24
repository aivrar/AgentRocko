# C457: Full auto safety and compact creative recipes

Recorded the independent review `2026-10-04-CLAUDE-CREATIVE-C450-C454-LIVE-AUDIT.md` and acted on its material findings. This is source-only; no build or activation.

Changes:

- F1: runtime-wide Comfy stop, model-route release, Speech stop/unload/restart and Omni unload/abort/stop now require ordinary exact approval. This also fences unexecuted older automatic approvals. The immutable V1 allowlist and old request context are unchanged; new grants use policy V2. Exact V1 grant replay preserves its identity and old context, including at the 32-KiB cap.
- Deliberately conservative ownership rule: a reserved start/load is not proof of a successful exclusive start. Existing APIs can reuse a shared instance and an ID can later name another generation. No second ownership registry or unsafe inference was added. Direct runtime stops ask even after an automatic load. The durable production's existing cleanup still automatically stops its own recorded extra worker and preserves shared workers. Future direct auto-stop would need authoritative generation ownership and an atomic stop fence; not required for the present production path.
- F2/F5: a compact recipe card goes into new Full auto request context, not global routing or older saved sessions. It names actual read/effect projections and exact examples, encourages early background production, saved-work reuse and returning while background work runs. Total new execution context is 2,434 bytes. No model, time, tool, context or action limit was raised.
- F3: the published symbolic Comfy submit example now contains short subject-first SD 1.5 prompting, 512-square starting size, negative-prompt cautions and one-job batch guidance. It remains model-specific and schema-driven. Notes fit the existing 1,024-byte cap (823 bytes).
- F6: the composer returns to Guided after each Send. The already-created request retains its exact chosen grant. The help clearly says the mode applies to one message.
- F7: Full auto may authorize the producer checkpoint, as before. The card and UI explicitly distinguish that from independent perceptual review; saved approval records already identify the automatic grant, and production status already warns that generation/render receipts are not independent approval.

Verification:

- 69 distinct targeted Python cases pass across logs. The final authority run covers all 32 authority cases on the final executable code. Related real-service tests cover symbolic compilation/submission/collection and dedicated-worker cleanup that preserves a shared worker.
- 62 UI client tests pass, including proving the next message is Guided without manually changing the mode.
- Ruff clean. All six published API documents regenerate exactly. V1 allowlist and legacy context are exact; unchanged lines retain their original endings. No routing policy, tool definitions, grants, approval-required flags or service scopes widened.
- Test corrections are kept honestly: the first run had 38 passes and 31 failures (30 caused by oversized draft notes; one caused by an uninitialized legacy test session). The corrected 31 pass. After fixing the old-context size precheck, all 32 authority cases pass again. The last test-file edit adds only Ruff fixture annotations; no executable test changed after that run. Python scratch state is outside the packet under the system temporary directory.
- UI source reload and live recipe behavior are pending the next checkpoint. This report does not claim a finished video.

Self-audit: a safe default is preferable to a fragile process-ownership approximation. The card supplies procedure, not new authority. Permission routing remains exact, finite and request-bound; older normal grant replay keeps its original context. Work stayed within creative orchestration; no unrelated runtime/backup changes.

Still open: the saved observatory production awaits its producer review/render. The new guidance needs a live continuation. Independent image/audio/video review and objective quality gates remain separate. The configured CLI window stays 65,536 until a verified route capability justifies a change; no undocumented context increase. Full-auto delegation, weighted creative engines, multi-GPU production, restart/crash recovery and skill reuse remain in the main work plan. No completeness claim for those blocks.

Reference index:

- `artifacts/maintenance/creative-full-auto-safety-recipes-20261004/manifest.json`: exact originals/final files and evidence.
- `src/agent_rocko/task_execution_authorization.py`: V2 bounds, lifecycle fence, versioned request recipe.
- `src/agent_rocko/ui/conversation-client.js`, `src/agent_rocko/ui/app.js`: per-message reset and accurate help.
- `config/product/api-examples-v1.json`: Comfy prompting/batch notes; both generated API documents in `contracts/product/`.
- `tests/foundation/test_full_auto_lifecycle_safety.py`, `tests/foundation/test_task_execution_authorization.py`, `tests/foundation/test_creator_production.py`, `tests/foundation/test_creative_comfy_examples.py`: important regressions and existing authority/cleanup integration.
- `tests/foundation/test_api_contracts.py`, `tests/foundation/test_contract_example_lookup.py`, `tests/ui/conversation-client.test.mjs`: API discovery and UI regressions.
- Packet `python-tests.txt`, `corrected-test-command.json`, `corrected-tests.txt`, `final-authority-tests.txt`, `ui-tests.txt`, `lint.txt`, `self-audit.json`, `regenerated-contracts/`.
- `2026-10-04-CREATIVE-VIDEO-BACKGROUND-RESULT.md`: C456's actual pending production and cleanup.
- `2026-10-04-CLAUDE-CREATIVE-C450-C454-LIVE-AUDIT.md`, `artifacts/maintenance/claude-creative-c450-c454-review-20261004/README.md`: audit and independent evidence. Their hashes are recorded; they are not modified.
- `2026-10-03-CREATIVE-ORCHESTRATION-WORK-PLAN.md`, `2026-10-03-CREATIVE-NARRATION-PROGRESS.md`: current operation and remaining blocks.

Next: load this source and use the visible UI to give one natural continuation to the original saved video production. Qualify the result honestly; avoid an assisted prompt loop if it still fails.
