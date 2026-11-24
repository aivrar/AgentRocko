# Repairs to the October 25 fourteen-hour self-audit

The **eight confirmed implementation findings are repaired in the main project and installed main app**. This is not a claim that the complete harness, all models, performance, or public-release readiness is fully qualified. The additional qualifications below retain their actual failures.

Original audit: [2026-10-25-LAST-14-HOURS-SELF-AUDIT.md](2026-10-25-LAST-14-HOURS-SELF-AUDIT.md). Evidence: `artifacts/maintenance/audit-repairs-20261026/`. The original failing audit probes/evidence remain unchanged. Permanent regression tests use the real host-injected operator identity and canonical master capsule metadata.

## Issue checklist

| Finding | Repair | Verification |
|---|---|---|
| F1: New-agent master permission mismatch; chat-only local profile advertised as a coordinator | The UI recognizes the canonical master’s implicit authority while retaining ordinary-parent subset/depth checks. Chat-only profiles are labelled honestly. The saved Qwen profile now explicitly includes health, agent read/manage and chat capabilities. | Master/ordinary-parent UI regressions; native profile selection and creation; real Qwen health-tool result; Sol used the same limited coordinator to create an actual worker. Complete delegated arithmetic execution did **not** finish. |
| F2: Rocko and the local operator could not manage each other’s JIT setups | The host supplies its exact master identity to the owner mapping. UI/master share operator ownership; children remain separate. Existing legacy route references survive adoption. | Save/remove/update, legacy-route preservation and unrelated-child denial tests. |
| F3: JIT ready/availability status survived unload or failed-load backoff | Status consults existing backing lifecycle records without health probes or loading. Backoff and changed configurations no longer advertise available slots. | Fleet-parser/backoff tests; native manual unload immediately projected as standby. |
| F4: Warm JIT wrapper discarded qualified prompt counting | Counting capability/delegation survives the wrapper. Reads never cold-load, and an unload racing with counting does not reload. | Warm-counter propagation and cold/unloaded no-load regressions. This does not certify the full 8K chat/tool path. |
| F5: Grok cleanup stopped at inventory limits and held the inference lock during enumeration | Streamed, bounded inventory pages progress during the process lifetime. Enumeration is outside the inference-blocking lock; deletion/log trimming remains idle-only. Flat-session inspection also stops after 65 streamed entries. | Eight Linux filesystem/lock tests, oversized inventory/noise probes, links/auth/recent-session protection, and a synthetic million-entry session refused after 65 entries. |
| F6: Splitting a system-only Codex request produced an invalid empty request | All-system requests retain the original unsplit representation. | Codex system-only and related CLI protocol regressions. |
| F7: A late setup review could save an old name | Reviewed identity includes the name and recipe. Review epochs discard obsolete responses; controls are disabled during actions. | Delayed-review/name-change UI regression. |
| F8: External wrapper dropped independently known model context maximum | Maximum, configured limit and provenance forward through the wrapper. | A configured 32K / independently known 8K delegate remains effectively 8K after wrapping. |

## Additional repairs and diagnostics

- Log-tail reads snapshot one bounded file at a time under the writer lock, then decompress and decode outside it. A slow reader therefore no longer monopolizes log writers while parsing. Same-object and separate-object writer checks pass. Atomic append/fsync behavior, redaction, corruption rejection, record/expansion limits and archive retention remain. Rotation compression itself still uses the writer lock.
- Native CLI requests record instruction and response-schema hashes/sizes, never prompt text. This lets subsequent investigations compare cache inputs without copying private conversations. Diagnostic delivery cannot fail model execution.
- Required-instruction preflight failures include context, output, instruction/tool bytes, optional measured instruction count and available history room. Their canonical failure classification remains stable.
- A broader measured-output increase was tried, failed end-to-end because another stage still used estimates, and was **reverted**. It is not shipped as an optimization or recorded as a pass.

## Verification and installation

**156 unique focused Python cases, eight Linux retention cases and six UI cases passed.** Python case names are deduplicated from `final-regression.xml` and `audit-diagnostics-final.xml`; intermediate failures are retained. The checks cover the modified boundaries, rather than rerunning the entire product matrix.

The visible native WebView was used for UI qualification; no separate Chrome browser was launched. The Computer Use helper’s native pipe was unavailable, including its documented recovery attempt, so tests attached to AR’s existing WebView. Native launches were through the normal Explorer user and independently verified as non-elevated.

Main-app source adoption succeeded. All 9 changed package files were hash-checked in both the installed source and Python package. Final installed source revision: `146251bce5709872bbb6ef3ab75d2a185c19867e6ed2195dbfbea08eca6b0572`.

The rootfs build remains `build-f72a4af2ff8cd9b4c6248ce8704e3c791738b7398e029224332def675f90ba1a`. Release/tester copies, model files and credentials were not changed. No full distro rebuild or commit was performed.

## Qualifications still open

1. **8K full native chat/tool execution is not qualified.** UI loading of Qwen27B with two separate 8K prediction slots on SDK GPU0/RTX3090 succeeded; GPU1/RTX3060 was excluded. All twelve settings matched SDK readback. A fresh single-health-tool agent then failed in 5.4 seconds with `context_budget_exhausted`, canonical reason `message_reply_capacity`, before inference/tools. Its selected answer allowance was 699 tokens. Evidence: `EIGHTK-DIAGNOSIS.json`, `EIGHTK-READY.json`, native screenshots. This is a tool-path admission gap, not a failed model load or a hardware compatibility failure. Aligning projection, tool-selection and final admission’s counting basis remains future work; no guard was relaxed.
2. **Complex local delegation remains unqualified.** Qwen’s real health call passed. Its broader Full-auto delegation request exhausted a 1,071-token answer allowance without tools. The experimental larger allowance then failed a downstream estimate and was reverted. Switching the disposable coordinator to Sol proved worker creation and five successful tool calls, but its sixth model exchange timed out before delegated arithmetic ran. The arithmetic result is not fabricated or marked passed. Creating a worker is not execution of its assignment.
3. **Cold startup remains slow.** These source-adoption starts measured 196.355, 198.956 and 221.444 seconds. Earlier stage evidence identified about 46 seconds in full resource-database integrity checking and about 34 seconds in orchestration restoration (approximately 13.5 seconds operation discovery, 20.1 seconds verified master restoration). Warm import was only about 1.49 seconds. These observations do not establish one sole cause. Integrity, hash-chain and authority checks were preserved. The log-read repair is not a claimed cold-start speedup.
4. **Real multi-tool Codex cache reuse is still poor.** Five completed Sol exchanges reported zero cached input tokens. Their 33,456-byte leading instruction hash stayed identical; two response-schema hashes appeared. Even the first two calls shared the same schema and still reported zero cache, so schema changes cannot be asserted as the sole cause. No speculative schema weakening or sandbox relaxation was made. `CACHE-INPUTS.json` preserves content-free evidence.
5. **Cleanup is bounded retention, not a hard storage quota.** Grok inventory cursors are process-local, reset safely on process restart, and revisit young/oversized protected sessions. The repair removes the old hard inventory refusal; it does not promise durable full-inventory progress across arbitrarily short sessions or delete active/authentication data.

The native 8K agent creation encountered one storage-busy response. The UI retained its exact creation/grant identity; one explicit retry reused the identical request and succeeded, without a second agent. This proves bounded recovery, not elimination of storage contention. UI helper timing/selectors also needed corrections; these are test-setup failures, not counted product passes.

## Final main-app state

- The 8K test model was unloaded through the native UI; no models are left loaded, no active broker leases and no cleanup-required leases remain.
- Four exact temporary agents were archived with history retained. The temporary 8K profile was removed; unrelated profiles/defaults were preserved.
- The useful Qwen27B 2×16K RTX3090 on-demand setup remains saved, with its 600-second idle timeout and corrected explicit profile permissions. Reading its setup does not load it.
- Rocko’s selected model remains **gpt-6.1-sol**. The native app is left open on Rocko’s chat.
- `FINAL-STATE.json` records cleanup and installed hashes. No shadow-auditor mail was read or sent while it was offline.
