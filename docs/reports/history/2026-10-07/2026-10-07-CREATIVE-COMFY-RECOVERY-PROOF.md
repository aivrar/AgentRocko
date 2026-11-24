# Comfy discovery and retained recovery proof: C731

The two mail findings are fixed in source. This is an offline repair slice, not completion of the larger creative qualification plan.

## Changes

- `supervisor_status` now adds a bounded authoritative `worker_inventory` with exact worker/instance IDs, state, generation, process presence and cleanup truth. It includes degraded and persisted workers even without an in-memory supervisor. Follow `next_worker_id` using `after_worker_id` while `has_more` is true; a page containing other worker capabilities can have no Comfy rows. The cursor is an H1 worker ID, not a secret or authority. Existing supervisor configuration rows and ready-only `instances`/execution resolution are unchanged. Unknown-stop help and the stop example explain this path.
- Each new managed Comfy job retains a reference to its exact worker generation after persisting its job and before any upstream submission. H1 records the verified stopped snapshot into those references in the same transaction as the stop. Heartbeat/command pruning cannot evict it. Multiple jobs hold independent references. At 4096 unresolved references, a new job is refused before native submission and its preflight resources are released; existing references and stopping remain available.
- Terminal results are saved before references are removed. The self-audit moved reference removal before H2 release: an interruption leaves active H2 ownership for the existing monitor to reconcile, rather than an unused proof with no active resource record. Corrupt, foreign, missing or unproven facts still fail closed. Old process/start-token and successor containment checks are untouched.
- The internal worker store advances from schema2 to3, with migration from1/2. No real installed database was opened or migrated. Older binaries cannot open upgraded schema3. Existing old jobs use the prior bounded journal fallback; lost historical proof is not invented or silently accepted. This closes future pruning for jobs admitted by the new source, not all past uncertain jobs.
- `scripts/test_api_examples.py` selects direct catalog consumers, example test modules and imported example helpers. Run `python -B scripts/test_api_examples.py -q` (normal pytest temporary storage is outside the repository); `--list` previews selection. Final selection26 modules. An initial overly broad40-module selection also followed unrelated fixtures; it has been tightened without rerunning passing cases.

## Verification and self-audit

- Initial focused run:38 passed,5 failed. All five were new test expectations: API collections are immutable, and reopening H1 deliberately demotes persisted readiness. Those fixtures were corrected; no production behavior was weakened.
- Final integration run:40 passed. After the later cleanup-order change, the33 affected resource/recovery cases passed again on final source. These counts overlap. Earlier unchanged H1/stop tests remain valid; no claim is made by adding overlapping totals.
- UI client:21 passed. No screen layout changed, so no browser/model/render run or new screenshot was needed.
- Changed sources/new tests pass Ruff; the already recorded E731 lambda in `comfy_application_services.py:375` remains unchanged. The full selected Ruff output preserves that baseline finding.
- Source proof checks preserve every unchanged line byte-for-byte, trace every original to the ledger and compare critical method ASTs. Ready-only execution, exact generation/PID/successor checks, journal replay/pruning, heartbeat, stop and keyset inventory behavior are unchanged. Six generated API outputs are reproduced against the existing schema set; all122 package members match. Only the stop example note changed;251 other examples are identical.
- Tests use isolated SQLite state and exact owned CPU child fixtures. No app build, install, activation, downloads, credentials, models, GPU work or native Comfy qualification occurred.

## Broader example diagnostic: explicit follow-up

The initial40-module selection ran399 tests in239seconds:388 passed and11 failed. This is not a green suite. These failures do not exercise the changed H1 proof or Comfy inventory paths, and the source-proof comparison confirms the cited example payloads are unchanged by C731.

Two apparent product contract/documentation mismatches need a separate focused correction:
1. `test_harness_request_discovery::test_workflow_examples_satisfy_exact_published_schema`: the existing music-video review workflow carries `project_evidence`, but its example fails the published request schema. Determine the exact schema/placeholder discrepancy before changing either side.
2. `test_orchestrator_read_discovery::test_workspace_permission_inventory_is_discoverable_but_still_owner_scoped`: runtime capabilities include `execution_grants`, while the published read-action enum omits it.

Six stale assertions need deliberate updates against their owning source changes, preserving behavioral coverage:
- `test_creative_recovery_guidance`: `history.operation_id` is now a valid field, so the invalid-field test accidentally invokes its deliberately failing stub.
- `test_creative_video_finish_examples`: expects the old word `supplied`; the current example names the exact native project record.
- `test_harness_request_discovery`: selects the last create-workflow example by action, then assumes the generic example's opt-in task-list default applies to the music-video example.
- `test_production_control_examples`: expected the old two-field continuation object before delivery facts were added.
- `test_vme_short_source_repeat_example`: pins new grants to old policy16 and its old text.
- `test_weighted_creative_examples`: pins new grants to old policy11 (current policy27).

The other three failures were two workspace fixtures requiring temporary storage outside the source workspace, and one implementation-graph refresh timeout in the archive test. The workspace test file (including its four companion cases) and the failing archive case were rerun with proper external temp storage:6 passed,1 failed in126seconds. The two workspace failures are resolved by the test setup; the index timeout repeats even alone and is not dismissed as a flake. See `test-example-rechecks.txt`. Nine distinct diagnostic failures remain (eight contract/assertion cases above plus the index timeout); do not count these diagnostics as product fixes or hide them by updating fingerprints.

## Reference and continuation

Read the archived main-coder230949 audit and independent231616 message copies in this packet's `auditor-incoming`; their read/archive receipts are included. The former's226 peer assertions are separate from producer testing. Neither original audit nor sealed C730 evidence changed.

The creative work plan and progress resume pointer now point here. C729's native active-stop/returned-ID result remains separate. Playback/perception, larger campaign/review/reuse, remaining modes and all CR01-CR10 are still open at their recorded scopes. No overall-completion or autonomous-learning claim.

Evidence: `artifacts/maintenance/creative-comfy-recovery-proof-20261007/manifest.json`.

