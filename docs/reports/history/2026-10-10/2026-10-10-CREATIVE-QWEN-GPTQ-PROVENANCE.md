# C889: bind GPTQ cold-memory savings to the qualified publication

The dependency-only delivery and visible source-UI check completed in [C888](2026-10-10-CREATIVE-QWEN-GPTQ-DELIVERY.md). A shadow review arrived at its seal and identified a conditional scope gap: matching engine/variant/config/version values also admitted legacy or synthetic publications, an alternate worker script, and LoRA-bearing starts to the reduced cold-memory estimate. The successful C888 UI run used none of those alternatives.

That gap (`SA-C888-GPTQ-COLD-QUALIFICATION-01`) is fixed. The reduced branch additionally requires:

- The canonical managed Qwen7B GPTQ model view, with the exact reviewed pack lock, qualification receipt, and all 21 published path/hash/size bindings.
- The unchanged default qualified worker source; explicit alternate scripts are excluded.
- No LoRA adapter.

The check reads bounded installer-owned metadata and the small worker source, not checkpoint contents. Existing content-presence checks, exact dependency/config/precision/placement gates, fresh estimate comparison and live resource admission remain. Unknown or changed publications/loaders/adapters retain the full conservative host-staging estimate. This relies on the existing managed publication authority; it does not claim to rehash 12 GB of weights at every load or enforce a physical-memory cap. FP16 describes compute precision, not every packed tensor's stored dtype.

Future changes to that loader or pack deliberately invalidate this optimization until reviewed. Other engines and ordinary full-staging behavior are unchanged. No permissions, routing policy, tool catalog, dependency, API contract or capacity limit changed in this follow-up.

Verification on final bytes:

- The unqualified-publication regression fails on C888 (`True` instead of `False`).
- All 34 focused publication, cold-estimate and existing content-preflight cases pass in 6.10 seconds; Ruff is clean.
- The real installed metadata still qualifies, and its entire estimate is byte-for-byte equal as JSON data to C888's checked result: 17,802 MiB, unchanged checkpoint/workspace/inventory identity. No tensor read/hash or model call was needed.
- C888's sealed 352-file packet remains unchanged. Every unchanged source line keeps its original bytes; `pyproject.toml` remains unchanged.

The earlier cold tests now explicitly mock publication eligibility only when testing arithmetic/config/version/placement, while the new publication tests use real reviewed pack metadata and loader bytes. The unqualified integration case stays unmocked. No test creates or loads a large tensor fixture.

There was no new build, install, UI restart, model call or resource mutation. C888's successful source-UI `READY`, worker stop, source shutdown, browser exit and idle-3090 observations remain the live evidence. Installed-image/native-host and other-platform acceptance remain separate. The current census remains 32 selected weighted paths, one speech spelling caveat, five optional-mode gates and one user-deferred Moshi mode.

Shadow letter `for_main_coder_20261010_040531.md` and its entire `2026-10-10_C888_cold_memory_040000/COLD_MEMORY_SOURCE_AUDIT.md` were read, acknowledged and archived without changing their bytes. Exact identities are in the packet's `shadow-read.json`. C887's separate conservative native process-group crash-recovery follow-up remains explicit; this patch does not weaken unknown-child holds or expand into that work.

References:

- Main delivery/UI report: `2026-10-10-CREATIVE-QWEN-GPTQ-DELIVERY.md`.
- Follow-up evidence: `artifacts/maintenance/creative-qwen-gptq-provenance-20261010/manifest.json`, `receipt.json`, `before.txt`, `tests-final.txt`, `ruff-final.txt`, `installed-metadata-check.json`, `originals/`, `final/`.
- Changed code: `src/agent_rocko/omni_cold_memory.py`, `src/agent_rocko/omni_private_worker.py`.
- Tests: `tests/foundation/test_qwen_gptq_cold_memory.py`, `tests/foundation/test_qwen_gptq_publication.py`.
- Current checklist: `2026-10-08-CREATIVE-FULL-REMAINING-CHECKLIST.md`; receipt history: `docs/reports/audits/2026-09-26-four-donor/work-ledger.json`.
