# C469: render completion reaches the originating chat

Direct model-chat renders now deliver a host-verified completion card and Media
link to the original request, even when rendering outlasts the assistant's reply.
The implementation uses the existing workflow delivery loop, without another
scheduler, model call or media generation. Claude is no longer a review gate;
this change was reviewed and tested by Codex.

The origin comes from the authenticated capsule's exact live operation, workload,
lease and fencing token. Tool arguments cannot supply it. Manual jobs, older jobs
and renders inside workflow continuation retain their existing behavior. An exact
retry never enrolls an older job into a different conversation.

Delivery waits for native ownership/cleanup and chat execution to finish. It
acquires the same session lease used by chat and compaction, verifies the
canonical input, output manifest and this render's own processing receipt, then
appends a separate compact event. The event is evidence, not a user instruction
or independent creative-quality approval. The original assistant reply is kept.
If the process loses the delivery marker after appending, restart finds the same
canonical event rather than repeating the effect.

Restart discovery pages eight jobs at a time. Hints and error samples are bounded;
malformed evidence is quarantined so it cannot obstruct newer results. Temporary
session contention and storage errors retry. Delivered history remains recognized
after legitimate media cleanup. Equal output bytes may reuse an existing video;
the new execution is bound through its own processing receipt.

The notice is visible in transcript refreshes, subsequent model context and
verified context checkpoints. It cannot become a quotation of the user's words.
The client checks its exact fields, artifacts, authority and sequence bounds,
counts it toward the existing message limit, and opens only the saved output
through the existing Media player.

## Live verification

The source app ran with portable Grok 4.6 and the existing creative test state.
No build, installation, activation, model download or paid media service occurred.
The visible browser was controlled through AR's governed Playwright runtime.

1. A natural request for the saved Observatory Story returned its existing
   720p video without another render. This is useful recovery, but did not test
   enrollment of a new job.
2. A separate explicit request for a fresh render submitted exactly one job:
   `observatory-story-720p-rev4-render-2`. It used one automatic action and zero
   approval clicks. The model's turn completed in about 118 seconds, with its
   last observed status still running.
3. The host then showed **Finished video** with the new operation and revision 4,
   without a collection prompt or further model call. The original reply stayed
   unchanged. Clicking the card opened the exact saved video in Media.
4. A clean source restart retained that card without another render. The final
   screenshot shows it on current source, with correct separators and the
   execution mode displayed as Approval guided.

Output reused because its bytes were identical:
`sha256:636e275b210c1195f90b694cabfde7df7714beb8b19bf44e07b51103920b80d1`.
New execution receipt:
`sha256:ea0cfac6e426d2f08a2841add290809c864f578fd20558ed9907316e4d5568c8`.
The subtitle and listening-quality gaps of that video are unchanged.

The UI inspection also found a display discrepancy: the permission client reset
Full auto after Send, but the mounted selector still showed Full auto. The
selector now follows the authoritative draft, including a user's next-message
choice. This does not change permissions or grant anything.

## Self-review and tests

- 85 distinct Python cases passed: 70 existing render/delegation/delivery/context
  cases and 15 new delivery cases. The 84-case run preceded the final bounded
  quarantine adjustment; the final 15-case delivery run covers that adjustment.
  Unchanged suites were not rerun.
- 77 distinct UI cases passed: 63 existing conversation cases and 14 final new
  cases, including the selector synchronization. Initial new UI fixtures omitted
  a required stream method; correcting the fixture required no product change.
- Lint passed. Every unchanged line across nine existing production files kept
  its line ending. Original copies and final hashes are indexed in the packet.
- Reviewed authorization, receipt identity, duplicate content, late delivery,
  crash/restart idempotency, malformed-record isolation, bounded scanning,
  compaction, user-quote exclusion and UI navigation.

Test/helper mistakes are retained, not counted as product failures: a snapshot
omitted its tag, an observer assumed immediate persistence after Send, and a
console API session expired across restart. The refused shutdown did nothing;
the attempted replacement server refused its occupied port. A fresh first-party
session completed clean shutdown before the final source restart.

## References and continuation

- `artifacts/maintenance/creative-render-chat-completion-20261004/manifest.json`:
  originals, source changes, self-review, test logs, live receipt and UI evidence.
- `src/agent_rocko/render_completion_delivery.py`: origin, bounded observer and
  canonical notice delivery.
- `tests/foundation/test_render_completion_delivery.py` and
  `tests/ui/render-chat-completion.test.mjs`: targeted regressions and UI checks.
- `2026-10-03-CREATIVE-ORCHESTRATION-WORK-PLAN.md`: CR01–CR10 authority.
- `2026-10-04-CREATIVE-SUBTITLE-READABILITY-REVIEW.md`: remaining measured quality gap.

The source app stays running for the continuing subtitle-repair operation; its
active log is explicitly excluded from sealing. The C469 browser was closed
cleanly; a new owned C470 browser is visible. C470 evidence is under
`artifacts/maintenance/creative-subtitle-quality-repair-20261004/`.
Test scratch is retained and excluded. Its deletion previously received an
automatic approval rejection, "blocked by policy", with no detailed reason;
no alternate deletion was attempted.

Next: have Rocko repair the fast captions while preserving all spoken words and
media, measure the resulting project, then check its revised render and remaining
audio/visual quality. The larger creative operation remains open. Workflow-origin
completion, audio/image notifications, independent perceptual review, weighted
engines, multi-GPU qualification and skill reuse are not certified by this slice.
