# Local runtime options: managed installation and use

Active continuation authorized by the user after C948. Latest source/live checkpoint: **C956**, `artifacts/maintenance/local-runtime-options-20261010/checkpoint-C956/README.md`; broader integration baseline: C949. This finite source option slice is closed; installed delivery and experimental qualification limits remain separate. Current truth: `2026-10-11-LOCAL-RUNTIME-OPTIONS-CURRENT-STATUS.md`. The earlier bounded comparison is evidence, not completion of this work. The user wants optional runtimes available through both manual controls and Rocko's existing chat tools even when one candidate is not fastest on the present hardware.

## Scope and completion

Work through stock CPU/CUDA llama.cpp, Buun, Rotor, Prism/Bonsai, vLLM and SGLang. Keep installations optional. Use current pinned upstream capabilities, prefer compatible prebuilt packages, and build inference libraries with resource limits when needed. No whole AR distro/rootfs build or activation is authorized. Do not substitute an external unmanaged launch for product support.

For each runtime, record separately: discoverable; install/update/release available; typed load/cache/placement controls; normal fleet load/stop; UI path; chat setup path; restart/recovery; tested hardware/model/actual occupied context. Experimental quality is a visible qualification label, not a reason to hide a functioning optional engine. Unsupported architectures or absent hardware remain explicit limitations.

## Work order

1. **Managed lifecycle:** reconcile native archive installation with missing Rotor/Prism artifacts, and introduce the smallest supported isolated Python-runtime path needed for SGLang and independent vLLM delivery. Preserve shared creative Python, exact package identities, existing ownership, resource admission and transactional install/release. Do not counterfeit immutable build selection.
2. **Runtime configuration:** add SGLang's typed engine path and native cache/parser/context/concurrency controls; update existing fork controls against actual pinned binaries. Carry exact capabilities through preview, configuration, process launch and effective readback.
3. **UI and chat symmetry:** use existing component and inference tools for discovery, review, setup, load, route adoption and stop. Add compact examples where needed. A user must not need a shell or know private staging paths.
4. **Concurrency and cache qualification:** reuse existing models first; test materially distinct supported cache methods and filled-context work. Recover TQ's useful small-model six/eight-slot recipes where compatible. Compare shared pools and multiple GPU placement without treating allocated context as exercised context. New model acquisition uses the visible Model Hub.
5. **Multi-GPU and hardware options:** inspect current native support rather than preserve a stale blanket TurboQuant restriction. Enable supported combinations only with explicit resource and runtime contracts. Keep CPU, heterogeneous GPUs and untested larger rigs distinct.
6. **Closure:** self-audit shared boundaries, targeted final-byte tests, visible UI setup/use/cleanup and a minimally prompted chat setup. State actual remaining delivery blockers; never describe staged-only candidates as selectable/installable.

## Initial gaps confirmed

- Native stock/Buun use qualified component archives; Rotor/Prism catalog rows still name source builds with pending qualification, which the normal installer cannot execute.
- vLLM is bound to immutable shared-Python selection. A working maintenance registration does not survive normal reconciliation.
- SGLang's successful private Python 3.12 experiment is not a catalog, UI or fleet implementation.
- The newer Buun build's short Bonsai pass does not qualify all new cache controls or multi-GPU combinations.
- Existing public engine contracts distinguish only vLLM and llama.cpp. Expanding that dispatch requires checking model resolution, budgeting, status/readback and every shared caller.

## Efficiency and evidence

Preserve C947/C948 seals and their failed attempts. Reuse exact source/binaries/model files where applicable. No repeated unchanged model tests or full matrix. Keep one heavy build/load at a time; preserve desktop headroom. Source-only tests do not imply installed acceptance. Shadow-auditor messages remain advisory; record and fix material findings while continuing independent work.

Current state: in progress, lifecycle and engine integration review. Primary prior references: `2026-10-10-LOCAL-INFERENCE-OPERATION-ASSESSMENT.md`, `2026-10-10-LOCAL-INFERENCE-QUALIFIED-PROFILES.md`, `2026-10-10-LOCAL-INFERENCE-DELIVERY-REVIEW.md` and the TQ `docs/local_worker_model_qualification.md` / `shared/model_recipes.py`.

## Continuation checkpoint: UI and exact installed option support

- The source Install page initially rejected the isolated Python 3.12.14 offers. Fixed the client validator to match the backend's isolated ABI contract; both new cases failed before, all 24 component-client tests pass afterward, and the actual 49-offer page renders. Shadow review 224046 independently confirms this finite source/UI result.
- Source UI runs on port 10228 in `/var/tmp/ar-local-runtime-options-ui-20261010`. It is not the installed app. Prism install has been requested through the visible normal UI; terminal receipt still pending at this checkpoint.
- The first AR Playwright checkbox `check` action timed out and retired its session. Cleanup is confirmed. A fresh visible session using normal clicks successfully reviewed and requested Prism installation. This is retained as an operator/browser observation, not silently called a clean first attempt.
- New Buun codec/entry choices are checked against the exact installed archive's locked help text. Old binaries without that evidence refuse the new controls before launch; existing defaults still work. Focused resolver tests: 22 passed, 1 skipped. The v2 portable archive adds only the captured help payload; native bytes remain unchanged.
- Shadow audit confirms ordinary fixed TurboQuant, TCQ, and dynamic VBR must have separate multi-GPU qualifications. No one-GPU fence has been widened. VBR's configured KV target is not a hard whole-workload VRAM cap.
- Retained runtime target adoption is still open: preserve old installed lock/proof, review target-derived size changes, and keep service generations coherent. No new Buun target has been promoted. SGLang and isolated vLLM public offers remain pending until assembly/import/runtime proof aligns with the pack.
- Rotor build continues with two CPU threads; SGLang assembly is queued behind its exact resource cleanup. Local library work is authorized; no app/distro/rootfs build or activation has occurred.

## Continuation checkpoint: native packages and exact Python seed closure

- Prism completed actual visible Install UI review/confirmation/install in isolated source state. Final screenshot: `operator-ui-install/prism-installed-final.png`. This proves installation, not model quality.
- Rotor build and portable packaging completed; exact pinned sm86/CUDA13 archive is registered as an optional source offer. Its first normal managed installation rolled back because the host-headroom observer was temporarily unavailable. No model qualification claimed.
- SGLang's first assembly installed all 206 pinned wheels, then correctly refused an incomplete declared package closure: standalone CPython also owns pip 26.2.1. A small contained real-uv offline bootstrap reproduction proves this. Draft SGLang v3 and isolated vLLM v2 now include the pinned seed and SBOM provenance. The integrity check was not relaxed. Both owned environments are being installed serially; terminal evidence is pending.
- Closure mismatch diagnostics now distinguish Python version, owned prefix and a bounded list of package mismatches. Relevant run: 15 passed; the new four-case test file was rerun after removing an unused import, 4 passed.
- A new SGLang load-plan example explains optional installation, exact local snapshot binding, whole-device reservation, per-request context versus shared token pool, and measured concurrency. Existing vLLM example now preserves prefix caching and names the separate isolated owner. API tests: 17 passed. No model/chat qualification credited yet.
- Recording correction: generated API before-copies were not collected with the right filenames at the example edit. Recover the exact original from packet originals where present; otherwise label deterministic reconstruction as reconstruction, never as saved original. Do not invent a hash-chain claim.
- Current unresolved gates remain: actual owned-Python ABI/relocation and lifecycle proof; retained installed-runtime target adoption and rollback continuity; public promotion of independent Python packs/new Buun; hardware/cache/concurrency trials; complete UI/chat setup. C948 is still the last sealed receipt, this packet is WIP.

## Continuation checkpoint: installed generations and managed Python proof

- Rotor's retry installed and resolved normally (`rotor-product-install4.json`). SGLang and independent vLLM both installed their exact owned interpreter/wheel closures through the normal pack manager. No shared creative Python packages were replaced.
- The first SGLang relocation check found a genuine launcher defect (`python -m sglang` has no package `__main__`). A v4 pack invokes the wheel's actual portable console script; normal repair and relocation/import/help checks now pass. vLLM's relocation/import/help checks also pass. Both roots were restored and all tracked children/leases released. This is installation/ABI proof, not model quality.
- Native source changes retain the installed definition and qualified lock as immutable metadata selected with component state. A narrow reviewed native catalog transition can advertise B while A continues resolving, including active-use exclusion, exact replay/abort and interrupted install/release recovery. Legacy capture requires the exact previous catalog/lock and an idle runtime. New tests plus related rootfs-upgrade tests: 33 passed. State UI client: 25 passed. A separate earlier selection had 50 passes and one wording-only failure, subsequently fixed. Public Buun promotion and delivery wiring remain pending; no automatic catalog adoption or app activation is claimed.
- SGLang's full package review is 98,869 compact JSON bytes. Added optional `summary: true` for chat setup: it omits per-file inventory and returns an exact `review_reference`, preserving storage/cost/blockers/licenses. Effects still regenerate and compare the full review. The default UI response remains complete. Relevant service tests: 23 passed. These exposed a missing `isolated_python` enum in the first-run schema and an outdated six-preset test; fixed both (eight presets). The isolated Python version schema received a later escaping correction and still needs its final-byte check.
- The first managed vLLM model attempt was deferred before verification for Windows memory headroom, with no model call or residual process. WSL had roughly 50 GiB available internally while vmmem retained about 38 GiB. Clean-page advice touched only this operation's owned files; no deletion/global cache drop/unload occurred. Windows headroom eventually returned to about 30 GiB before the documented one-CPU compaction call, so that improvement is **not attributed to compaction**.
- Retry 2 spent 307.85 seconds on cold model/runtime verification, then was deferred before loading when verification cache reduced Windows headroom. Retry 3 also refused before verification. These are retained setup/resource observations, not engine quality failures. Retry 4 uses a bounded pressure wait and keeps the same plan/resolver identity instead of throwing away verified state between plan and load. Resource checks remain unchanged. Its terminal result is pending.
- Shadow review request: `shadow_auditor/for_shadow_auditor_20261010_235820.md`, covering the native generation boundary. No new audit response was present at this checkpoint.

## Continuation checkpoint: public offers and first managed GPU proof

- Source offers now include qualified native Rotor/Prism/new Buun, owned SGLang 0.5.21 and independent vLLM 0.31.0. This is source catalog promotion, not installed-app adoption, packaging or activation. Exact before/after catalog and lock identities are in public-options-promotion.json.
- Managed vLLM completed two concurrent source/tool requests with 32K configured context per slot, approximately 6.2K occupied input each. Plan 233.6 s, load/admission 440.6 s (including two CPU-pressure deferrals), calls 44.6 s, GPU peak 18,568 MiB. Cleanup returned the 3090 to 6 MiB with zero tracked processes/leases. No full-32K or autonomous-coding claim.
- First managed SGLang startup found that the generated portable console entrypoint re-entered on multiprocessing spawn. Added a main guard and a before/after regression; final relevant tests: 16 passed. Normal package repair is in progress before a fresh live case. Earlier import/help/relocation checks did not cover this.
- Native generation planning now binds the exact offered and installed locks, including same-version payload changes; first authority directory creation is parent-synced before state selection. Relevant native selection: 42 passed plus one fixture error, then all four corrected cases passed; do not add repeated cases or claim one combined final run. UI 26 passed. Three additional product recovery cases passed on final bytes. Generic update visibility and ordinary catalog-adoption composition remain open.
- Isolated source UI has explicitly retained Prism authority and adopted the new native catalog through a reviewed transition, then shut down cleanly. Browser cleanup also passed. This operator transition is not a general product UI migration feature.
- Native managed model trials, SGLang retry, full UI/chat setup and multi-GPU/cache qualification remain open. C948 is still the last sealed receipt.

## Continuation checkpoint: background setup and owned compiler repair

- Both owned Python packs completed normal repair with the corrected CUDA/GCC JIT closure; tiny JIT-style compile/link passed. Managed SGLang retry3 is running; it is not yet qualified for inference. Managed vLLM's previous two-request result remains narrow evidence.
- Failed SGLang startup exposed an unresolved cold-load phase after process exit. Exact bound-process reobservation now releases the phase before its lease. Targeted tests pass and real cleanup returned zero tracked processes and leases.
- Background setup is now wired into source API, current tools and Models Install. It retains exact review/license authority, has one active job, its own bounded deadline, cancellation and fail-closed installer recovery. Restart distinguishes saved pre-install stages from uncertain installation. Older 17,704 tool definitions are unchanged. No automatic completion notification is claimed.
- Source UI3 is live on port10228. Manual background controls and chat setup are being qualified; native GPU trials and multi-GPU qualifications remain pending. No app/distro build or activation. All records still WIP; C948 remains last sealed receipt.

## C949 checkpoint: source integrated, live qualifications continue

- C949 freezes 92 changed/new source, test, contract and package-input files with 236 evidence entries. It is a source progress checkpoint, not a declaration that this operation is complete. The seal found six unchanged-line ending slips and restored them with exact LF-normalized equality; tests were not needlessly repeated for line-ending-only changes.
- Managed Buun/Bonsai passed two concurrent tool/source pairs at 2x32K configured, around6K occupied per call, 7214MiB GPU peak. vLLM/Ornith's earlier managed 2x32K short protocol also passed. These are not full-window or general autonomous coding proofs.
- Prism loads and generates; Bonsai exhausted its 2048-token reply twice without a tool call. Rotor's second attempt refused Windows RAM before loading. Both remain distinct from installer success. No resource fence was weakened.
- SGLang's previous managed attempt was killed by its 300-second scheduler watchdog during cold Marlin compilation. Source now checks the real warmup health endpoint before advertising ready, with generation disabled only for health checks. A bounded optional 30..1800-second watchdog control preserves old configuration bytes when absent. The next explicitly chosen 900-second case remains pending; no live success on that new path is yet claimed.
- Sol6.1 independently discovered/reviewed SGLang and chose background setup. Two operator-delayed approvals expired, the next exposed a real1800s lease/timeout mismatch (fixed with the required five-second cleanup margin). A subsequent chat job downloaded105 verified package files before a network failure. It cleaned up correctly and did not load a model. The manual UI retry reused the cache and has reached installation. This is operator-assisted continuation, not a clean autonomous first attempt.
- Safe download diagnoses now reach setup status/list and the visible panel; no raw exception, credential or signed URL is shown. New before/after tests:2 fail before, final diagnostic/jobs13 pass.
- The idle source app was stopped normally, all AR Linux processes were checked, then only linbox-Agent_Rocko was terminated to return cached memory. Windows free RAM rose from roughly10GB immediately afterward to roughly36GB later. This was a scoped operator cleanup, not a proven automatic product fix. Other distro/activity was not stopped.
- Current source server: UI5, port10228, isolated state `/var/tmp/ar-local-runtime-options-ui-20261010`. Active setup: `component-setup-ed6cb755f2bee6eb7f963af5a991b926708b9e74`. It is currently installing, not yet complete. No whole-app build/activation.
- Continue: complete manual setup and chat readback, managed SGLang warmup/tool test, Rotor/Prism appropriate model profiles, distinct cache/multi-GPU qualifications, normal catalog-adoption/delivery boundary. Background completion notification remains absent. Read current source/evidence instead of treating an earlier checkpoint's active processes as still running.

## C950: interrupted installer recovery

The earlier UI5 installing status is historical. It was interrupted by an operator-scoped AR-distro termination after UI/WSL commands stalled. No root cause of that stall is established. The restart exposed an exact stopped-installer lease recovery gap, fixed in C950. Three new Linux real-runner tests pass after two test-fixture admission corrections; 23 related cases pass. The actual interrupted transaction is rolled back, its lease released, and source UI7 reopens. The visible manual retry now uses the previously verified cache. Installation and SGLang warmup success remain pending. See checkpoint-C950/README.md in the same artifact packet.

## Continuation after C950: installation complete; runtime trials remain

- **Attribution correction:** the particular old lease's saved terminal reason is `whole_distro_shutdown`. Attribute its release to the scoped shutdown, not demonstrated execution of C950's new assembler hook. The hook is supported by source review and controlled real-runner regressions. Later startup/transaction rollback is separate evidence. Sealed C950 is retained unchanged.
- Manual source-UI SGLang installation completed: job `component-setup-477c2ea384d5057b0dfd9ab15d7a097349b4b17b`, receipt `2b3456bc2d069ee5b151c0e034a4ed4522233fb4aa55b65d83d7020d33d313e1`, approximately654s,208 cached inputs and no new downloads in this retry. The installed screenshot and current package verification agree. This was operator-assisted continuation, not one-shot chat autonomy or installed-app delivery.
- Sol6.1's UI follow-up correctly found installed/verified status and no loaded model, but examined an older failed chat job and missed the later manual success. A focused source fix adds up to three informational later-request pointers for exactly the same selected package set. It never rewrites history, retries work or treats a pointer as an installation receipt. New regression fails before;14 related tests pass after. Live assistant follow-through remains pending.
- Managed SGLang warmup4 **did not start a model**. Plan verification took699.07s, then Windows RAM admission refused for180s; cleanup is zero. The prospective900s native watchdog was never exercised. The next bounded helper retains all resource guards and also advises clean pages from its exact freshly verified model files if RAM is refused; earlier advice covered only the runtime. This is explicit operator assistance, not an automatic product feature.
- Prism's explicit reasoning-off profile loads with exact16K readback. One direct caller was first refused by temporary capacity reduction; the helper now waits only on two exact no-dispatch responses, retaining each result. Retry2 made one correct tool call and a verbose mathematical answer; the other request degenerated into slash repetition. The strict protocol did not pass. Installation/runtime readiness and model/cache quality remain separate.
- Rotor's unchanged planar4 profile is being retried with recovered host RAM. A private fixed-turbo4 four-slot/two-GPU Qwen candidate is prepared, not yet executed or exposed in public configuration. TCQ and dynamic VBR remain separate.
- UI7 was shut down normally after its work ended, and its Edge controller cleanup is clean. Source UI8 is used for the next checks; no app/distro/rootfs build or activation occurred.

## C951: current continuation

See checkpoint-C951/README.md for eight source/test changes, final-byte targeted tests, successful operator-assisted UI chat reconciliation, source-only verification cache advice, exact C950 release-attribution correction, and preserved runtime refusals. SGLang inference, Prism strict concurrent quality, compatible Rotor and positive fixed-TQ multiGPU qualification remain open. Qwen2.5 3B was downloaded via visible Model Hub. Operation continues; no whole-app build or activation.

## C952: two-GPU proof and verification cache

See checkpoint-C952/README.md for eleven source/test files, final-byte targeted tests, private successful four-slot deep-context two-GPU Buun proof, the narrow public exact-lock gate, pressure-aware integrity-read cache, and preserved Rotor/Prism/SGLang failures. Standard native controls and managed SGLang/public Buun live tests are still in progress. No app build or activation.

## C953: small-file cache correction

The managed SGLang attempt exposed aggregate small-file cache omitted from C952 accounting. Every file now spends page-rounded allowance;42 related tests pass,1 skipped. Standard q8 Rotor/Prism3B controls load and call tools but fail the full reasoning protocol. Public Buun was deferred before verification for RAM. See checkpoint-C953/README.md. Operation continues with finite, explicitly justified trials and no app build.

## C954: explicit SGLang warmup limit

The managed run cleared admission, loaded weights and cache, then failed the native600s warmup HTTP limit during CUDA compilation. The explicit reviewed timeout now controls both warmup and scheduler; omitted defaults are unchanged. Targeted regressions pass. Public Buun deferred for Windows CPU pressure before loading. See checkpoint-C954/README.md. No app build; runtime and UI/chat work continues.

## C955: public Buun and UI/chat evidence

Normal public fixed-turbo4 Buun now passes four concurrent two-GPU tool/source protocols. The actual occupancy is about 6.2K per configured32K slot; prior private26.7K proof remains separate. Current UI controls, visible Qwen3 8B download and read-only chat inventory are recorded. Buun catalog wording is corrected;8 preset tests pass. SGLang14 and stronger native controls stopped before quality testing on resource/setup boundaries, with clean cleanup. The new operator-sized schedule includes the unchanged extra6GiB test cushion and starts SGLang first. See checkpoint-C955/README.md and 2026-10-11-LOCAL-RUNTIME-OPTIONS-CURRENT-STATUS.md. No app build or activation.

## C956: terminal managed and visible acceptance

Managed SGLang and standard Qwen3 8B Rotor/Prism controls pass. Visible SGLang Playground answered a 26,371-token prompt; ordinary chat released the idle route and corrected stale Buun multi-GPU guidance. Normal app/browser shutdown and final native cleanup passed. The first release chat expired because of operator approval delay; one assisted retry completed. Rotor Planar4 two-slot loading fits but its outputs fail, so that profile is not qualified. Source fixes expose deferred-cache peak memory and align explicit UI model-load waits with a finite 30-minute ceiling. Final scoped behavior tests: 17 Python Rotor/DFlash, 40 Python UI authority, 93 JS UI. Only comments/line terminators changed afterward. All eight final source/test files and 93 packet entries are sealed; no whole-app build or activation. See the current-status file for honest model, hardware, autonomy and delivery boundaries. Earlier pending checkpoints below/above are historical, not the current queue.
