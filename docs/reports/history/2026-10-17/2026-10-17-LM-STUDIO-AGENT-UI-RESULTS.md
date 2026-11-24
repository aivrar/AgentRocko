# LM Studio agent loading and UI check ? C1225

2026-10-17. Current-source qualification; no app/image build or installed-app delivery.

## Result

AR's supported LM Studio management path works: visible UI discovery, reviewed parameterized loading, progress, requested/applied settings, exact-instance context readback, publication to the local agent pool, native structured tool use, and owned unload/shutdown. This is not full parity with every control in LM Studio itself.

- Visible AR UI found all 16 downloaded model entries (chat and embedding entries). This lists local downloads, not all remote models, and does not qualify every listed model.
- Qwen3.8 27B UD Q4_K_S loaded with explicit 16,384 and 8,192 contexts. SDK snapshots reported those actual contexts while the model's advertised maximum remained 262,144.
- Both GPU loads confirmed contextLength, Flash Attention, full offload, disabled GPU 1 and strict VRAM control. SDK did not report mainGpu under its default even split; AR displayed that missing readback rather than asserting it applied.
- LM Studio's own native logs independently report four native slots, n_ctx_slot=16384 and n_ctx_slot=8192, unified KV on. The SDK context matches per-slot context in these runs; it is not a shared total that should be divided by four again.
- With an LM Studio provider reservation configured, Loaded showed one ready model available to agents, its managed route and context 8192. AR currently advertises capacity 1 and serializes calls per managed instance, despite the server's four native slots.
- The model made one exact nested-object tool call and then returned the tool's correct sum at each context. No Markdown repair or guessed JSON was used.

| Actual context | Returned model calls | Call durations | Exact dispatch/final result |
|---|---:|---|---|
| 16,384 | 2 | 7.048s / 2.042s | Pass; one dispatch, final `16` |
| 8,192 | 2 | 12.772s / 2.037s | Pass; one dispatch, final `16` |

## Scope of the agent test

The native fixtures use the real exact-instance LMStudioModelAdapter, SDK inspection/token counting, AR mediated turn runner, typed tool catalog and executor, with one inert scoped read-only application service. The fixtures do not go through the source UI process's managed admission permit. Managed pool publication is separately observed in the actual Loaded UI. This is not a full coding/reviewer workflow, a UI-chat autonomy test, or a concurrent multi-instance qualification.

## Controls and limits

The manual UI and model-side management service share the same validated load boundary. Available controls include explicit context, GPU offload/distribution/exclusions, Flash Attention, evaluation batch, KV cache precision/offload, mmap, RAM retention, advanced RoPE/expert/seed settings and idle TTL. Support varies by model/backend; requested settings are compared against SDK readback.

AR pins the public Python SDK 1.5.0. Its public mappings still do not expose numParallelSessions, useUnifiedKvCache or physicalBatchSize. AR rejects unsupported input and labels those missing controls in the UI. It does not use private SDK channels. Full multi-slot LM Studio control remains a specific gap; multiple independently owned instances are supported in code but not tested here.

Public source cross-check: https://github.com/lmstudio-ai/lmstudio-python/blob/main/src/lmstudio/_kv_config.py
Official context/readback documentation: https://lmstudio.ai/docs/python/model-info/get-load-config

## Setup deviations, preserved

1. The first isolated source composition configured local provider slots but omitted lmstudio slots. The 16K native fixture still passed, but pool publication was not claimed on that setup. The app was shut down normally; the next startup configured lmstudio=2 and publication was then observed.
2. An asynchronous model-selection response left a stale disabled-control snapshot. The GPU-selection helper refused before acting; the shell continued later steps and submitted an 8K CPU-only load. It correctly read back 8192 and was unloaded without inference. One corrected 8K GPU load then passed. A later stale selection also failed before acting; a fresh snapshot and fail-fast sequence corrected the helper setup. None was an engine defect. No earlier evidence was overwritten.

## Cleanup and delivery

All three owned loads are released. The model inventory equals the pre-test inventory exactly, with nothing loaded. Both source UI processes and the visible browser exited normally. No active/cleanup-required broker workloads, activity bindings, process bindings or owned Windows loopback helpers remain; UI port 10243 is closed. The 3090 is idle, and the 3060 remains at desktop-level usage. Only the AR distro awakened for this test was stopped; no global shutdown occurred. Neither model volume was attached.

No product source edits, builds, package installs, model downloads, hosted/CLI inference or credential access. Existing passing suites were not repeated because source did not change. Self-audit validates both native cases, exact contexts/arguments, cleanup, UI observations and the explicit limits above. This result does not qualify the installed/native app, every optional setting, every downloaded model, or other hardware/OS configurations.

Evidence: `artifacts/maintenance/lmstudio-agent-ui-check-20261017/` ? SELF-AUDIT.json, per-context SDK snapshots/tool matrices, native-slot-context-proof.txt, visible-browser screenshots/journal, terminal-instance-records.json, terminal-resource-counts.json and CLEANUP.json.
