Agent Rocko: terminal baseline finalization recovery, 2026-09-12

This slice implements the two remaining baseline finalization fixes together:
BASELINE-EVENT-WINDOW-01 and BASELINE-CLEANUP-TERMINAL-01. They use the existing
baseline action and candidate execution lock; neither path dispatches native work.

New baseline records retain the original completion-event session. The terminal
journal records that event acknowledgement is pending before publishing the event.
The existing H1 command ID and payload identity make publication idempotent. Only
after successful publication does the journal acknowledge it. Retrying after a
failure before publication, after publication, or before acknowledgement therefore
produces one event in the original session, even if the service instance changes.
The original result, completion time and native evidence remain unchanged.

Directory cleanup failures are recorded explicitly as cleanup_pending. The owned
directory's device/inode identity is saved before comparison work begins. A later
baseline call can retry cleanup under the original execution lock after checking
the candidate identity, directory identity and applicable resource/process evidence.
It can recover partial deletion or deletion followed by a lost acknowledgement.
An already terminal task can retry in the same service: the exact candidate lock
proves the original baseline call is no longer executing, while live child/resource
checks remain mandatory. Running/interrupted baselines retain their producer-exit
requirement. Cleanup cannot upgrade a historical failure into a successful comparison.

Replaced directories, symlinks, missing directory identity, live resources, unknown
process launch outcomes, cancelled requests and conflicting event identities remain
blocked. Old terminal records without the original event-session evidence are not
silently reassigned to the current session. Old failed records with leftover directories
but insufficient ownership evidence remain inspection cases. The installation does
not scan or rewrite all historical baselines; recovery occurs on an authorized repeat
baseline action. Already completed legacy reads remain unchanged.

Only two product modules changed: self_build_baseline.py and the private event-emission
helper in production_self_build.py, which now accepts an explicit saved session while
retaining its existing default for all other callers. The finalization metadata reuses
the existing durable journal. No model/tool schema, routing, admission limit, retry loop,
background worker, timer, UI production code or new recovery framework was added.

Qualification passed 51 focused checks in 22.45s pytest / 22.784s wrapper, with no
remaining test threads. Thirteen new finalization cases cover event publication and
acknowledgement failures, original-session preservation, duplicate suppression, event
conflict refusal, ordinary cleanup failure, partial deletion, missing acknowledgement,
directory replacement, live resources, cancellation and ownership locks. Two new cases
exit a real subprocess before/after event publication following the production baseline
sandbox. Another uses a real baseline whose directory cleanup fails, then recovers it
in the same service. Existing interruption/baseline and tool-boundary checks also passed.

The initial source160 run passed two cases before an acknowledgement-failure fixture
incorrectly assumed its flag existed in the initial journal. The fixture was corrected;
source161 passed all 51 checks. Product bytes are identical160-to161. No source160
installation or unrelated UI/model rerun was performed.

Source161/native141/guardian112 is installed and accepted. Normal native shutdown
returned HTTP200; exact native processes exited and the AR distro stopped. One
installation took38.571s; installer and installed verification both returned0.
Manifest: `880ba0be9c8dcbd00997f7d3c9318cd9949ffd10d003db3a8e3e6a4b7b109ab7`.
Launcher2272 started at `2026-09-12T13:24:12.7090556Z`. Native/guardian executable
identities and routing2.13.0/discovery7 remain unchanged.

Native acceptance observed Ready157.393s/full182.115s from observer start, no page
errors and all four tracked resource counts zero. Chat was restored with an empty
draft and its screenshot inspected. These observer-relative timings do not establish
a startup improvement. The existing UI presentation backlog remains separate.

One installed replay-only baseline plus review-summary call took3.748s. It reused
main41's exact stored baseline except replayed=true: unchanged completion times,
native receipt/log hash,7 tests/2 assertion failures/0 errors or skips. Qualification
and independent review remained unchanged; all four resource counts stayed zero.
No baseline execution, qualification, review or model call was repeated.

Time scope: started13:08:28 UTC; qualification, installation, native screenshot and
saved-result replay verified by13:28:00 UTC (about19.5minutes), before final documentation.
One installation; no new model calls, local-model loads or OpenRouter spending.

These two finalization defects are addressed for records containing the required
evidence. The legacy missing-evidence and unbound-launch limits remain explicit.
Broader interpreter-crash, nested/CLI interruption, long-session/context/archive,
large-state, startup/read latency and representative unattended lifecycle acceptance
remain in the readiness scorecard. This does not establish universal crash recovery
or a 10/10 unattended harness. Retained engineering ratings remain about8/10 capability
and7/10 dependable general unattended operation.

Evidence:

- [Final focused qualification](../../../artifacts/qa/harness-readiness-20260907/linux-preflight161.json)
- [Test results](../../../artifacts/qa/harness-readiness-20260907/linux-preflight161.txt)
- [Frozen source identity](../../../artifacts/qa/harness-readiness-20260907/candidate-source-161.json)
- [Normal native/distro shutdown](../../../artifacts/qa/harness-readiness-20260907/native159-stop-confirmed161.json)
- [Installation verification](../../../artifacts/qa/harness-readiness-20260907/install-preflight161.json)
- [Native acceptance](../../../artifacts/qa/harness-readiness-20260907/native161-acceptance.json)
- [Native app screenshot](../../../artifacts/qa/harness-readiness-20260907/native161-chat.png)
- [Installed baseline replay](../../../artifacts/qa/harness-readiness-20260907/native161-main41-baseline-replay-result.json)
- [Readiness scorecard](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md)
