# C995: useful local concurrency, steering limit, and boundary fixes

The larger harness operation continues. No distro build, installation or
activation occurred. S4 ran the C993 production source; the following fixes
were applied only after both workflows and their notifications ended and the
event export was captured. The source app then shut down through its UI.

## What the live run proved

An ordinary request asked Sol 6.1 to build a small shared-bill library, make a
task list, use local workers, test and independently review. The operator supplied
the fixture and a finite grant, not an implementation or prewritten workflow.
Dense Qwen 27B ran on stock llama.cpp with two actual 32K slots split across the
3090 and 3060. No weights were downloaded or rebuilt.

- Two local workers implemented money parsing/formatting and bill splitting.
  Their work overlapped for 155.70 seconds; the saved individual provider calls
  overlap for 135.56 seconds. This proves useful concurrent requests, not GPU
  kernel overlap or a speedup against an identical serial baseline.
- A dependent local worker ran the exact approved command once: all eleven
  original tests passed. Original test hashes are unchanged. The process
  containment receipt confirms cleanup and no source-workspace modification.
- Grok independently inspected the actual saved files and test receipt, then
  approved their exact hashes. The completion was delivered automatically.
- Sampled Windows CPU peaked at 49.3%; physical RAM peaked at 57.5%, leaving at
  least 29,190,025,216 bytes available. These are 80 samples, not continuous peaks.

`money.py`: `81cf5b65cd96d38c17237b19bf2d2bddcc4d4fd3f36de4c5c92c568bc2665952`.
`split.py`: `c74a30da2bbf83c8f8b0d83098cf3fb39afc8c86c53da8bba6d5473f924a192c`.
The initial Sol turn suffered a native CLI terminal error after delegation;
the already-started local workflow survived. The underlying provider cause is
unknown. Do not count this as a completely clean initial lead turn.

## What steering exposed

The one planned user change requested an optional rotation index and tests.
AR treated that message as a separate task origin. Full auto did not authorize
control of the earlier workflow. The operator approved two exact pause calls:
the first contained an unsupported rationale field; the model corrected it for
the second. By then the base workflow had finished, so pausing it was refused.

The lead correctly preserved the base work and created a linked extension. But
the new origin had no edit/test grant. The worker's write was refused, no
extension edits were saved, tests/review did not run, and the lead reported the
block without claiming success. The original grant still showed 2/12 writes and
1/8 tests used; it was neither renewed nor adopted by model-written instructions.

Thus S3 has a useful concurrency pass for this profile. S4 autonomous steering
does not pass. A bounded, host-recorded task continuation is the next design
target; simply auto-approving arbitrary prior-workflow controls is inappropriate.
The frozen extension oracle was not run against an extension that was never
written. No operator edited the model's files.

Completed calls across the base, steering and two notifications: Sol 33,
Qwen 16, Grok 3, plus one failed Sol call. Saved aggregate prompt counts are
1,846,522 / 141,282 / 95,209 respectively; output counts 9,261 / 5,874 / 7,146.
These counts include resent context and are not billing or cache-miss estimates.
The planning/steering overhead is still too high for a small task.

## Source corrections and checks

The full C83/C84 shadow letters and reports were read, hash-ACKed and archived.

1. Context preview and creation now count the filtered mandatory workspace
   read/edit/test schemas in the initial minimum. A discovery-only fit can no
   longer admit a new task that cannot fit those prerequisites. Preview reuses
   the same definitions without duplicating them; limits and grants are unchanged.
2. A conflicting child completion receipt no longer prevents the parent's saved
   native Stop reaching its operation. The shortcut is limited to a nonterminal
   native operation with existing descendants and durable cancellation intent.
   Strict descendant/receipt validation resumes after the native stop; corrupt
   receipts remain immutable and rejected, and no completion is fabricated.
3. Remote Stop invalidates an earlier activity read before posting cancellation.
   A stale transcript cannot re-enable another Stop. The UI disables Stop while
   cancellation is pending and resumes bounded observations after success/failure.
4. An existing mounted-approval test fixture lacked the imported sibling grant
   panel. Its missing stub was added; real approval handlers/assertions are unchanged.

Targeted qualification covers 59 distinct Python cases and 116 distinct UI
cases across the logs below, not the sum of overlapping reruns. Three preflight
cases, the real nested receipt/cancel case and the UI race fail before correction.
A separate ten-tool-turn 16K/8K test passes on C993: mandatory test discovery
already survives real file-result archival, without more authority or context.

The first cancellation patch unnecessarily marked a childless pending operation
active; an existing test caught that. It was narrowed to actual descendants, and
the final six affected cancellation cases pass. The first UI patch blocked the
duplicate action but left the old Stop-enabled display; the final 109-case run
passes after fixing that display. The unrelated four mounted-approval failures
were the missing test stub, and all four pass after its correction.

Final focused runs: 22 preflight/context/new-nested cases; 35/36 related cases on
the first patch, followed by six affected cases passing on final cancellation
bytes; one crowded-context case; 109 client/activity cases; three background
feedback cases; four mounted-approval cases. No claim that every earlier test
ran again after an unrelated final edit. Unchanged line endings are verified.
No routing policy, tool definitions, grants, record formats or dependencies changed.

Operator-only setup mistakes are retained: a UI command used `op` instead of
`kind`; the overlap helper initially grouped worker calls by their shared stream
instead of their accepted base-request fingerprint; one exact-byte patch assumed
CRLF in an LF region and failed before writing. A test command continued after
that failed patch, so its old-code log is not final qualification. These are not
AR defects. The corrected evidence uses exact accepted-request identities.

## References / next work

- Roadmap: `2026-10-12-HARNESS-EFFICIENCY-AND-SWARMS.md`.
- Packet: `artifacts/maintenance/harness-swarms-20261012/checkpoint-C995/manifest.json`.
- `s4-final-result.json`, `s4-qualification.json`, `s4-final-export/`: exact files,
  review, telemetry, 526 new events, 160 new blobs. All 2,972 earlier events are
  exact prefixes; all 202 stream chains validate, with no missing artifacts.
- `s4-cleanup.json`, `ui-commands/s4-browser-cleanup.result.json`: source generation
  absent, ports 10228/18535 closed, model absent, browser clean with zero leftovers.
- `operator-ui/s4-final-visible-outcome.json/.png`: DOM and viewed screenshot.
  The screenshot's viewport was scrolled to an earlier task-list message; the
  DOM and saved transcript contain the final blocked-extension report.
- `shadow-C83-fixes/`: saved originals and diffs; `shadow-C83-ack.json`,
  `shadow-C84-ack.json`: exact complete-report acknowledgements.
- Test logs: `c83-boundaries-after.txt`, `c83-related-final.txt`,
  `c83-cancel-final-bytes.txt`, `crowded-retention-before.txt`,
  `c83-stop-final.txt`, `c83-related-ui-final.txt`, `c83-approval-fixture-final.txt`.

Next: make legitimate user steering inherit only an explicitly selected task's
remaining bounded authority; qualify one justified continuation without repeating
the base work. Continue the remaining research/reviewer/model gates, measured
efficiency work and final scorecard. Installer I/O accounting remains open under
C81. No universal 10/10 or installed-app qualification is claimed.
