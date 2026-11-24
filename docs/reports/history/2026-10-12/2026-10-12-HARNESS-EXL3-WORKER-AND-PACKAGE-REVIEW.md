# ExL3 worker result and package review correction

2026-10-12. C1011 source/UI evidence; no app build, installation or activation.
Optional inference component installation is separate from an app distribution build.

## Useful local work

H2jb completed from one ordinary UI request with no rescue prompt or extra approval
click. GPT 6.1 Sol coordinated a managed ExLlamaV3 SC3 dense Qwen 27B worker, and
Grok independently approved its exact output. Only `durations.py` changed. One
write and one authorized test execution produced eight passing unchanged tests.
Completion was automatically delivered to the owner in 603.664 seconds.

The preceding H2j attempt failed in Grok's first 240-second call, before a workflow,
local call or edit. The operator selected Sol for the fresh retry. This is not
automatic provider recovery, and that failed attempt remains in the evidence.

The runtime had two configured 16K slots; this task used one worker. Its normal
managed component installation and load succeeded. Plan verification took 280.745
seconds; load took 290.544 seconds. Those cold costs are outside the task time.
The task does not establish two-slot overlap or a speed advantage over other formats.
The owned route was released through the UI and verified stopped with zero active
invocations and contained processes before another model was prepared.

Exact profile, file/test hashes, saved review and usage are in
`artifacts/maintenance/harness-swarms-20261012/exl-gate-qualification.json`.
The incremental export preserves all 5,009 earlier events and adds 244, with 71
new verified artifacts and no unresolved references. All 305 stream chains verify.
Provider token totals retain their own semantics; Grok's total exceeds its reported
prompt/reply components by 1,152 tokens. No hidden category is asserted.

## Material UI blockage corrected

HyperQwen package review hit the UI's five-second status timeout while checking
large package inputs. Review is synchronous; it is not a continuing background job.
Only `reviewPack` now uses the existing finite 15-minute action timeout. Ordinary
status reads retain their short timeout. The existing abort signal is preserved.
The service now passes request cancellation/deadline checks to the pack manager,
which already checks between inputs and within file hashing. No review approval,
identity validation, resource reservation or installation effect was bypassed.

On the corrected source, the visible review completed, showed no blockers and the
user-authorized normal background installation was admitted. Its installer job is
`component-setup-26079b82c327e59b03cc193a7c4155c299975128`.
HyperQwen model/task qualification remains pending; installation is not a pass.

## Focused verification and self-audit

- Meaningful before-fix evidence: valid long review hits the old five-second UI
  limit; cancelled/expired server requests continue into the next input.
- Final production code: 24 Python cases passed, with one stale runtime-preset
  count failing (8 expected versus the existing 16). Correcting only that stale
  expectation gives a separate one-case pass: 25 distinct passing cases in total.
- UI: 37 cases passed; the new test initially omitted an explicit confirmation
  matching its response fixture. The real identity check correctly refused it.
  Correcting that test alone gives a separate pass: 38 distinct passing cases.
- The first backend before-run used an incomplete fake manager; it is retained as
  a test setup failure, not regression proof. Corrected before evidence is separate.
- No successful unchanged suite was rerun. Counts above are split runs, not one
  full-file run on final test bytes. Production bytes were final for each check.
- All five source/test identities and preimages are listed in
  `pack-review-source-changes.json`. Unchanged lines preserve original endings.
- No routing, catalog, API contract, stored format or permission change.
- Offline ExL qualification initially counted a nonexistent event field; the
  verifier now joins successful calls to their exact prepared invocation hashes.
  The underlying live evidence and acceptance criteria were unchanged.

## Next and limits

Finish normal HyperQwen setup and one bounded worker trial with Sol leading and
Grok reviewing; then consolidate the wave's role/context outcomes, ratings,
remaining gaps and owned cleanup. No blind research retry, new cache policy,
Strata expansion or app build is needed. Failed small-model/research/coding-steer
results stay visible. C97's full shadow review was read and archived; it found no
new defect in C1010 and did not justify speculative search cooldown changes.
