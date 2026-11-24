# Creative example failure repairs: C732

All nine failures left by C731's broader diagnostic are resolved. This is a focused source/contracts/test repair, not another build or completion of the larger creative qualification plan.

## Changes

Two public contracts were incomplete:
- The public workflow request schema omitted the existing project_evidence selector used by the music-video review example. It now copies that exact field from the supported discovery 61 typed request. Missing change tokens, invalid revisions and unknown fields remain rejected. Native project capture and permissions are unchanged.
- The public orchestrators.read action enum omitted execution_grants, which its runtime already supports. The enum and generated manifest/OpenAPI now include it. Runtime authority and handler behavior are unchanged.

Six stale test expectations are repaired deliberately:
- Invalid Comfy history: operation_id is now supported. The test sends an actually unsupported field, proves the handler never runs, and checks the useful error without echoing the supplied value.
- Music-video review: tests name native_project.record and its exact artifact hash instead of expecting the obsolete word supplied.
- Generic task-list default: selects the generic example by its stable ID, and separately verifies the music-video example intentionally opts into a task list.
- Production continuation: checks the original enrollment flags plus the current delivery record's schema, production/root/request IDs and exact project revision/change token. No-notice cases remain covered.
- New short-source grants: expects the current policy and exact current guidance, while retaining earlier-policy hash coverage. Checks the actual 32 KiB combined context limit rather than an obsolete 8 KiB suffix limit.
- New weighted grants: expects the current policy; historical policy text/hash and replay/reload checks remain intact.

The ninth failure was the archive-enrollment fixture scanning the entire source tree during capability reconciliation. That scan repeatedly exceeded its 120-second limit. The test now uses refresh_source=False, as startup and existing fixtures do, and a guard fails if indexing is attempted. It still verifies archive results, permissions, versions and catalog behavior, plus the explicit deferred-refresh reason. No indexing production code, limits or exclusions changed; this does not claim a full repository index now succeeds or is faster.

## Verification

All 89 distinct targeted cases now pass, with final relevant bytes covered across three runs:
- Initial 58-case run: 57 passed and 1 failed in 24.59 seconds. The one failure was a stale secondary assertion in the newly corrected invalid-history test; it was fixed.
- Supplemental 37-case run: 36 passed and 1 failed in 25.49 seconds. The one failure was the exact OpenAPI enum baseline, which needed the intentional execution_grants addition.
- Final 2-case run: both corrected assertions pass in 1.65 seconds. The invalid-history case also passed in the supplemental run. Overlapping cases are counted once; a collect-only union confirms 89.

The packet preserves both intermediate failures. No whole-suite rerun occurred. The archive file is in the initial group, whose total duration was about 25 seconds rather than the previous archive case alone timing out after two minutes. The time saved is avoided test setup, not a measured app speedup.

Ruff passes on changed source/tests, with the final two assertion edits checked separately. The unchanged native project evidence tests also pass. Source self-audit confirms:
- All 46 shared typed request templates remain byte-equivalent after generating the public schema; no saved catalog/policy change is introduced.
- Workflow request schema differs only by the existing project_evidence field; the API action change is only execution_grants.
- The full generated contract package reproduces against its existing static schema inputs. Three generated files change.
- Every unchanged line in all 14 changed source/test/contract files keeps its exact bytes and line ending.
- Indexing, orchestration runtime, authorization, project evidence capture, production service, examples and pyproject.toml match their recorded versions.

Evidence provenance: 12 of 14 original files match earlier ledger receipts. Two existing test files had never appeared in source_changes: test_harness_request_discovery.py and test_orchestrator_execution_archive.py. Their exact pre-edit originals are captured as first recorded baselines. They are not new files, and no earlier verified fingerprint is claimed. Report and progress pointers are recorded separately from the 14 implementation/test/contract changes.

## Scope and reference

No app build, package, installation, activation, browser run, model call, GPU/WSL work, download or credentials were needed. No new screenshot is useful for these schema/test-only changes. The previous C731 packet remains sealed and unchanged; its nine follow-up failures are closed by this receipt rather than rewriting its history.

The larger creative CR01-CR10 gates remain at their recorded states. Playback/perception, campaign/reviewer flow, remaining modes and skill reuse are separate work. This repair does not qualify installed-app behavior or change existing Comfy recovery caveats.

Evidence: artifacts/maintenance/creative-example-failure-repairs-20261007/manifest.json.

