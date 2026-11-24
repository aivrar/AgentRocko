Agent Rocko: active CLI interruption recovery, 2026-09-12

This bounded slice fixes recovery of resource reservations after a CLI worker or
reviewer is interrupted. Codex repaired the harness directly. Tests use real local
Python child processes through AR's CLI runner and workflow authorities; they do
not invoke Codex, Grok, OpenRouter or local model inference.

The initial source162 reproducer passed both ordinary cancellation cases, then
failed after a worker process crash: the CLI had exited but its H2 reservation
remained active. Direct CLI execution had a process binding without the provider
activity that the existing recovery method required. Source163 fixed that boundary
for both worker and reviewer roles.

Recovery now records the dedicated POSIX session/group identity in the existing
process-binding JSON. Admission checks that the exact child owns that session and
group. The optional field preserves old serialized records without a database
migration; old records are not assigned invented ownership. Both direct CLI calls
and CLI calls inside the mediated tool loop record this evidence. Windows .exe
interop routes cannot claim that their Linux shim contains Windows descendants.

Under the original operation H1 lock, recovery verifies the exact H2 receipt,
request/workload/capsule identity, recorded child incarnation and empty process
group. Endpoint activities additionally require their recorded local owner to have
exited. A live or unreadable child/group, foreign fence, unbound launch or child
record without group evidence refuses recovery. The group probe sends signal 0;
it does not terminate or adopt processes. Startup missing-process reconciliation
also retains a recorded group whose leader has exited but whose descendants remain.

Once proven clear, recovery stops the exact bindings and releases local capacity.
Provider quota reservations remain charged when the outcome is unknown. Failure
after the process-stop write or before the release can retry with the same proof.
Group evidence survives terminal process records and cannot be changed by rebinding.

A second gap appeared when the first restart observed a surviving CLI and marked
the workflow blocked. Repeating that terminal workflow previously returned before
reconciling its resources. The controller now retries only resource cleanup under
the driver and operation locks. It preserves the original blocked journal, reason,
outputs and unknown outcome; it never executes pending dependants or retries the
model. Explicit cancellation after a crash similarly waits for proven H2 cleanup
before acknowledging cancellation.

The existing Verify cleanup action uses this same resource-only recovery for a
blocked workflow. Its job/driver/operation locks, descendant checks, admission
checks and durable acknowledgement remain required. It records whether capacity
was recovered and the exact recovered lease IDs. This intentionally extends the
source157 behavior, which only verified already-released resources. Unfinished
outcomes in a blocked workflow are retained as such; cleanup is not task success.

Qualification evidence covers 130 distinct test identifiers across source164,
165 and166, with unchanged passes retained. Those batches passed93,45 and66 cases
in159.871s,113.171s and58.892s respectively; no test threads remained. Source166 is
the final qualified bundle. Tests include both roles, cancellation and restart,
five real hard-exit scenarios, a surviving tool subprocess after leader exit,
blocked-runtime recovery, held H1 locks, changed fences, lost cleanup acknowledgements,
legacy/wire compatibility, existing endpoint recovery/quota protection, ordinary
worker/reviewer execution, nested cancellation and durable single completion events.
Exclusive dispatch files detect repeated execution across process restarts.

Product changes are limited to eight existing Python modules and the optional
process-binding contract field. No new daemon, polling loop, process killer,
model retry, routing policy, admission budget or production UI code was added.
The source manifest was checked against all changed workspace bytes before install:
`943482e336f1c786310062a569fb3ca03d45a8c8c5afc157982f7b0fb1230f38`.

Source166/native141/guardian112 is installed and accepted. Source161 was shut down
normally through its native UI (HTTP200), with an empty draft and all four tracked
resource counts zero. Its exact native processes exited and the AR distro stopped.
The single installation took38.272s; installer and installed-runtime verification
returned0. Launcher26260 started at2026-09-12T15:17:06.0594091Z. Routing2.13.0/discovery7
and native/guardian executable identities are unchanged.

Native acceptance observed Ready125.687s/full154.754s from observer start, no page
errors and all four tracked resource counts zero. Chat rocko was restored with an
empty draft and its screenshot inspected. This was a startup acceptance check,
not a new UI interaction campaign or evidence of a startup performance fix. The
historical main41 transcript was left unchanged; its reviewed repair remains
integrated since154. No baseline/model/workflow task was replayed in the live app.

The slice began14:57:36 UTC and native acceptance/screenshot inspection completed
by15:20:23 UTC (about23minutes), before final documentation. No model calls, local
loads or OpenRouter spend were added. No install, test helper or model operation
remains pending. The app is open and Ready.

Remaining limits are explicit. This patch does not automatically stop a surviving
CLI after interpreter death, prove cleanup of descendants that detach into another
session, or eliminate the spawn-before-binding crash window. Missing group/launch
evidence remains an inspection case. The earlier Python interpreter crash cause,
broader unattended lifecycle acceptance, long context/archive/large-state behavior,
startup/read performance and four-distro/UI/creative backlog remain open. Engineering
ratings remain about8/10 capability and7/10 dependable unattended operation.

Evidence:

- [Qualification inventory and exact source comparison](../../../artifacts/qa/harness-readiness-20260907/cli-interruption-qualification166.json)
- [Initial real failure](../../../artifacts/qa/harness-readiness-20260907/linux-preflight162.txt)
- [Expanded recovery checks](../../../artifacts/qa/harness-readiness-20260907/linux-preflight164.txt)
- [Controller and cleanup-action checks](../../../artifacts/qa/harness-readiness-20260907/linux-preflight165.txt)
- [Final affected checks](../../../artifacts/qa/harness-readiness-20260907/linux-preflight166.txt)
- [Normal native shutdown and distro exit](../../../artifacts/qa/harness-readiness-20260907/native161-stop-confirmed166.json)
- [Installation and installed verification](../../../artifacts/qa/harness-readiness-20260907/install-preflight166.json)
- [Native acceptance and resource counts](../../../artifacts/qa/harness-readiness-20260907/native166-acceptance.json)
- [Inspected native screenshot](../../../artifacts/qa/harness-readiness-20260907/native166-chat.png)
