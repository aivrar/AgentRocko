# Native launch retries and cancelled-child recovery

This continuation repairs two execution boundaries and their feedback. It does
not complete general upstream model retries, automatic restart recovery, CLI
updates, portable self-promotion or creative/UI port acceptance.

Status: the bounded repair is installed and verified. Normal codex-grok launch
PID 8664 remains open on main Rocko Chat, Ready, with an empty composer and zero
active resource ownership. Final native proof is installed-chat-completed-proof.json.

Evidence is in artifacts/qa/retry-recovery-20260906/. Production code is
authored by actual AR Codex CLI capsule harness_builder_20260905. External
Codex supplied context, reviewed and tested exact replies, and applied them as
recorded development bootstrap. This is not native portable promotion.

## Reproduced problems

- An interrupted operation remained cancelled with a child still marked
  cancel_requested, even after its exact process cleanup and lease release.
  The supervisor returned on parent status before reconciling the child.
- The native runner wrote stdin synchronously before starting its deadline.
  A real Python child that did not read a 512 KiB prompt returned success
  after 2.115 seconds despite a 150 ms limit.
- Native launch failures had one generic classification and no automatic
  retry for confirmed temporary failures before a child existed.

## Changes authored by AR

Cancellation reconciliation verifies the child's exact lease, fencing token,
operation, workload and owner. It settles a child only when its resource lease
is already released, expired or revoked. Active resources and required cleanup
remain indeterminate. In-flight workers are joined; no executor or effect is
replayed. Repeated reconciliation creates no extra child transition. A durable,
distinct cancellation-reconciled event records the outcome, while each run
retains its single terminal event.

Native execution now starts its deadline before launch and delivers stdin on
a bounded writer thread alongside the existing output readers. The owner
thread checks cancellation, timeout and output limits. Cleanup joins the owned
pipe threads and confirms the exact process stopped only when cleanup succeeds.
Primary errors survive secondary cleanup or feedback failures.

Only Popen failing with EAGAIN before a child starts is retried: at most
three launch attempts, 0.2/0.4 second waits and the original timeout budget.
Missing commands, access denial, invalid launch configuration and every
post-launch failure are not retried. Streaming feedback shows waiting, started,
failed or cancelled status without changing answer text or adding toasts.
The same retry activity is terminalized rather than left waiting.

The fixed blocked-stdin probe returns timeout after 0.598 seconds on Windows,
including process cleanup. This is not a 150 ms hard real-time guarantee:
process termination and thread joins have separate bounded cleanup allowances.
Arbitrary blocking callbacks and the OS Popen call itself are not preempted.

## Authorship and validation

AR author requests:

- recovery-author-20260906-02: requested missing source context; no patch.
- recovery-author-20260906-03: primary reconciliation implementation/tests.
- recovery-author-20260906-04: fixture repair, bound-activity coverage and
  distinct durable diagnostic event.
- recovery-author-20260906-05: test expectation corrected for existing log
  redaction; production redaction remains unchanged.
- native-retry-author-20260906-01: native deadline, cleanup and launch retries.
- native-retry-author-20260906-02: terminal feedback, Windows fixture
  accounting and streaming/log regressions.
- native-lifecycle-author-20260906-01: entry-failure cleanup and owned Linux
  process-group retirement after the direct leader exits.

The pre-change provider/supervisor baseline passed 82 tests. New tests
reproduced cancellation reconciliation and stdin/retry failures before repair.
The broad focused run then passed 132 tests plus 24 subtests with one failing
new log assertion: existing redaction converts fencing_token to [REDACTED].
After AR corrected that assertion, all 21 recovery tests passed. The previously
passing native tests and production source were unchanged by that correction.

Additional checks before the final lifecycle correction (retained separately
from the final-source checks below):

- 52 runtime, context and controlled HTTP-composition tests passed.
- 18 conversation/orchestrator client tests passed.
- Six stdlib-only tests with real Linux children passed on CPython 3.14.7,
  covering blocked stdin, cancellation, bounded temporary launch failure,
  nonzero exit and callback cleanup. No model or package install was used.
- The installed behavioral evaluator passed 6 host plus 28 candidate checks
  against the exact 996-file QA source copy in 4.167 seconds: 256 MiB aggregate
  memory, 16 PIDs, half a CPU and complete cgroup cleanup with no limit failures.
  This external evaluator run is not a promoted native candidate.
- Ruff passed for the two production files and two new test files.

Independent native review retry-recovery-review-20260906-01 completed in
281.723 seconds. Both Codex and Grok blocked installation on two remaining
cleanup defects: context-manager entry failure bypasses exit cleanup, and
descendants retaining pipes survive when the direct leader has already exited.
The actual reviewer process was observed selecting grok-4.6, xhigh, read-only
sandbox and plan permission mode. Both output artifact hashes were verified.

External Linux reproduction confirms both findings. A failed ownership binding
leaves all three pipe handles open. A finite descendant that ignores SIGTERM
and retains output remains running after 3.307 seconds, with both reader
threads alive and no stop confirmation. The QA helper then stopped only that
exact captured process incarnation. No model or user process was terminated.
AR authored the lifecycle repair under native-lifecycle-author-20260906-01.
Entry failures now run full cleanup. Linux exit observation uses waitid with
WNOWAIT to keep the owned leader unreaped through group signalling and pipe
retirement; only then is it reaped. The original PID remains reserved, avoiding
unsafe signalling of a recycled process-group number.

Final-source focused checks pass: 138 tests plus 24 subtests on Windows, with
one Linux-only case skipped there. All six authored lifecycle tests pass on
actual Linux, including timeout/cancel subcases with exact descendant pidfd
evidence. The external reproduction now closes all entry-failure pipes; the
exited-leader case returns timeout after 0.307 seconds with the descendant
stopped, no reader threads, paired lifecycle events and no cleanup-failure note.
The six earlier Linux process-boundary tests still pass. Final exact-source
behavioral qualification again passes 6 host plus 28 candidate checks in
4.081 seconds with clean containment. Second native review,
retry-recovery-review-20260906-02, took 327.858 seconds: Codex accepted the full
revised source, while Grok reached its 300-second timeout without a verdict.
The durable recursive.model.failed event records error_code=timeout; no
approval or output was inferred. A new bounded round03 narrows the supplied
packet from roughly 31 KiB to 9 KiB, covering the exact lifecycle changes that
addressed round01. It keeps Grok xhigh and the existing timeout. No source
changed between rounds02/03, and no failed operation was replayed.
Round03 completed in 203.591 seconds with worker ACCEPT and Grok approval,
empty blocking findings and the exact dependency artifact hash. Both output
hashes were verified. The supplied lifecycle scope was accepted; the earlier
rejection and timeout remain retained evidence, not rewritten approvals.
Normal installation completed through the usual guardian launch,
PID 8664 at 17:22:09.206026 UTC. Static UI availability was observed after
96.701 seconds. The two repaired production files match across workspace,
copied source and installed package: all six hashes in installed-hashes.json.
Final Ruff checks passed for both production files and all three authored tests.

## Installed recovery and native UI verification

The retained stability-review-20260906-02 operation had already been cancelled
and its exact resource lease externally released during the earlier stability
pass. Its reviewer child still said cancel_requested at revision 10. One native
run-operation call now reconciles that child to cancelled in 2.291 seconds,
advancing revision to 11, executing no workload and preserving all historical
outputs. A second call with a distinct control run ID takes 2.081 seconds,
keeps revision 11 and again executes nothing. These are recorded in
native-recovery-once.json and native-recovery-repeat.json. This verifies the
installed recovery boundary; it does not establish automatic startup recovery.

The native Process tab can select and inspect the retained run and shows the
review job cancelled at revision 11. Its generic lifecycle projection still
misleads: review and verify say COMPLETED, complete says PENDING, and cleanup
says UNKNOWN. Source inspection identifies _phase_state in
src/agent_rocko/product_operation_contracts.py: it infers completed phases from
terminal workload states, without phase-specific success evidence. The job
cleanup field also treats terminal workload state as known cleanup, while the
operation projection lacks broker evidence. Fixing this read model remains a
separate priority; do not turn global broker idleness into per-job proof or
rewrite historical review approval. The screenshot also caught a temporary
live-updates unavailable notice; final Chat subsequently recovered.

One actual native Chat Send asked main Rocko to reply 'Ready after recovery.'
without tools or delegation. Durable request
chat-4d0b34e5-2258-45ac-b9ec-2a7110382bc5 completed with that exact answer and
finish reason stop. The UI shows Response complete and 37.7 seconds. Durable
provider metrics record 33.390 seconds model latency, 32.076 seconds to first
token, and 49,424 input tokens for this retained-context conversation. This is
one observation, not a benchmark or a fresh-conversation measurement. It
reinforces the need to improve context selection and latency while preserving
the full searchable archive. The model remained configured-default; this was
not another Astra trial.

The final native screenshot is installed-live-completed.png. It is dark at
1441 x 901 CSS pixels, with no document-width overflow, open dialogs, visible
connection notice or draft. Ready and response completion are visible. Empty
Send is correctly disabled. Broker revision 528 has zero active leases,
activities, processes, cleanup-required entries and provider quota reservations.
This establishes a clean end state for the pass, not whole-UI acceptance.
The working screenshot also shows a transient message-count/history-limit
label difference; broader pagination feedback remains to inspect. Existing
raw Markdown markers and technical detail density remain visible UI work.

## Limits and continuation

General provider failures after a CLI launches are still conservatively
non-retryable. A timeout or nonzero exit does not prove whether tools ran.
OpenRouter transient status retries and complete deadline handling remain
separate work. CLI-internal network retry behavior is not characterized here.

The shipped provider processes are app-local Linux CLIs. Direct Windows child
cleanup is tested, but full Windows descendant ownership after the leader
exits remains unqualified. Missing POSIX waitid/WNOWAIT support or loss of the
owned child fails closed; these portability cases are not claimed as complete.

Recovery settles a cancelled child from an already terminal, exact resource
lease. It does not automatically discover every interrupted executor, reclaim
unknown activities, restart the backend or resume arbitrary effectful work.
Broader recovery, tested CLI updates, portable promotion, managed creative
activation and the TQ/UI/video acceptance map remain open.

Next bounded priorities: correct Process phase/cleanup claims from authoritative
evidence; measure retained-context and transport/startup latency; add only
provably eligible provider retries; then continue tested update/promotion and
managed creative activation. No CLI update, creative package/model install or
local agent model was used in this pass. All four ports remain incomplete.

## QA context and fixture corrections

The first author prompt was rejected by ingress for excessive size before
execution; its receipt is retained and a new request ID used for the bounded
prompt. AR appropriately asked for omitted APIs rather than fabricating them.
Repeated source-context completion is an external QA delivery limitation,
not evidence of successful autonomous source inspection.

An external suggestion to import sibling fixtures by top-level name was
incorrect. A temporary test-path override exposed the failures; the authored
test now uses the verified package import with no production workaround.
Some initial identity tests attempted to construct invalid strict dataclasses;
the corrected tests inject read-boundary faults without changing durable rows.
Windows test interception initially counted taskkill helpers as model
launches; the corrected fixture counts the exact Python CLI target.

The Process QA helper first searched for a button instead of the actual tab;
the selector was corrected after native inspection. The Chat helper observed
the exact completed answer, then incorrectly expected Send enabled with an
empty composer. Its prepared receipt remains unchanged. finish-chat-proof.py
performed a read-only capture of the existing durable turn and final resources;
no second model request was sent. Shell quoting/search errors were external QA
errors, not product failures. The launch receipt's UTF-16 stdout was retained
as raw evidence and normalized to UTF-8 for the readiness helper, without
repeating the launch.

All raw attempts, corrections and before/after test logs remain in this pass.
