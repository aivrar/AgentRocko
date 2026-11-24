# Master-session and local-context follow-up — October 26

**The confirmed audit repairs and this follow-up repair/qualification pass are complete in the main app.** The eight original findings are repaired; measured-context admission, sparse-read locking, contention diagnostics and the identified cold agent-creation blocker were also repaired. Native narrow local tool use and reviewed mixed-model delegation passed. Complete local coordination, universal cache reuse, fast cold starts and a perfect harness rating are not claimed.

Original audit and first repair receipt: [fourteen-hour audit](2026-10-25-LAST-14-HOURS-SELF-AUDIT.md), [eight repairs](2026-10-26-SELF-AUDIT-REPAIRS.md).

## Scope and preservation

All changes target the main project and installed main AR. No release/tester copy, Linux image, model file or credential was rebuilt, replaced or downloaded. Normal source adoption was used. Native launches ran under the normal Explorer user, verified by launch receipts; UI tests attached to the existing AR WebView, without launching Chrome or another browser window. The offline shadow auditor was not contacted and no subagents were used.

The eight earlier fixes cover master/profile permissions, JIT ownership and availability, qualified counter forwarding, bounded Grok retention, system-only Codex requests, stale setup reviews, and context-maximum/provenance propagation. This follow-up retains the earlier failures as historical evidence rather than rewriting them as passes.

## Qualified token counting through the complete tool path

The previous 8K failure came from inconsistent admission: one layer could measure the real local template while a later layer rejected its byte estimate. New qualified local runs use one explicit per-turn counted-budget object through projection, required schema reservation, tool selection, evidence rollover and final admission. It memoizes complete encoded requests within a bounded turn and retains transport byte limits, framing and output reserves, cancellation, route/context identity checks and provider admission. Counting cannot load a cold JIT route.

The choice is saved in the existing context policy. Old runs without it keep their historical decisions. Completed replay neither re-executes tools nor requires an online counter. Unavailable counts retain the conservative estimate; invalid counts and real overflow are rejected. Remote/CLI routes retain their existing behavior.

Native result: Qwen27B loaded with **two 8K predictions**, separate KV caches and the requested RTX3090 configuration. All twelve settings were confirmed. A fresh narrow agent made exactly one real `system.health` call and answered from its result in **25.2 seconds**. The two model requests measured **5,533** and **6,153** prompt tokens, each with a **695-token** reply reserve inside 8,192 tokens. No instructions, schemas or permissions were weakened to obtain this pass.

Evidence: `artifacts/maintenance/small-context-admission-20261026/`, including `EIGHTK-READY.json`, `EIGHTK-CHAT-STATUS-*.json`, `NATIVE-EVENTS-*.json` and `INSTALLED-SOURCE.json`. Its final guard group passed **49 tests**.

One pre-existing replay fixture incorrectly assumed the host status note was always merged into the first system message. Its same failure was reproduced using the frozen pre-change modules. The test now handles the saved tail-status placement while retaining its effect-once, approval-wait and replay assertions. Baseline and repaired results are retained in that packet.

## Actual reviewed delegation and model switching

A temporary coordinator created real child identities. My first test incorrectly assigned the same model to author and reviewer. AR rejected that plan as `reviewer_not_independent`; the response explicitly said no workflow had run. This was a test setup error, not a passing review.

With a different reviewer configured, Sol created the new reviewer but its next native exchange reached its five-minute timeout. No identical request was resubmitted. The same AR agent was switched in the native UI to **Grok4.7, High reasoning**, preserving its accepted history and already created children.

Grok continued that session and executed a reviewed workflow using:

- Worker: **gpt-6.1-sol**, `operation.reasoning.worker`.
- Independent reviewer: **openai/gpt-oss-120b on Groq**, `operation.repository-analysis.reviewer`.
- One round, no repair allowance, two-worker concurrency ceiling and a 180-second workflow deadline.

Saved worker output was **391**, with the derivation `17 × 20 + 17 × 3 = 340 + 51`. The saved structured independent review was **approved**, with no blocking findings. The workflow status was **accepted**, resource status **clear**, and completion delivery **delivered**, confirmed from the service and both complete output pages rather than relying on the chat claim.

This qualifies that bounded path, including continuation after a failed CLI exchange and switching models within the same canonical AR conversation. It is not a general coding benchmark or proof that every provider, large workflow or model combination succeeds. Grok also made some unsuccessful discovery reads before correcting course; those calls remain in the evidence.

Evidence: `WORKFLOW-RESULT.json`, `WORKFLOW-OUTPUTS.json`, `DELEGATION-GROK-SELECTION.json`, saved native events and screenshots in the small-context packet. Six temporary agents were archived, their history retained, two temporary profiles removed, and the model had been released before cleanup. The user's saved Qwen setup/profile and Rocko's Sol selection were preserved.

## Local coordination limit retained honestly

The user's saved **Qwen27B, two16K slots, RTX3090** JIT setup was exercised again. Creating its agent did not load it; its first real chat request did, and returned `READY` in **36.3 seconds**. Warm status/counting then followed the exact instance.

A complete reviewed-workflow request was admitted using measured counts. Its first model request measured **9,135** prompt tokens with a **4,096-token** reply reserve. After two discovery calls, the next prompt measured **13,326** tokens and AR reduced the reply reserve to **2,546** to remain within16K. The model then reached its output limit after about95 seconds. No worker or workflow was created by those two catalog reads.

This proves corrected admission and bounded failure, **not dependable complete local coordination**. The trial was not repeatedly retried or given fabricated effects. Per-model reasoning controls and narrower discovery are candidates for a separate qualification; unverified Qwen/LM Studio settings were not silently injected. LM Studio's official changelog documents reasoning controls and model-specific capability reporting, which require qualification for the exact loaded model and adapter. [LM Studio changelog](https://lmstudio.ai/changelog/lmstudio).

Evidence: `artifacts/maintenance/sparse-event-reads-20261026/LOCAL-*.json` and `NATIVE-EVENTS-*.json`. The exact JIT instance was unloaded through the UI and the single temporary agent archived.

## Read/write contention and safe diagnostics

Sparse history lookups still decoded and hashed captured payloads under a SQLite read transaction. They now capture their selected rows, predecessor hashes and stream head in one snapshot, commit that read transaction, and then decode/verify outside it. Correlation, batch IDs, exact ID/hash and event-type reads retain all row bounds and chain/head checks. Predecessor lookups are batched.

The original contention test showed a blocked writer. After repair, all five sparse read forms permit a concurrent append during deliberately slow decoding while returning the correct earlier snapshot. Missing/changed predecessors and a changed stream head are rejected. **83 unique Windows tests** passed across the core/archive/checkpoint groups, plus **eight Linux checks** using the installed Python3.14 interpreter and temporary Linux files. The Linux pytest runner was absent; it was not installed or misreported as passing. The standalone Linux qualification used the standard library.

Cold first agent creation nevertheless still produced `storage_busy`. The UI preserved its original request, and one exact recovery succeeded without a duplicate identity. Thus sparse decoding was a real blocking defect but is not established as the sole cause of this native failure.

Expected service-error translation also discarded the internal cause of that409, leaving no location in the operation log. A typed internal diagnostic cause now survives translation; the public response remains the same safe409. Existing bounded diagnostic formatting omits messages, SQL, payloads and locals. The invoke/stream regressions and application-service suite passed **56 tests**.

The next native cold trial captured its actual traceback: `create_conversation → _ensure_session → append_command → COMMIT`. This identifies the blocked harness-database writer. Bounded peer-thread diagnostics then captured the reader: `session_routing_policy_status → read_stream → fetchmany`, while other callers waited on the pending writer. These diagnostics contain locations only, with at most16 peers and8 frames per peer, and clear their transient frame references.

Evidence: `artifacts/maintenance/storage-busy-diagnostics-20261026/` and `storage-reader-diagnosis-20261026/`. Their failed first creations and exact recoveries remain recorded.

The resulting repair in `policy-status-read-locks-20261026/` reuses the existing history-prefix proof owner. Cold policy status verifies the entire source in pages, selects only the latest system and routing policy at that captured source boundary, and checks those exact events against the proof. It does not restore checkpoint artifacts, project conversational context or consume the pin-selection budget just to show status. Current policies avoid one long session read transaction. Changed policies still take the complete existing blocker path; explicit rebind guards are unchanged. **24 policy/status checks and25 history/continuity regressions passed** before installed adoption.

After adoption, the first native creation following a cold normal-user restart returned **HTTP200 in11.955 seconds, without any retry**. The preceding diagnostic run had returned409 after18.364 seconds; another earlier measured failure took21.719 seconds. This is one measured cold native pass, backed by the deterministic lock/concurrency regression. It repairs the identified reader/writer conflict; it does not prove that every possible storage-contention case is eliminated or that12 seconds is an ideal creation time.

A second pre-existing fixture failure was independently reproduced against explicitly imported frozen modules: its old route resolver lacked `configured_model_routes`. That instruction-CAS test now supplies an empty catalog for its fixed-default fixture, while retaining its branch, revision, replay and no-model-call assertions. No production resolver or authority check was relaxed.

## Performance limits

Source-adoption cold starts in this continuation measured **198.249,207.952,207.021,206.761 and199.449 seconds**. These are observations on this machine/storage, not improvements. Earlier stage measurements located substantial time in full resource-database integrity checking and verified orchestration restoration. Integrity and authority checks remain intact.

The native CLI cache trace still does not establish reliable reuse. Stable AR instruction hashes do not prove the provider's entire rendered prefix is identical. Current upstream Codex derives default affinity from session metadata, while AR intentionally uses fresh ephemeral exchanges; that is a plausible additional constraint, not proof of the installed wire behavior or sole cause. No session spoofing, stale-session replay, weakened schema or unsupported flag was introduced. See `small-context-admission-20261026/CACHE-ASSESSMENT.md` and the [official Codex client](https://github.com/openai/codex/blob/main/codex-rs/core/src/client.rs).

## Completed checklist and remaining qualifications

- [x] Repair and install all eight original source-confirmed audit findings.
- [x] Align qualified small-context counting through complete mediated tool turns; qualify native two8K slots and a real health tool result.
- [x] Preserve old saved policies and effect-once replay; retain conservative fallback, actual overflow rejection and all host authority checks.
- [x] Demonstrate canonical-history continuation across a failed Sol exchange and a native switch to Grok4.7 High; verify actual worker execution, independent review and automatic result delivery.
- [x] Move sparse payload decoding/hashing outside read locks without dropping chain/head checks; qualify concurrent writes on Windows and Linux.
- [x] Preserve safe409 diagnostics and identify the native cold commit blocker using bounded message-free thread locations.
- [x] Repair routine policy status to use existing full-prefix paged verification; retain changed-policy blockers and explicit rebind guards; verify first cold native creation succeeds without a retry.
- [x] Verify all15 final changed source files in both installed source and package; archive only owned QA agents, release only owned model instances, preserve the user's preset/profile/history, and leave Rocko open on Sol with zero models/leases.

Remaining limits are explicit qualifications, not passing claims:

- Complete local Qwen coordination at the selected two16K configuration remains unqualified after one measured output-limit failure. Its narrow local tool path passed. Any further trial should change a qualified context/discovery/reasoning condition, rather than repeat that unchanged failure.
- Cold start remains about3.3–3.5 minutes on this installation/storage. The repaired lock does not remove integrity checks or the physical storage cost. First cold creation still took about12 seconds in the passing sample.
- Reliable cross-exchange native CLI prefix caching is not established; changing native session transport requires a separate supported integration, not a guessed flag or stale-history resume.
- The bounded retention repair does not promise a hard disk quota or a durable cleanup cursor across arbitrarily short process lifetimes.

## Final receipt

`artifacts/maintenance/policy-status-read-locks-20261026/FINAL-STATE.json` records the final native cleanup and15-file verification. Installed source revision: `84b0541d34c8581966518f18fe76896779f15082dca9f266121aca4bb0cd185e`. The rootfs build identity remains `build-f72a4af2ff8cd9b4c6248ce8704e3c791738b7398e029224332def675f90ba1a`.

Test groups overlap across phases and are not summed into an inflated grand total. Original/intermediate failures and setup corrections remain in their packets; only the named final receipts are passes. This includes correcting the same-model reviewer setup, UI hydration/label assumptions, a streaming test fixture mode, and two stale legacy test fixtures. No unrelated source work was reverted or committed.
