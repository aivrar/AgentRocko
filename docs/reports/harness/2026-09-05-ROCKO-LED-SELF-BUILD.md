# Rocko-led build and Grok role qualification

Status: the first Rocko-authored bootstrap repair is installed and tested.
The broader self-build and browser work remains incomplete. Chris requested
Rocko perform self-build work while the external assistant observes, verifies
and debugs it. No local models.

## Findings before restart

- The first Grok main-agent browser inspection returned a permission cancellation
  after reporting that no MCP application tools were connected. It did not
  inspect or build anything. The UI incorrectly labelled it Response complete.
- The canonical model-tool log advertised zero tools from a 65-tool catalog
  because native CLI harnesses own their tools. Keep this native ownership;
  injecting the AR tool protocol would conflict with the current directives.
- The installed Grok CLI discovers the exact AR MCP server configuration, but
  reports projectTrusted=false. Its native log recorded stopReason=cancelled,
  cancellationCategory=PermissionCancelled, and modelId=grok-4.6. This is not
  proof of a model-quality failure or a completed application-tool inspection.
- `_grok_result` accepts the cancelled provider document as a normal result.
  Rocko's OpenRouter-backed lead was tasked with authoring that repair first.
- Rocko initially guessed nonexistent implementation filenames, then proposed
  an invented function signature after only hashing the real files. Those
  attempts were rejected. After explicit bounded source reads it produced a
  closer patch, but local exception imports would shadow globals and break
  malformed-result handling. It has not been applied.
- The sealed candidate interface currently accepts whole-file replacements
  of at most 4096 characters per file. The actual native CLI module is about
  45 KB. A bootstrap patch and a sealed/promoted product build must be reported
  separately; no candidate or promoted build exists for this repair yet.

## Delegated implementation and independent review

Use the OpenRouter GPT-4.1 worker/main route and Grok CLI reviewer route via
`artifacts/qa/chat-canvas-20260904/launch_rocko_build_team.ps1` and the normal
native launcher. Have Rocko create/run `rocko-cli-cancel-repair-01` with the
existing `smoke_scout` worker and `smoke_finch_reviewer` independent reviewer.
The assignment supplies the exact current function and exception signatures,
requests a corrected function and focused tests, and forbids live source writes.
The assignment is `self-build-task-05.json` in the same evidence directory.

Chris reported a power outage and system restart, explicitly instructed that
the outage not be investigated, and authorized restarting processes and resuming.
The first relaunch was 2026-09-05T09:11:57Z (launcher PID 10536). The assignment
had reached durable chat as `chat-1cff18ad-d9b8-450b-a043-007693a59c73`, but the
delegated operation had not been created. That exact stale turn was closed
through the normal cancellation service before a new assignment was submitted.

One old provider activity retained a `cleanup_required` lease, preventing new
admission. The external debugger verified its binding was older than this WSL
boot, that it was the exact interrupted operation, and that it had no live
tracked process. Rocko's `confirm_activity_stopped` authority finalized the
expired reservation; no database rows were edited directly. Broker integrity
then showed zero active or cleanup-required leases, processes and activities.
This is a manual recovery observation, not proof of automatic restart recovery.
`previous-boot-reservation-recovery.json` retains the exact receipt.

Rocko's main agent then created and ran `rocko-cli-cancel-repair-01`. The
OpenRouter worker produced output SHA-256
`b480d3525377d53f2b3f059c33b6178828477468b21bc1fbf4c7e04296fbd202`.
Grok independently approved that exact artifact in review output
`90757e298fc3dd7f1f2a03ca8ed46a06104d291fb5748c58ae003773917bd6c2`.
The main agent read the saved output pages and returned the result. This proves
the product's worker/reviewer/result-return path with Grok in the reviewer role.
It does not prove live MCP action parity or that Grok executed the proposed tests.

## Applied repair and verification

The exact worker-authored `_grok_result` function was extracted from its
hash-verified output, checked against the unchanged original function, and
applied externally with whitespace normalization. It now rejects
cancelled/canceled and failed/error terminal states before extracting content;
the existing canonical cancellation/error handling receives the exception.
Normal stop/end_turn/length/missing-status behavior remains supported.

Grok missed defects in the original test proposal: unsupported `finish` fields,
try/except cases that could pass without raising, and invalid exception-field
assertions. Rocko's next test draft also invented replacement helpers. Those
drafts were rejected. Rocko produced four corrected test functions using the
real existing test helpers; those exact functions were appended to the test
module. These attempts show why review alone is insufficient qualification.

- Before the function repair: 17 regression cases failed, 10 passed.
- After repair: all 49 native CLI cases passed; five existing fabric cancellation
  cases passed separately. Total 54 distinct Python tests, not cumulative with
  earlier audit passes. Ruff passed for the changed source and tests.
- Installed CPython 3.14.7 passed 25 adapter cases using fixture process output,
  with zero model calls and all temporary prompt files cleaned. Pytest is not
  installed in the lean product runtime; it was not added merely for this check.
- Installed adapter SHA-256 matches the workspace:
  `07b4c6e743848a290a59710bbe35753559143b7e721513ab335d3f30b3233254`.
- The final normal launch began 2026-09-05T09:32:53Z, launcher PID 6540, using
  OpenRouter GPT-4.1 main/worker and Grok CLI reviewer. No portable was promoted.

Files: `src/agent_rocko/native_cli_provider.py` and
`tests/foundation/test_native_cli_provider.py`. Evidence includes
`rocko-tests-before-repair.log`, `rocko-tests-after-repair.log`,
`rocko-cancellation-fabric-tests.log`, `installed-grok-repair-check.json`,
`repair-worker-output.json`, `repair-grok-review-output.json`, and the retained
Rocko-authored code/test drafts. The final feedback prompt returns these results
to Rocko's durable conversation and asks it to verify the current source.

The final handoff completed in 12.4 seconds with one real source-range read.
Rocko verified the installed change and retained the external test outcomes and
remaining limits in its conversation. `rocko-repair-handoff.json` and
`rocko-led-final-ui.json` retain the reply. The native app is open on Rocko chat,
with no draft or active turn; `rocko-led-final-resources.json` confirms zero active
leases, cleanup-required leases, tracked processes and activities.

## Remaining work

- Native Grok MCP project trust/permissions and live connected-tool behavior.
- Native MCP mutation/install/orchestration parity without replacing native
  tool or compaction ownership.
- A bounded candidate-edit contract usable for small edits inside large files.
- Honest recovery controls for unresolved chat after restart; the current UI
  disables Send and provides Refresh, but did not expose the existing exact
  cancellation recovery action for the orphaned turn.
- Automatic reconciliation of provably previous-boot provider activities, and
  clearer resource-admission errors instead of generic model/tool failure.
- Browser optional package/graph qualification and the broader creative work.

Evidence remains in `artifacts/qa/chat-canvas-20260904/`:
`grok-main-browser-audit.json`, `rocko-cancellation-repair-03.json`,
`rocko-cancellation-repair-04.json`, `rocko-cancellation-repair-05.json`,
and the exact prompt/approval files. The earlier attempts are retained failed or
incomplete attempts; only the later explicitly described checks passed.
