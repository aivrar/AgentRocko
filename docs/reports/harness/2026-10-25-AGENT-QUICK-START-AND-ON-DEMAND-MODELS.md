# Agent quick start and on-demand model setups

Date: 2026-10-25. Scope: main Agent Rocko project. Release/tester folders and the Linux image were not rebuilt.

## User-facing changes

**Find agent** now contains a scrollable list of clickable agent names. Search and Show all apply to that list and the existing selected-agent dropdown. The count describes saved agents, rather than implying that they are all running. Rocko and the current selection stay reachable. Archived agents stay out of ordinary recent choices but remain searchable. Clicking outside, pressing Escape or choosing an agent closes the popover.

**New agent** sits beside the agent picker in Chat. It creates a fresh suborchestrator under Rocko and opens its conversation. Choose a name, purpose, saved agent profile and configured model. The model choices include CLIs, hosted connections, loaded local models and enabled on-demand setups. Reasoning and context information appear when the route supplies them. Creation and operator chat access use the existing orchestration actions, with stable request identities if a response is lost. This shortcut does not begin a task until the user sends a message.

The dialog uses compact spacing and keeps Create reachable on short screens. Its geometry was checked at the native viewport and at emulated 1280×720 and 390×760 viewports in the same native WebView. The picker scrolls only its result list, keeping search and explanatory text outside that scrolling region. The native viewport and device scale were restored and checked after the test connection disconnected.

Saved agent profiles remain in **Chat > Team > Agent profiles**. The operator UI and Rocko now see the same profile catalog. Older private master profiles are retained separately with migration guidance; other agents' private catalogs remain private.

Local model and LM Studio load forms now have **Load when needed**. Review the existing form, name the setup and explicitly enable it. This saves a model choice without loading anything. Selecting that choice in New agent or Change model loads the reviewed configuration when inference first needs it. Restart preserves the setup without restoring GPU residency at boot.

The setup preserves context, concurrency, GPU selection, cache settings and resource estimates. Shared context is divided by request capacity when the engine's contract requires it; separate LM Studio KV slots retain their per-request context. The first-use load still goes through the existing resource broker and lifecycle owner. The feature does not evict unrelated models, install engines or download models.

Choose an idle timeout of at least 60 seconds, or 0 to keep the model loaded until manual unload or shutdown. Cleanup checks active, queued and recent shared-route work before unloading. Simultaneous cold requests share the same load. Failed loads back off rather than repeatedly attempting the same setup. Changed native engine/model identity requires a new review. An unloaded setup can be edited under the same name; already admitted requests cannot silently switch to its replacement.

## Ready-to-use local profile

- Agent profile: **Local assistant (Qwen27B)**, ID `local-qwen27b-2x16k-3090`.
- Model setup: **Qwen27B — 2 × 16K — RTX3090**.
- Downloaded LM Studio model: `qwen3.8-27b`.
- Two parallel predictions, 16,384 tokens per request with separate KV slots; GPU 0 (RTX 3090), GPU 1 (RTX 3060) excluded.
- Flash Attention, memory mapping and strict VRAM cap enabled; retain-in-RAM disabled.
- Residency reservations: 16 GiB RAM and 22 GiB VRAM; idle unload after 600 seconds.
- The profile can create one level of its own team within Rocko's existing authority. No extra project or capability permissions were granted. Existing defaults and Rocko's Sol selection were preserved.

Use **Chat > New agent > Local assistant (Qwen27B)**, then send a message. Rocko can also inspect and manage profiles and on-demand setups using the same application services. Its live read-only tool check found both this profile and model setup.

## Qualification

Testing attached to the already visible native app's WebView, without opening Chrome or a separate browser window.

| Check | Result |
|---|---|
| New-agent creation and immediate chat, Sol 6.1 | Completed `READY`; fresh child and explicit operator chat access |
| Saved agent profile selecting an LM Studio on-demand setup | Completed; saving, discovery and restart did not load a model |
| LM Studio Qwen27B, two separate 16K request slots | Three completed `READY`/continuity responses, with confirmed idle unload between cold loads |
| Native stock CUDA llama.cpp, existing Qwen3-8B Q4_K_M | First chat completed `READY` in about 43 seconds including loading; idle unload freed the model |
| Native configuration | RTX 3060, 32K shared context / two slots = 16K per request, Q8 KV cache |
| Rocko read-only tool discovery | Confirmed the useful profile and setup without loading or changing them |
| Final Python regression group | 77 passed |
| Final picker/dialog/model-switch/LM Studio UI group | 15 passed |
| Served UI shell and recursive module dependency checks | 3 passed |
| LM Studio TTL tests in the app's Linux environment | 4 passed |
| Final installed UI | 149 clickable saved agents; outside click and Escape; saved profile/model selected correctly; no page errors |
| Final source adoption | All 21 changed files match both installed source and Python package copies |

Regression coverage includes single-flight loading, warm reuse without reusing another agent's inference identity, cancellation, stale reviews, uncertain LM loads, context accounting, shared-route idle guards, profile ownership, and a real production resolver/conversation integration. UI tests cover canonical creation/grants and lost-sharing-response replay. These simulated cases supplement the native runs; they are not additional live provider trials.

All three disposable children were completed and archived, their temporary publish grants revoked, and test-only model recipes removed. Their conversation evidence remains available. The useful profile and recipe remain enabled, with no model loaded.

## Issues found and practical limits

- One LM chat submission failed during storage admission, before canonical input, loading or inference. A single subsequent admission succeeded. SQLite busy/locked conditions now return a clear temporary-storage message. Other unexpected failures retain sanitized cause frames for diagnosis. This is not a claim that all storage contention has been eliminated.
- The first native setup review exceeded the old 60-second UI bound while reading model identity from slow storage. Native review/save now allow 180 seconds and show elapsed progress. Review remains read-only. The successful model chat is loader qualification, not a speed or quality benchmark.
- The first native page load exposed missing new-module asset registration. Both assets were registered; the served-module graph gate and subsequent native starts passed.
- The first aggregate status check after each of the last two restarts exceeded its 15-second diagnostic bound. After the first occurrence, separate checks of all six reads returned in 0.3–3.2 seconds. Post-start logs from the second show eventual read completions of about 25, 31 and 42 seconds, plus slow audit-log appends; this is evidence of startup I/O latency, not proof of its sole cause. Subsequent UI and closure checks passed. No model message was retried by these status checks. Cold-start status latency remains a separate performance issue; this operation does not claim it resolved.
- LM Studio SDK instance handles remain in lifecycle records and logs. Verified model names now lead in on-demand chat results instead of those internal handles.
- This operation live-qualified stock llama.cpp and LM Studio. Other local engines use the same typed fleet path but were not individually rerun here. The older native 8K full-chat guard failure from the prior session report remains a separate qualification gap.
- The three live LM replies were separated by the short test idle timeout and therefore are not proof of live warm reuse. Warm reuse and concurrent first-use behavior have deterministic regression coverage.
- Windows test Python lacks the LM Studio SDK; its TTL test import failure was resolved by running those tests in AR's actual Linux environment. Ruff passes for the changed files, with the pre-existing E731 finding excluded only in `orchestrator_application_services.py`.
- Normal-user app restarts were used. The already authorized maintenance shell attached the existing owned model disk; this does not qualify a fresh-PC permission flow.

## Evidence and source

The work packet is [agent-picker-quick-start-20261025](../../../artifacts/maintenance/agent-picker-quick-start-20261025/). It contains plans, exact configuration receipts, turn/status snapshots, native screenshots, restart events, source hashes and cleanup records. `SOURCE-RECEIPT.json` lists the 21 product source files; `installed-before` is an installed baseline, not a claim about an initially clean working tree.

Installed-source and UI closure evidence is recorded in `CLOSURE-after.json`, `CLOSURE-after-ui-fit.json`, `LAYOUT-installed.json` and `FINAL-CLOSURE.json`. The latter records the final revision after the compact-layout follow-up. No additional model inference is needed for these closure checks.

The final normal-user source restart adopted revision `a9ac513c5e89cccb4f4122f1862d85f6f5adaa415b5a9c0999cb3cb2570214f8`, with the original rootfs build unchanged. It took about 201 seconds, including about 27 seconds checking source and 161 seconds waiting for runtime readiness. AR is left open on Rocko, Sol 6.1 selected, with the useful Qwen preset enabled and no local models or cleanup leases remaining.
