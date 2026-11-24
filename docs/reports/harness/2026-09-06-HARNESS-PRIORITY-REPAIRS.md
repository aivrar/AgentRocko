# Priority harness repairs, 2026-09-06

Status: priority implementation, independent reviews, normal installation and
native verification complete. The app is open and idle on Rocko's Chat.

Chris authorized the priority repairs identified by the latest-code audit.
This pass covers automatic chat checkpoints and behavioral self-build
qualification. Agent Rocko authored production changes through actual Codex CLI
chat. External Codex reproduced failures, wrote independent tests, reviewed and
applied exact replies as recorded bootstrap. No portable promotion is claimed.
Evidence: `artifacts/qa/harness-priorities-20260906/`; exact author replies,
before bytes and application receipts are retained under
`artifacts/qa/harness-reliability-20260905/` and
`artifacts/qa/chat-canvas-20260904/`.

## Automatic chat context maintenance

New accepted chat turns can checkpoint at 75% of the working byte budget or on
a typed context-capacity failure. The checkpoint retains exact selected
messages, all required constraints/manual pins and the current request; the
current request does not become a permanent pin. It must reduce working
context by at least 25%. There is one bounded fallback budget and at most one
commit per accepted turn. Its fixed explanatory notice does not invent a
semantic summary. Canonical history is not deleted.

Ordinary reads, completed replay and paused resumption stay read-only.
Pre-cancelled turns do not checkpoint. Integrity errors and irreducible required
context still fail closed through durable failed-turn handling. The actual
stream lease is reused and validated without closing the caller's lease.
Ordinary under-budget chat avoids another full canonical read.

Independent tests caught an initial non-reentrant lease mistake before
installation. Review identified a real fallback-budget issue, and external QA
reproduced a valid maximum canonical constraint whose projection prefix
exceeded the retained-message limit. Rocko corrected both. Raw canonical
payload bounds remain unchanged. A review claim about oversized raw canonical
messages was disproved by those bounds; it was not treated as a valid defect.

69 context/runtime tests pass. Actual operation `priority-context-review-02`
returned full-source Codex ACCEPT; its Grok follow-up reached the 300-second
provider deadline. A smaller correction review,
`priority-context-review-03`, completed both roles in 288.894 seconds with Grok
4.6 xhigh approval and exact evidence citations. Approval is for the bounded
corrections, not full autonomous history management.

While the old app was still installed, the real builder again reached its
context cap. Existing failure terminalization worked. One explicit external
manual checkpoint (`builder-priorities-20260906`) recovered authoring without
deleting history; it reduced 651,798 source-message bytes to 63,634 retained
bytes. This manual recovery is not evidence for installed automatic behavior.

## Mandatory behavioral qualification

New production candidates carry three mandatory checks: product contract,
Python static checks and host-owned harness behavior. The behavior check runs
six fixed host regressions plus editable candidate unittest regressions under
`src/agent_rocko/self_build_tests/test_*.py`. The original source policy is
unchanged, preserving historical sealed-tree readability.

Python changes require an executable structural change in a direct regression
file. Comments, formatting and leading docstrings do not qualify. The check
also runs on fresh preparation, so skipping proposal cannot bypass it. This
is a structural floor; independent review must still judge test relevance.
Every discovered module must contain a test. Empty modules, missing completion,
skips, expected failures, unexpected successes, errors and failures reject the
candidate. Successful process exit alone is insufficient.

The installed host launches candidate code in bubblewrap with no network,
credentials or mutable host-state mounts, read-only candidate source and a
64 MiB temporary filesystem. Mandatory private cgroups enforce aggregate
256 MiB memory, 16 processes/threads and half a CPU. The actual hybrid WSL host
uses existing v1 controllers; no remounting, controller reassignment or WSL
boot change is required. Limits are read back before dispatch. Resource-limit
hits reject qualification even if candidate tests catch the error and exit
successfully. The launcher retains bounded address space, descriptors, log
size and runtime; its internal deadline is 90 seconds within the existing
120-second qualification template.

Cleanup verifies empty groups and removes only its exact private leaves.
Actual PID and memory exhaustion tests both failed qualification with limit
counters and complete cleanup. The final timeout fault stopped in 90.448
seconds and removed all leaves. A normal six-host/two-candidate run passed in
3.409 seconds with enforced limits and clean counters.

The first behavioral review correctly rejected the initial per-process-only
limits and cosmetic-edit loophole. Both Codex and Grok identified them.
External tests reproduced comments, whitespace and docstrings falsely
satisfying the old guard; all are now rejected, including a preparation
bypass attempt. An initial deeply nested JSON test did not force the intended
exception on Python 3.14; Rocko added deterministic parser-error injection.
Removing that normalization now fails both host and candidate suites.

A second review rejected optional v1 swap accounting. Rocko made both the memsw
limit and failure-counter interfaces mandatory before dispatch. Two independent
missing-interface tests failed before the correction and now pass; the normal
Linux sandbox still passes with the stricter requirements.

Final operation `priority-behavior-review-03` completed actual Codex and Grok
4.6 xhigh roles in 117.424 seconds, with approval and no blocking findings.
Earlier rejected reviews are retained as defect evidence, not approvals.

## Verification and authorship record

- 69 context/runtime tests pass.
- 43 related self-build tests pass, with two existing platform skips.
- 9 production-gate validation tests pass.
- 2 missing-swap-accounting boundary tests pass.
- 96 broader integration tests pass. The two old qualification fixtures were
  updated for executable regressions and marked Linux-only on Windows.
- Both Linux production add/patch tests pass through preparation, all three
  checks, review, handoff and restart/replay in 28.005 seconds. These use a local
  temporary source copy and the real CPython 3.14.7 executable.
- 2 ordinary repository regressions pass. Changed-source Ruff checks pass.
- Nine sandbox scenarios have their expected outcomes: positive, isolation,
  expected failure, empty module, broken parser, empty exit, timeout, PID limit
  and memory limit. Earlier pre-cgroup results remain clearly separate from
  final aggregate-limit evidence.

Linux pytest and schema-validation tools were installed only into
`/var/tmp/ar-priority-qa-tools-20260906`, outside the shared installed graph;
no venv or live creative pip change was made. An initial Linux test attempt
failed because `python3` was a symlink; the test driver now invokes the exact
resolved production executable. Staging the test source on the Linux
filesystem avoided repeated Windows/WSL metadata latency.

Exact AR bootstrap receipts, in application order:

1. `priority-auto-context-bootstrap-receipt.json`
2. `priority-context-lease-bootstrap-receipt.json`
3. `priority-behavioral-gate-bootstrap-receipt.json`
4. `priority-behavioral-correction-bootstrap-receipt.json`
5. `priority-context-edge-recovered-bootstrap-receipt.json`
6. `priority-parser-regression-bootstrap-receipt.json`
7. `priority-behavior-review-corrections-bootstrap-receipt.json`
8. `priority-behavior-memsw-bootstrap-receipt.json`

The external application helper had a basename collision when the same test
filename appeared in two directories. Its partial application was recovered
against exact AR bytes and recorded; future helper paths include the relative
directory. This was an external QA tooling error, not an AR runtime failure.

## Installed and native results

Normal launch: codex-grok, wrapper21584, launcher16692,
`2026-09-06T11:07:03.6155977Z`. Static UI became available after124.742s;
this is not a full Ready-time measurement. Startup Settings again exceeded its
existing read deadline. The visible Retry control recovered in1.216s and
restored Chat without a preference change. All65 recorded source/installed
hash checks across25 audited files match, including packaged candidate tests.

Historical candidate `candidate-plan-52ea498f306e0597d0cc57e2870886cd` still
reads and replays its original two static checks. Those historical checks are
not relabeled as behavioral evidence.

New native candidate `candidate-plan-5712bf67815e050a7c27fd524976a684` contains
the installed repaired source plus an exact copy of AR's regression code in a
new candidate-only test file. External QA used the actual first-party proposal
and approval APIs; preparation took11.606s. Visible qualification controls ran
all three checks successfully in16.268s including UI interaction. The behavior
process itself took2.7s: six fixed host and four candidate tests passed with
256MiB/16PID/half-CPU aggregate enforcement, zero limit counters and complete
cleanup. Independent native log hashes match. The candidate was not promoted.

Seven real Codex CLI chat requests in the separate `priority_context_20260906`
capsule completed with exact READY replies. The first took33.755s; subsequent
turns took14.076–17.162s. Automatic checkpoint
`auto-chat-d0b80b16c48c06bbb4d99b2a7993f13221d0972608a48985846b14eef545ffc7`
retained121,971 of213,099 source-message bytes; working context after the reply
was122,352bytes. Three earlier user messages were omitted from working context.
All seven canonical prompts match the sent bytes. The latest prompt is present
exactly. Completed replay leaves seven model starts/completions and one
checkpoint. No manual checkpoint or fabricated history was used for this test.

Archive search found the first omitted message and recalled its full30,000
bytes exactly. The same message was searched and opened with visible Context
controls; the screenshot is `native-archive-recalled.png`. The initial UI test
needed to wait for agent selection before changing tabs; the corrected test
passes. External helper assumptions about the refresh HTTP method and completed
event type were corrected; neither was an app defect.

Final native Chat is dark,1441x901, fills the window, has no horizontal document
overflow, empty composer and no dialog. Broker revision254 reports zero active
leases, processes, activities or cleanup. Warm resource read496.294ms; surface
read19.009ms. Screenshots and receipts are retained. No model task is running.

## Limits and remaining campaign

Automatic checkpointing currently covers new chat turns. It does not add
semantic summarization, solve the 10,000-event ordinary projection limit or
complete every recursive-operation context path. Fixed required context can
still be too large to fit; that remains an explicit durable failure.

An initial48,000byte fixture hit the preexisting32,768byte encoded mailbox
message limit. HTTP prompt validation permits more, and a non-capacity enqueue
rejection is hidden behind `chat mailbox setup repeatedly conflicted`. This
separate single-message validation/error-reporting gap remains open. The native
checkpoint test correctly uses seven30,000byte messages within that envelope.

The gate tests cooperative candidate code. It is not an oracle resistant to
deliberately malicious code forging its own interpreter protocol. It does not
establish creative/GPU/model or browser/UI correctness. Actual v1 aggregate
containment is tested; the v2 path is not runtime-qualified on this host.
An abrupt external SIGKILL of the host launcher may leave empty private cgroup
directories; no broad cleanup sweeper was introduced.

Scoped unattended approvals, complete automatic portable building/guardian
promotion, startup/read speed, raw-JSON presentation, creative activation and
remaining four-donor UI parity are still separate unfinished work. No local
agent inference was used. Grok remains configured as 4.6 xhigh with a bounded
300-second provider deadline.
