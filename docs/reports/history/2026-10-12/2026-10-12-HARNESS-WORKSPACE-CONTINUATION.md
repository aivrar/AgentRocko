# C996:: reuse remaining workspace permission

The harness operation is continuing. Exact source and evidence are sealed in
`artifacts/maintenance/harness-swarms-20261012/checkpoint-C996/manifest.json`. No app distribution is built, installed or activated.

## Why this change

C995's base shared-bill task passed: two local workers overlapped, the original
11 tests passed and Grok approved the exact result. Its later rotation request
was blocked because a new message has no workspace permission by default.

AR already has operation steering for active operations. A finished operation
cannot be steered. This change addresses follow-up work: a local user can select
an existing permission in the same conversation and use its remaining allowance
for the next message. It does not change a completed workflow or automatically
give a new message control over earlier workflows.

## Authority and UI

The first-party chat request accepts `workspace_task: {continue_request_id: ...}`
as an alternative to creating a new grant. A separate, immutable reference ties
the exact new user prompt to the original grant. References cannot be chained.

- The original file allowlist, exact test commands and expiry remain unchanged.
- All writes and admitted tests use the original grant's counter and lease.
- Revoking the original blocks its continuations too.
- A pending original message, foreign session, model caller, expired or revoked
  permission cannot be used as a source.
- An existing request cannot gain or replace permission. Exact completed replay
  returns its saved result without needing a live copy or renewing authority.
- Reviewers remain read-only. No build, download, promotion or installation
  permission is added. Routing policies and tool catalogs are unchanged.

The Workspace permissions panel offers “Use remaining permission for next
message” only for an active matching-copy grant with attempts remaining. It
shows that counts and expiry are shared, and clears the selection after Send.

## Verification so far

The new end-to-end continuation case fails on the old implementation. On the
new source, a delegated worker edits and tests, a reviewer approves, a second
request cannot refill the exhausted budget, and source revocation is reflected
in follow-up assignment context. Negative cases cover changed prompts, mixed
new/continued authority, chained references, pending or missing sources,
retroactive permission, non-user callers and expiration.

Focused runs qualify 75 distinct Python cases and 70 UI cases across the final
source and relevant test changes. Counts are not sums of repeated attempts.
Two pre-existing fixture failures reproduced against the saved pre-change
authorization module before correction:

- The copy-identity test used a 16K fixture that called an undiscovered optional
  legacy write tool. It now uses 32K for its identity-projection purpose; the
  separate C995 crowded-context regression still tests retention at 16K.
- The Full auto admission test supplied a 60-second resource lease for an
  1800-second task allowance. It now uses the matching lease, as other Full auto
  tests do. A new continuation variant exercises the actual chat admission and
  completed-reply replay path, including busy refusal before authority is saved.

An early new test expected prompt mismatch to be refused during workflow
creation. This fixture validates it at assignment dispatch instead. The final
test checks that real boundary and verifies the workflow stays blocked without
effects. No production validation was relaxed.

All four modified files retain every unchanged line's original ending. Exact
preimages, diffs and self-check are in
`artifacts/maintenance/harness-swarms-20261012/workspace-continuation/`.

## Live qualification: permission passed; task completion did not

One ordinary UI Send reused the accepted S4 copy, original grant and frozen
held-out criteria. No extra permission, operator follow-up, model-code edit or
approval click was supplied after Send. Sol 6.1 led, dense Qwen 27B used two
available 32K slots, and Grok was assigned to review. This extension ran one
worker at a time; concurrency was proved by the preceding base task.

The first local attempt timed out after four successful reads and no edits.
AR delivered that block; Sol autonomously inspected the saved work and launched
one linked follow-up. That worker saved the implementation and regression tests,
then made two test corrections and ran three failing test commands before its
300-second task limit. Every effect used the original grant: usage went from
2/12 writes and 1/8 tests to 6/12 writes and 4/8 tests. The UI cleared the
continuation choice after the actual Send and displayed the shared counts.

The saved implementation passes all 61 previously frozen, operator-only held-out
checks. The new model-written tests contain wrong cyclic-share expectations;
the first two runs exposed earlier arithmetic mistakes, which the worker partly
corrected. Each failed test run followed an edit, not an unchanged blind rerun.
The original money module and both original test files remain byte-identical.
No independent review ran, and the extension is **not accepted or complete**.

The second completion notification reached Sol, which inspected saved evidence,
but its sixth model call ended in a native CLI terminal failure. The sanitized
log contains error/turn.failed events with no recognized reason. The host stopped
the failed CLI (-15); that return code alone does not establish the cause. A
read through the test UI's log API was correctly refused for missing scope;
operator inspection of the sanitized durable record is disclosed separately.
The UI reports the failed notification, not false success. No third trial was
started and no timeout or grant was raised.

The final screenshot was inspected. UI shutdown completed with source exit 0,
both source/model listeners closed, the exact model process gone and the browser
reporting no remaining workers, resources or cleanup. No distro build/activation.

## Final checks and evidence

The two additional Python cases exercise real broker/authority contention for
one remaining write and revocation at final run admission. Exactly one of two
authority instances reserves the attempt; an identical replay is uncharged.
A revoked grant starts no test process and spends no test attempt. These are
source checks; the live run does not exercise revocation or contention.

`workspace-continuation/` contains preimages, diffs and line-ending checks.
`continuation-before.txt` preserves the old-code failure. The relevant final
runs are `continuation-final-python.txt`, `continuation-fixtures-final.txt`,
`continuation-contention.txt`, and `continuation-final-ui.txt`; intermediate
failures and their pre-change reproductions remain alongside them. Counts are
75 distinct Python and 70 UI cases across focused runs, not one combined suite.

`s4c-qualification.json` ties calls, effects, tests, exact files and held-out
checks together. `s4c-progress-export/` and `s4c-final-export/` preserve all 3,498
prior events and add 263 events; all links and referenced blobs verify, with no
missing artifacts. Incremental export avoids re-copying the entire old history.
`operator-ui-continuation/` and `ui-commands-continuation/` retain exact actions,
UI observations, screenshots and browser cleanup. `s4c-cleanup.json` records
source/model cleanup. `s4c-sol-durable-diagnostics.json` is the bounded sanitized
provider evidence; it does not establish why the CLI failed.

C85 was fully read and its letter archived; `shadow-C85-ack.json` records exact
identities. Its live-steering caution is retained: this feature shares remaining
file/test authority for a new explicit follow-up, not general control of a
previous operation. Active campaign steering, broader model reliability and
installer I/O accounting remain on the larger roadmap.
