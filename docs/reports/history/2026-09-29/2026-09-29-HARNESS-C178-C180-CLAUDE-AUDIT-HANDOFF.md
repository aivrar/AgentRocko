# Claude audit handoff: C178-C180 workspace discovery

Please review this combined core-harness slice after C177. No app build, installation, activation, native compilation, download or UI changes occurred. Assistant changed the harness directly. No extra live run or full suite is needed for audit.

## Read first

1. [Results and limits](artifacts/maintenance/harness-workspace-discovery-20260929/RESULTS.md).
2. [Source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md), [canonical ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json), [harness intake](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md).
3. [Diff](artifacts/maintenance/harness-workspace-discovery-20260929/source.diff), [source fingerprints](artifacts/maintenance/harness-workspace-discovery-20260929/source-identities.json), [prior receipt chain](artifacts/maintenance/harness-workspace-discovery-20260929/source-chain-verification.json), saved `originals/` in that folder.
4. [C177 acceptance and discovery diagnosis](artifacts/maintenance/harness-c174-c176-audit-acceptance-20260929/RESULTS.md), based on your [C174-C176 audit](2026-09-29-CLAUDE-HARNESS-C174-C176-AUDIT.md).

## Review scope

| Receipt | Code | Main checks |
|---|---|---|
| C178 | New `workspace_file_listing.py`, dispatch in `workspace_experiment_application_services.py`, new listing tests | Current-copy metadata, same read authorization/lease, no content reads/hashes, traversal/result/count bounds, lexical continuation, cancellation, invalid paths, links and directory-change refusal. |
| C179 | `workspace_task_tools.py`, `mediated_application_services.py`, discovery table/mapping and policy version, API example/generated metadata, affected tests | Generic and typed access to the same action; no added effect/repository authority for limited workers; old catalogs remain exact; policy2.50/discovery37 only. |
| C180 | Read-only live evidence | Basenames-only inputs, real Qwen listing before exact reads, successful Grok tools but provider timeout without a verdict, honest blocked completion, unchanged copy, zero test runs, cleanup. |

All17 changed files (including the two new source/test files) are in the fingerprint manifest. `pyproject.toml` and prior recovery/wait code remain unchanged. Every unchanged line keeps its exact original ending. No after-test source or newline cleanup was necessary. The routing skill text is unchanged; the previous skill-version convention note remains for its next actual text change.

## Evidence index

Artifact root: `E:\AgentRocko\artifacts\maintenance\harness-workspace-discovery-20260929`.

- `final-targeted-tests.txt`:179 passing checks in126.17s. Includes workspace reads/edits/commands/permissions, old/new discovery, routing, context preview, recovery and API/example consistency. No full suite.
- `listing-tests.txt`: initial23 passes/one fixture expectation error. Parent had legitimate visibility; final test uses an unrelated capsule and separately proves parent access still works. No product fix was needed for that failure.
- `legacy-workspace-catalogs.json`:35/36 hashes match pre-slice saved modules. Earlier catalog tests retain their original pinned hashes. Three stale default35 assertions were corrected without dropping permission/compatibility checks.
- `lint-comparison.json`: no findings. The final new test file also passes lint after the fixture correction.
- `live_discovery.py`: one-time source qualification driver, not a rerun instruction. Copy/read preflight stays private; model task contains basenames only. Model roles/agents and bounds are supplied by the driver, so this does not prove spontaneous model-pool selection.
- `discovery180/qualification-verification.json`, `verified-tool-results.json`, `all-events.json`, `request-*.json`, exported worker text (no completed reviewer output exists), `initial-owner.json`, `observation.json`: inspect actual discovery, contents, review and completion. The first model input is checked for absence of the nested fixture prefix.
- `cleanup-verification.json`, `final-state.json`: independent ownership cleanup and stopped AR WSL, with user Omni/3060 preserved.
- `evidence-manifest.json`: hashes the evidence and this handoff. One-time recording/live scripts must not be replayed over existing state.

## Boundaries worth scrutinizing

Listing reports current paths/sizes, not baseline hashes or immutable inventory. It scans metadata under fixed bounds, reads no contents, and uses no cross-request cache. `after_path` is a lexical continuation, not a frozen snapshot token. Directory mutation during traversal refuses the observation; edits between pages require restarting discovery. A concurrent operation on the same copy can produce the existing busy response; do not claim parallel same-copy throughput.

The payload stays within32KiB, even when that shortens a requested page. It never returns an empty continuing page. Unauthorized callers cannot use listing to escape the existing workspace binding. Typed listing remains hidden from generic-only service workers; they use the generic action already covered by their workspace-read capability.

Broader B09-03 remains open for model-owned fallback, role fitness and useful mixed-team concurrency. After this audit, reuse the completed Qwen inspection and obtain only its missing independent verdict through an explicitly authorized backup reviewer. Then continue the measured role/fallback gaps. Do not rerun the successful worker or restart installation work for activity. Preserve portability, permissions, compatibility and targeted final-source testing. Record new audit findings in a new receipt rather than editing historical evidence.


## Actual live outcome and next action

The one live attempt qualifies the discovery feature, **not** end-to-end independent approval. Qwen found both nested paths through one listing and read both files fully (three successful tools; worker phase 77.955 seconds). Grok's typed listing, changes and two reads succeeded, but its provider timed out before a verdict (reviewer phase 202.769 seconds). No tool failed. The workflow stayed blocked and Sol reported that honestly. There was no configured backup and no second attempt.

`verify_qualification.py` checks this exact partial outcome, copy bytes, zero test history, source fingerprints and delivery. The earlier success-only verifier draft is retained as `verify_expected_acceptance.py` and was never executed. `qualification-check.txt` and `discovery180/qualification-verification.json` carry the actual result: discovery qualified, workflow acceptance false.

The current slice therefore leaves one specific qualification gap: obtain the missing review without repeating completed work. Offline evidence is exported here; the original isolated state is `/tmp/ar-repository-discovery180` in the stopped AR WSL distro, without saved login copies. Restoring that isolated test runtime and explicitly authorizing the backup reviewer belong to the next slice, not an automatic retry claim. No patch to timeout limits or extra guidance was made merely to force a passing run.

Independent cleanup shows no loaded LM Studio models, no credential copies and no owned processes. Only Omni WSL remains running, the 3090 is idle at 6 MiB, and the user's existing 3060 workload was preserved. No app build or installed modification occurred.
