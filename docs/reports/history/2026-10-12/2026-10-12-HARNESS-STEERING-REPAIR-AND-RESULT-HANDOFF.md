# C1005: steering, review-driven repair and result handoff

S4e passed a bounded read-only autonomy test: one ordinary UI request, one explicit
UI steering action while the local worker ran, three Qwen drafts, two independent
Grok rejections, then an approved exact draft and automatic chat delivery. No extra
user prompt or permission grant was needed. The lead supplied the source inline
to an analysis worker; this does not prove local file-tool use in this trial.
The steering affected subsequent dispatches, not an in-flight model interruption.
The final three-bullet note is accurate against the source. Total accepted-input
to final answer: 588.404 seconds. This is a functional pass and still slow.

The new offline qualification proves each draft/review identity, the actual
steering timestamp inside the first local call, persistence through repair, and
the single user message. The frozen source hashes remain unchanged; reviewer
evidence includes a clean copy/baseline comparison. A supplemental S6c proof now
checks the actual two full_content booleans and exact returned content hashes;
the earlier sealed checkpoint is untouched. The delta export preserves 4,340
earlier events, adds 359 events and 101 blobs, with no unresolved artifact refs.
Late S4d events are distinguished from S4e by exact operation/session IDs.

Two source defects corrected:

- Known missing workspace copies are rejected under the existing session lease
  before grant/mailbox preparation. Four real-service cases failed before and
  pass after. Accepted replies still reconstruct their saved authority, without
  renewed grants or a live copy. This is not atomic rollback for a later filesystem
  race. Seventeen immediate and 58 related final Python cases pass. The first
  test draft omitted a fixture publish grant; its setup failure is retained.
- Workflow-completion artifact links now open their host-recorded workflow,
  instead of looking for a harness output in Media and showing Artifact not found.
  Production/media destinations are unchanged. One before-fix regression fails;
  five final UI cases and 30 related cases pass. Ordinary untyped hash mentions
  remain unchanged. Missing workflow callbacks do not offer misleading links.

The source app shut down normally and restarted once with the combined changes;
no distro build, installation or activation. The visible Edge click opened
s4e-cache-note in Process and showed all reviews passed. Both served JS assets
hash exactly to current source. An earlier click was attempted before the server
restart and found no new button because UI assets are cached at startup; that is
retained as an operator setup error, not a failed check of current JS.

C91 is read, exact-hash acknowledged and archived. No tool catalog or routing
policy changed. Unchanged line endings are preserved. Self-review checked replay,
grant ordering, production-link behavior and exact workflow identity; the shadow
auditor has the same bounded scope. Source app is running; final cleanup is pending.

Efficiency evidence: the earlier six-call S6c run spent 72.286 seconds in prompt
evaluation, 61.79% of summed provider latency. Correlation is by unique ordered
prompt counts, not engine request IDs. This proves repeated prefill cost, not its
sole cause or a speedup. No cache-setting or prompt-placement change is claimed.
Remaining work: measured warm efficiency, bounded research-tool capability,
the literal fake-tool-call answer quality gap, held-out skill usefulness when a
real reusable lesson exists, and final role/limit ratings. No universal 10/10 claim.
