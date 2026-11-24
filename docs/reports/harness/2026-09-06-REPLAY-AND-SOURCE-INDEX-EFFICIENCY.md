# Agent Rocko replay and source-index efficiency

This bounded continuation installs two small Rocko-authored repairs. It does
not complete the four ports, creative activation, UI acceptance or unattended
portable promotion. Evidence is in `artifacts/qa/startup-efficiency-20260906/`.

Mailbox validation now returns its already-computed canonical message size to
the enclosing mailbox validator. That removes a duplicate serialization without
adding a cache, trusting frozen objects, changing schemas or weakening validation.
On one fixed SQLite backup of the real graph (883 events), median complete replay
was **3.483 seconds before, 2.389 in the candidate and 2.427 installed**. Each
measurement used three fresh authorities. All nine reconstructed 727,093-byte
graphs have the same SHA-256. The installed measurement is about **30% less replay
time**. It is not a whole-startup or model-response benchmark. The isolated fixture
remains private under `/var/lib/agent-rocko/qa/startup-efficiency-20260906/`.

The wider integration run found two actual source-awareness refresh timeouts.
The scanner was parsing copied source and downloaded dependencies under the
growing `artifacts/qa` tree. Rocko added one exact workspace-relative pruning
condition. Similar legitimate source paths remain indexed, and existing SQL
refresh removes stale QA index rows without deleting the files. The two failing
integrations previously hit their 120-second limit; after repair they passed in
25.106 and 24.802 seconds. Full refresh is still substantial work.

## Authorship and review

All production and regression changes came from actual AR Codex CLI requests:

| Request | Result |
| --- | --- |
| `mailbox-efficiency-author-20260906-01` | Exact size-reuse patch and semantic/serialization regressions; 126.685 seconds. |
| `mailbox-efficiency-test-correction-20260906-01` | Corrected two test expectations for the existing typed-cycle error path; 22.347 seconds. Production behavior was unchanged. |
| `index-qa-boundary-author-20260906-01` | Exact generated-subtree pruning and migration/budget tests; 73.518 seconds. |

External Codex applied the exact replies with allowlists, before backups and
SHA receipts. This is recorded external bootstrap, not autonomous promotion.
`mailbox-efficiency-review-20260906-01` and
`index-qa-boundary-review-20260906-01` each ran AR's Codex auditor followed by
its independent Grok reviewer. Both auditors accepted and both reviewers approved
with empty blocking findings and exact dependency-output hashes. These were
supplied-source reviews; the models did not execute the external tests.

Normal roles remained Codex configured-default and Grok 4.6 at xhigh. The first
reviewer's actual argv confirms Grok model, effort and read-only sandbox. The
second argv probe ran after that reviewer exited, so it produced no separate
argv receipt. Runtime settings were not changed. No local agent model was used.

## Validation and native evidence

- 93 mailbox/graph/context/supervisor tests passed in 6.80 seconds.
- 62 implementation-index/orchestrator integration tests passed in 88.52 seconds;
  two Linux bubblewrap self-build tests were skipped on Windows.
- The separate installed fixed evaluator passed 6 host and 28 contained candidate
  checks against the final source. Its 256 MiB/16-PID/half-CPU boundary cleaned up
  with no reported limit failures. This does not relabel the two skipped tests.
- Ruff passed on both production modules and both new regression files.
- Three serialization regressions and both QA-index regressions failed on the
  old implementations and passed after repair. The initial broad run's two
  timeout failures remain in `final-tests.xml`; final passing results are in
  `focused-tests.xml` and `index-after.xml`.
- Workspace, installed source and installed package hashes match for both
  production modules. The full-history fixture and installed replay agree.
- Native Process displayed the retained completed review and both completed jobs.
  Cleanup remains honestly labelled Not confirmed where graph evidence lacks a
  release receipt. The Process screenshot was inspected; no model Send was used.
- Native archive searches before and after installation return the same two
  retained user/assistant events with matching event, payload, content and receipt
  hashes. No conversation history was removed or context budget reduced.

During the first Grok review, read requests completed in 0.46–0.75 seconds with
the same active review lease confirmed at both ends. The capsule response was
195,881 bytes. This is a small observed concurrency probe, not a load benchmark.

## Startup and remaining limits

The installation launch exposed static UI in 93.544 seconds. Its first CDP probe
arrived before WebView navigation and was resumed; interactive Chat was observed
at 164.038 seconds, with overlapping native inspection. Do not treat that latter
number as a clean time-to-interactivity measurement. A second launch used
unchanged production source.

The unchanged launch exposed static UI in **86.982 seconds**. Its passive CDP
probe did not pump navigation events and also assumed Chat was the initial
route; the actual app opened Welcome. It therefore does not establish clean
launch-to-interactivity timing. A later explicit Chat navigation completed in
3.562 seconds. Do not reuse `wait-ready.py` as a qualified interactivity probe.
The Welcome screenshot exposed a real initial Settings request timeout. Its
visible Retry Settings control restored Settings Ready in 0.275 seconds; both
screenshots were inspected. Automatic recovery of this startup read remains a
priority, and the successful manual retry is not a production repair.

Final normal codex-grok launcher **PID 18396**, started **18:53:29 UTC**, is on
dark main Rocko Chat, empty composer, 1441 x 901 without document overflow or
dialogs. Broker revision 588 has zero active leases, activities, processes,
cleanup-required entries and provider quota reservations. The final screenshot
and health receipt are retained. The installed source hashes remain unchanged
across the second restart.

The earlier startup chronology placed approximately 49 seconds before runtime
composition and another 27 seconds before orchestrator reconciliation; the CLI
update discovery took about three seconds. Isolated import took 4.09 seconds.
These observations do not fully attribute launch costs. This pass does not claim
that mailbox replay explains the entire startup delay or that model latency is
fixed. The prior tiny chat's large retained context remains a measured next lead.

Both GUI shutdowns checked empty drafts and zero active owned work first. No
global WSL shutdown or unrelated process termination was issued. A guarded attempt
to stop the long QA test found it had already exited; the identity guard rejected
the action and no process was stopped. A bounded diagnostic of the first chat
integration passed; the retained broad log subsequently identified the two source
refresh failures that Rocko fixed. The initial replay helper's SQLite bookkeeping
hash assertion was corrected by initializing disposable copies before timing;
the retained correction explains why the failed attempt is not a benchmark.

UI job cards are still too tall, and the inspected jobs show Outputs 0 despite
saved worker/reviewer results being readable through AR. Output-link integration,
broader UI/video parameters, managed creative libraries/models, safe provider
retry/recovery, tested CLI updates and autonomous promotion remain open. No new
creative package, creative model, CLI update or main Chat request occurred here.
