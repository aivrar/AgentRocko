# C887: native launch cleanup and C886 qualification boundary

The conditional unbound-child cleanup defect reported by the shadow auditor is fixed in source. This is a focused follow-up to the completed C886 Qwen7B experiment, not another model run or a delivery of the candidate backend.

## What changed

- Before launching a native child, the shared runner records a `native_process_launch` resource activity. It retires that guard once an exact process binding takes over, or after a failed launch/confirmed child exit.
- Forced termination now waits for the child after KILL. Windows taskkill itself is time-bounded. The exception path attempts termination and confirms exit with the exact Popen object; any unresolved cleanup retains the resource reservation.
- An active launch guard also prevents releasing the cold-load phase. An outer caller cannot treat an empty process-binding list as proof that an unbound child stopped.
- Recovery recognizes an already-stopped guard belonging to the exact lease owner. Active guards, uncertain children and unrelated activities remain conservative holds. No permissions or model-tool definitions change.
- The closed activity-kind contract includes the new kind, and the normal execution event test includes its lifecycle.

The extra guard adds two small broker writes per successful native launch. A parent crash in the short unbound gap can deliberately leave a cleanup-required reservation; it is not automatically inferred safe or released by a timer. Matching resource-contract code must accompany delivery of this change; older readers do not know the new activity kind. Existing stored records are not rewritten.

## Verification and self-audit

Evidence: `artifacts/maintenance/creative-native-launch-cleanup-20261010/manifest.json` and its `verification.json` give exact test results, originals, final source fingerprints and the unchanged-line check.

The real-broker fake-child regressions cover normal, pre-admitted and borrowed ownership; identity-observation failure; confirmed and unconfirmed stop; expiry; caller attempts to release a held phase; failed Popen; and stopped-versus-active guards during request recovery. A POSIX escalation test requires waiting after KILL. The new activity round-trips through the published contract. Existing native execution, resource accounting, cold-load admission, schema and Linux recovery cases are included in the recorded runs.

Before-fix failures are retained. Initial test setup mistakes are also retained: a new assertion used a nonexistent activity-query filter, Linux-only fixtures were selected on Windows, and the temporary Linux runner initially omitted pytest's `py.py` shim. A byte-preserving edit assertion rejected the mixed-ending broker region, so one phase test run still used the preceding source and correctly failed. These were corrected; none is described as a product regression. The final affected tests run on final source bytes. No broad suite, model generation or app build was repeated.

Linux used the existing pure-Python test-runner files in a temporary directory, removed on exit; no package download, install, virtual environment or shared Python modification. Windows pytest temporary folders are retained and named in the verification record. Previously denied C884 cleanup was not retried by another route.

Self-audit checked the prelaunch, bound-child, unbound-child, exception, borrowed-owner and expiry paths together. The cold-phase refusal was added after reproducing the outer-caller gap; it uses the same transaction and exact lease ownership as phase release. A failed termination helper remains an uncertainty hold rather than a claim of completed cleanup.

## C886 measurement clarification (sealed evidence unchanged)

Read [the full Qwen7B qualification](2026-10-10-CREATIVE-QWEN7B-FULL-QUALIFICATION.md). Its one native experiment succeeded and its sealed evidence is unchanged.

- The 900-second figure is a native execution allowance, not a universal whole-test deadline. Actual measured parent elapsed time was 133.662 seconds, including that experiment's preparation and cleanup.
- The 16.544-second text and 6.408-second image intervals include generation and CPU batch decoding, not separately measured first-token latency or steady decoding throughput.
- Peak Torch memory covers model loading plus both generations. Reserved memory includes allocated memory; do not add them. Sampled RSS cancellation is not a hard physical-RAM allocator cap.
- The process was cold, but recently downloaded weight files could have been cached. No cold-disk or broad model-quality benchmark is claimed.

The shadow letter `for_main_coder_20261010_023351.md` and its full linked report were read, fingerprinted and archived unchanged. The audit's eager-dequantization observation is correct; no speculative speed ceiling is inferred, and no successful model experiment was repeated for it.

## What remains for this backend

C885/C886 established that the exact adapted GPTQModel 4.2.5 / Optimum 2.0.0 combination works with the installed shared Python/Torch/Transformers stack for this selected eager-Torch Thinker path. The C886 `dependency-delivery-proposal.json` lists the five exact patches and dependency edges.

The remaining delivery is concrete: package that adapted dependency with provenance and deliberate dependency constraints, deliver it to shared Python without replacing unrelated dependencies, bind the existing UI-downloaded weights through the normal Omni package path, then perform one normal UI load/infer/stop check. No full AR distro rebuild is needed for that dependency-only step, but no package build/install/activation permission is inferred here. No second weight download is needed.

This does not close the six optional mode gates, the user-deferred Moshi scope, installed/native-host acceptance, other operating systems, or general audio/multimodal quality. The main creative checklist retains those distinctions.
