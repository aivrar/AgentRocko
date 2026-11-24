# LM Studio SDK controls — C1226

Completed 2026-10-17. Source changes and visible source-UI qualification; no app/distro rebuild, installed-image upgrade, model download, or credential use.

## What changed

AR now uses the official **JavaScript SDK 2.1.0** for downloaded-model discovery, exact-instance inspection, loading and unloading. Python SDK 1.5.0 remains for public prompt formatting/token counting, and inference remains on the existing HTTP adapter. Python 1.5.0 is the latest stable Python release checked; the inspected 1.6 beta still lacks the needed load controls.

All **35 public `LLMLoadModelConfig` fields** in the pinned JS release are represented in AR's shared validated options. The UI and Rocko's existing model-management service use that same boundary. This includes concurrent predictions, shared/separate KV, physical/evaluation batch sizes, MTP/draft controls, CPU expert offload, memory/cache settings, templates, and MLX-specific options. Backend and hardware support still determine which settings actually work.

Explicit parallel loads can advertise 1–64 slots only after LM Studio confirms the requested capacity. Existing/unspecified loads retain one slot. AR's resource admission remains in force. Routes use actual loaded context, including a smaller context when explicit automatic fitting is enabled; advertised model maximums do not become loaded context. The existing dynamic tool/context adaptation remains in place.

Requested or inherited raw engine configuration/argument overrides remain available for managing a load, but those loads do not publish agent-chat routes: such overrides can supersede the typed scheduling settings. The UI explains this. Requested settings missing from SDK readback are reported as unconfirmed.

The SDK bundle is 519,168 bytes, uses the Node interpreter already packaged with AR, and includes locked versions/integrity identifiers and licenses for 12 production packages. No npm/install/download happens at application startup. The saved rebuild recipe reproduced its exact hash. Official source: [lmstudio-js](https://github.com/lmstudio-ai/lmstudio-js), with the precise upstream types and npm metadata retained in the packet.

## What passed

- Visible AR browser UI discovered the same 16 downloaded model entries and drove the load/unload controls. Screenshots were inspected.
- Existing Qwen 3.8-27B GGUF ran with **two 8K prediction slots**, once with separate KV and once with shared KV. SDK readback confirmed all 12 requested settings in both loads; native server logs independently report two slots and 8192 context per slot.
- Each load ran two real AR tool workers concurrently through the **actual in-process lifecycle executor**. Four workers passed, eight returned model calls total: each made one exact nested-object read-tool dispatch, then answered 16. The owned active-call counter reached two and returned to zero. This closes C1225's managed-permit test gap.
- A small Nomic embedding model loaded at 2048 context. The UI correctly flagged CPU expert/GPU offload as not reported by its SDK readback. Embeddings are not published as chat routes.
- Targeted Linux checks: 114 passed and 11 subtests passed. A final 9-case parallel/embedding subset passed after the last compatibility refinement; these counts overlap. Final UI checks: 96 passed. All changed Python files passed Ruff.
- Lost acknowledgements, cancellation, parent EOF, owned-helper cleanup, unconfirmed capacity, automatic fitting, inherited raw overrides, legacy embedding readback and one-slot compatibility have targeted coverage.

The self-audit caught and fixed an embedding compatibility assumption: the old Python management path reports embedding context in its load config without the extra LLM-only field. A regression test covers it. No new permissions, tool catalog or routing-policy version was introduced.

## Limits and cleanup

These were operator-sized tool fixtures, not a new autonomous coding campaign. Only the stated NVIDIA/GGUF two-slot settings and one embedding load were exercised live; speculative acceleration, MLX and every backend/field combination are not qualified. Shared KV is competing pooled memory, not a guarantee that two simultaneous maximum-length requests both fit.

Setup errors are retained and distinguished from product failures. The first concurrency fixture imported an unrelated test package and made zero model calls; correcting its import path reused the same owned load. One later navigation action requested a panel that was already open and dispatched no load. Earlier collection/fixture mistakes and the rebuild helper's corrected relative path are also disclosed in `SELF-AUDIT.json`.

All three owned model loads were released. The final inventory exactly equals the initial inventory: 16 downloaded entries, zero loaded models. Resource records show no active/cleanup-required work, all owned processes/activities stopped, the source UI and visible browser exited 0, and port 10244 closed. Only the idle AR test distro was terminated; the external LM Studio application remains running. The 3090 is idle at 0 MiB; the 3060 desktop was untouched. Model volumes were not attached.

Delivery remains **source-only**. Packaging includes the new SDK assets, but this task does not claim an installed-app upgrade or bypass the installed source updater's packaging/dependency checks.

Evidence: `artifacts/maintenance/lmstudio-sdk-controls-20261017/` — `SELF-AUDIT.json`, `source-changes.json`, `source.diff`, `line-ending-proof.json`, test logs, native context proof, UI journals/screenshots, per-worker records, `CLEANUP.json`, SDK lock/notices and `evidence-manifest.json`. Receipt: C1226 in the work ledger. Previous sealed packets and receipts remain unchanged.
