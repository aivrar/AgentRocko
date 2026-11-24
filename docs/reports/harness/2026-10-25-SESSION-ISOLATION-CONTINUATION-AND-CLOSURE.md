# Session isolation and governed collaboration — continuation and closure

2026-10-25. Main Agent Rocko project and installed native app. The user correctly challenged the earlier completion claim: the first packet finished boundary repairs, but did not demonstrate independent concurrent background sessions or automatic capacity recovery. This continuation completes that missing qualification and repairs the additional issues found along the way.

## Original discussion and first repair slice

- [Saved questions, answers and decisions](2026-10-25-SESSION-ISOLATION-DISCUSSION-AND-DECISIONS.md)
- [Initial implementation and bounded qualification](2026-10-25-SESSION-ISOLATION-IMPLEMENTATION-AND-QUALIFICATION.md)
- Initial evidence: `artifacts/maintenance/session-isolation-20261025/`. Preserve its failed attempts, operator assistance and explicit lack of concurrent GPU inference; this continuation supplies new evidence rather than rewriting that history.
- Continuation evidence: `artifacts/maintenance/session-isolation-continuation-20261025/`.

## What is now implemented

Independent coordinators keep separate conversations, memory, default working directories and account permissions. Workers/reviewers may share an explicitly assigned project. An independent coding coordinator can use its own `fork_experiment` or `new_project`, with existing file scopes, compare-and-swap writes, immutable result handoff and independent review. A fresh nested coordinator does not silently inherit parent files. Expensive model servers and resource scheduling stay shared.

This continuation changes five product files:

| File | Result |
| --- | --- |
| `workflow_wait_yield.py` | Repeated unchanged workflow observations recognize both current object arguments and retained JSON-text arguments. Mixed envelopes are rejected. The existing truthful background-wait result and exact replay work with today's tool inputs. |
| `workspace_experiment_application_services.py` | A creator can find/recover its own prepared, unbound copy receipt. This gives no file, comparison or command access. After binding, live owner permissions take precedence over original authorship. |
| `task_message_permissions.py` | Task-local automatic messages require the real calling coordinator, same-task reserved identities, an eligible recipient and an exact live `send_messages` grant. Message content never grants authority. |
| `task_execution_authorization.py` | Prospective policy56 permits those internal messages within the original finite Full auto effect budget, task lineage, expiry and revocation checks. Policy55 and older retain their previous approval behavior. External-account sends, host control and unrelated agents do not gain approval. No visibility or tool grant is created by this helper. |
| `session_isolation.py` | Agent context explains background workflow scheduling, automatic resource waits, separate coding copies, intentional project sharing and evidence-only message content. It retains the explicit distinction between mediated/private views and whole-process isolation. |

The previous slice's private-root validation, workspace read boundary, sender-spoofing rejection, short graph mutation contention repair and truthful isolation UI remain installed. Existing capability, account, file-write and command-execution authorities remain in force.

## Why the earlier concurrency attempts were misleading

The direct Chat tests filled the scalar interactive partition. That partition is a hard reserve; global spare RAM/CPU did not make a second foreground Chat admissible. Provider-slot accounting already charged the actual selected provider and did not need repair. No reserve or hardware guard was increased to pass this operation.

The earlier local-worker refusal had a different exact reason: `host_pressure_sampling: another resource check is in progress; retry shortly`. The legacy operation test needed an operator resume. The background workflow runtime already supports automatic waiting/retry; this continuation tests that path instead of adding another scheduler.

`ADMISSION-DIAGNOSIS.json` uses the actual interactive partition, not total resources minus recovery. `LOCAL-WORKER-ADMISSION.json` records the separate sampling refusal. A controlled real-runtime integration test injects one such refusal, proves two independent owners' worker executions overlap, then verifies both reviewed completions with one initial submission apiece and no manual resume.

## Native app qualification

Tests drove the existing native WebView on10190/CDP9229. No additional browser or app instance was launched. Native preparation was operator-assisted: the test driver explicitly created the six agents and workflow specifications, submitted each workflow once, and inspected saved results. This is not evidence that a model autonomously designed the entire test team from a single natural-language prompt.

| Session | Coordinator / reviewer | Shared local worker |
| --- | --- | --- |
| Background Alpha | Grok4.7, High | Stock CUDA llama.cpp, existing Qwen3-8B Q4_K_M |
| Background Beta | GPT6.1Sol | Same model process and weights |

The engine had two slots,8192 context each (16384 total), on one selected GPU. The existing small model was used for a mechanism test, not as a recommendation for difficult coding. No model download or engine installation occurred.

- Both initial arithmetic workflows reached `accepted`, in one round, with independently approved review records.
- Both completions automatically resumed and delivered into their own coordinator conversations. Beta's delivery was deferred twice and then completed without an operator resume. Their delivery records say `delivered`.
- The first worker tasks took less than a second and were serialized by admission timing. They are not counted as concurrent GPU inference.
- A second synthetic pair provided enough work to measure shared-engine concurrency. Engine slot0/task35 and slot1/task280 overlapped for **8.599494 seconds**, measured from `launch_slot_` to `release` timestamps. This demonstrates simultaneous active inference slots/continuous batching, not a claim about overlapping individual CUDA kernels or maximum throughput.
- Both synthetic outputs contained all50 numbered lines and their own marker; neither contained its peer's marker. The saved assignments also excluded the peer marker.
- Both synthetic workflows were accepted in one round. **Quality limitation:** Alpha shortened the repeated sentence to its marker while preserving numbering. Its reviewer approved the narrower numbered-marker criteria. These synthetic outcomes qualify overlap and context separation; they do not establish complete natural-language instruction compliance or general model quality.
- Cancellation of a future-start workflow reached `cancelled`, with zero inference rounds and clear resources. The first cancellation fixture was rejected before creation because it omitted the required reviewer; the corrected two-node fixture passed.
- All four raw output hashes were verified. Current reviewer citations reference host-observation bundles that bind the exact raw output hash plus saved host facts. All four cited bundle hashes were recomputed and their raw-output bindings checked. Comparing those citations directly to raw text hashes would be the wrong check.

Evidence: `NATIVE-EVIDENCE.json`, `REVIEW-HOST-SNAPSHOTS.json`, `ENGINE.log`, `ENGINE-CONCURRENCY.json`, `CANCELLATION.json` and screenshots in the continuation packet.

## Tests, adoption and failures retained

The latest receipts cover **120 distinct targeted passing cases** after deduplicating reruns: waiting/replay, task authorization, prospective message approval, sender and visibility boundaries, staged-copy recovery, bound-owner transitions, workspace ownership, file scopes, stale writes, artifact handoff and concurrent background admission. `authorities.xml`, `collaboration.xml` and the focused final receipts retain the details. Earlier fixture failures are preserved; the corrected transient test supersedes its failed injection assertion. This is a targeted qualification, not a new whole-product test-suite claim.

One native source adoption exceeded the300-second health boundary and rolled back safely. An overly broad archive search from this operation was still running against the portable drive and was stopped; it may have contributed disk contention. The previous version recovered. The next launch correctly refused to automatically retry the identical failed source fingerprint. The final package, including the separately tested scheduling guidance, adopted normally in **198.067 seconds**. Final revision:

`8b88fbfe5bce8dfa11d1cb21f52d8110ddca4663dc3c6ccc765e37b89352825f`

`INSTALLED.json` verifies all five changed modules in both installed source and site-packages. `INSTALLED-BEFORE-ROLLBACK.json` is deliberately separate and is not proof of the final installed version. No rootfs, full application, release or tester build was performed. The normal-user launches reused operator-attached existing model storage; they do not prove a fresh launch without Windows permission prompts.

Legacy waiting-test fixtures initially used the current routing policy with old tool envelopes; they were updated to exercise the current catalog, with explicit compatibility checks for both retained input formats. The new concurrency fixture initially used a single-workflow review expectation and then the wrong admission-kind filter. These were driver/setup errors, not counted as product failures or passes. Final evidence verification also corrected an invalid raw-hash versus host-bundle comparison and an attempt to obtain full review context from the intentionally minimal assignment endpoint.

## Final state and practical limits

The owned model instance is stopped, unpublished and released, with no surviving contained model process. Only the six receipt-backed test agents were archived; their history remains available. Thirteen exact disposable test-state directories outside source were removed, freeing119,713,514 logical file bytes;123 links were unlinked without traversing their targets. Source files, models and unrelated state were preserved. The native app remains open on Rocko's Chat, with zero active resource leases, zero cleanup-required records and zero ready private test workers.

The full parent checklist is complete at the intended shared-infrastructure/mediated-boundary scope. These limits remain explicit:

- Foreground Chat admission can serialize calls. Concurrent delegated work should use background workflows. This operation does not add a second foreground-chat queue or inflate its reserve.
- Private directories and logical sessions are not a complete OS security boundary. Executed project commands use the existing offline Linux sandbox. The previous packet's nine real-kernel checks remain applicable; this continuation did not alter that runner.
- Native Codex/Grok/Claude execution retains its provider-specific restrictions. Those restrictions are not a qualification of a hostile provider CLI as fully filesystem-isolated. Optional per-agent containers/VMs and remote/dedicated whole-agent profiles are not implemented; unsupported profile requests fail explicitly rather than silently promising isolation.
- Two native independent coordinators and a two-slot shared engine were qualified. Large swarms, arbitrary provider combinations and maximum hardware concurrency were not newly certified.
- Models can still make mistakes, and reviewers can approve an insufficiently specific criterion. Exact host evidence and deterministic checks support review; logical isolation does not make model judgments infallible.

The shadow auditor remained offline. No mailbox was read or written and no sub-agents were spawned. The operation is closed with these boundaries and evidence, rather than a whole-product or perfect-security rating.
