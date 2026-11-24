# Harness audit before real app building

September 14, 2026. Codex audited and repaired the harness directly. No real AR
app-building task, live model trial or provider charge was initiated in this audit.
Source349 is installed and accepted over source346, with native197 / guardian171 /
routing2.29.0 / discovery21 unchanged.

## Decision boundary

The next practical milestone is AR doing a small, real **non-harness** app task:
main orchestrator, isolated author candidate, host qualification, independent review,
bounded repair when needed, and a durable return to the main orchestrator. Codex
continues to fix the harness and handles installation. The user requested this
audit first and a discussion before beginning that app task.

This entry milestone does not certify full TQ parity, every provider/model role,
universal unattended coding, native-host self-building, or automatic installation.
The complete program and wider open requirements remain in
[the master overview](../../../HARNESS-MASTER-OVERVIEW.md) and
[the scorecard](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md).

## Defects repaired

| Finding | Evidence and fix |
|---|---|
| A347-01: workflow approval could bypass saved candidate review | The original staged reproduction returned `accepted` despite an absent H4 review. Approved reviewer outputs now require the exact candidate's accepted qualification, qualification hash and saved independent approval. Staged author/validator and combined coding roles are covered. Multiple workflow reviewers can inspect the same canonical candidate review. Ordinary rejection remains available for selective repair. Pending event publication prevents premature acceptance. |
| A347-02: candidate journal writers could overwrite one another | Preparation, qualification, review, baseline and promotion-handoff actions now share the existing nonblocking OS execution lease for the exact candidate. The lease covers read, execution and commit, and is released on exit/crash. Competing same-candidate mutations fail before writing; different candidates remain independent. Reads still use atomic journal snapshots. A real threaded, reopened-authority check preserves baseline evidence and prevents a conflicting review overwrite. |
| A347-03: interrupted result publication could omit its activity event | Each completion saves one pending event with its journal result and original session. An exact retry publishes the idempotent H1 command and acknowledges it without redoing the operation. Tests interrupt before append, after append and during acknowledgement; each recovers one event in the original session without repeating review. Atomic journal replacement now also fsyncs its parent directory on Linux. |
| A348-01: stale combined-role regression adapter | The host completed qualification successfully, then the simulated provider read a retired nested response field. The adapter now reads the existing documented `qualify.accepted` result. Product responses and routing were unchanged; the corrected combined-role test passes. |

The fixes reuse existing file replacement, H1 commands and OS leases. They add no
scheduler, global candidate lock, background polling service, arbitrary retry loop,
provider workaround or model-specific exception. Failed approval claims remain
visible workload failures; they cannot substitute for host evidence.

## Entry audit coverage

| Area | Disposition |
|---|---|
| User task and candidate authority | Explicit task-scoped grants, bounded candidate budget, saved proposal identity and author ownership retained. Stage tests exercise real tool authorization and reject forged validation. |
| Role separation | Separate author and validation capsules plus independent reviewer; plan validation rejects missing/duplicate validation, wrong dependencies and premature review. |
| Candidate isolation and checks | Real contained qualification runs through the H2 broker against sealed candidate source. The author does not change the active repository. Combined and staged lanes both pass. |
| Review acceptance | Host qualification and durable candidate approval are now enforced at workflow acceptance, including exact qualification evidence. |
| Repair and continuation | Selective repair reruns only the affected worker/reviewer subgraph. Duplicate async submission, restart and durable completion pass. An optional task list remains optional. |
| Resource and persistence handling | Same-candidate conflicts fail without overwriting evidence. Saved work and review are not rerun on replay; selected scenarios end with no outstanding resource/process/cleanup claims. |
| Context, tools and provider recovery | Source346 provider/context/routing behavior is unchanged. Prior qualified evidence is reused; this audit makes no new small-model or provider capability claim. |
| Native UI | Verify the installed app reaches Ready, retains working chat, has no captured page errors and has clear resource counters. Source345/346 readiness layout and compatibility-denial evidence is reused. |
| Installation | Codex-controlled installation remains the entry boundary. Source declarations do not finish automatic portable-envelope build, guardian admission, health checks, rollback and resume. A337-01 remains open/partial. |

## Focused verification and retained evidence

28 distinct foundation checks pass: 21 from348 on identical product hashes,
plus7 in349. The348 combined-role fixture failure is retained rather than erased.
No whole provider matrix, UI catalogue sweep or paid model trial was repeated.

- [347 original failing reproduction](../../../artifacts/qa/harness-readiness-20260907/linux-preflight347.txt)
- [348 passing subset and exact hashes](../../../artifacts/qa/harness-readiness-20260907/audit348-passing-subset.json)
- [348 retained qualification logs and fixture diagnosis](../../../artifacts/qa/harness-readiness-20260907/audit348-retained-evidence.json)
- [349 qualification receipt](../../../artifacts/qa/harness-readiness-20260907/linux-preflight349.json)
- [349 passing check output](../../../artifacts/qa/harness-readiness-20260907/linux-preflight349.txt)
- [349 corrected combined-role qualification logs](../../../artifacts/qa/harness-readiness-20260907/audit349-retained-qualification.json)

These are controlled model adapters executing real harness tools and candidate
checks. They establish the tested host behavior; they are not evidence that Grok,
Codex, OpenRouter or a local model will always produce a correct patch.

## Installation acceptance

Source349 installed successfully in 26.862s; all
1180 installed source files and35 native source files verify.
The native app reached Ready 62.487s after launch.
This is an operational launch after installation, not a controlled cold-start benchmark.
Chat is selected, the draft is empty, all four resource/activity/process/cleanup
counters are zero, and no page errors were captured. The native screenshot was
inspected. No AR app task has been started.

- [Installation receipt](../../../artifacts/qa/harness-readiness-20260907/install-preflight349.json)
- [Native acceptance receipt](../../../artifacts/qa/harness-readiness-20260907/native349-acceptance.json)
- [Native Chat screenshot](../../../artifacts/qa/harness-readiness-20260907/native349-chat.png)

## What remains after this audit

The broader scorecard still includes full donor-record reconciliation, additional
specialist profiles, semantic memory, reference-safe storage reclamation, general
project/browser/tool breadth, startup variability and the complete automatic
installation boundary. These remain visible development work, not silently closed
requirements. No new percentage or unconditional 10/10 claim replaces the evidence.

With installation accepted, the recommendation is to discuss the first
small, reviewed app task and then begin that controlled phase. Codex owns any harness
repairs exposed by real use; AR owns the selected non-harness implementation work.
