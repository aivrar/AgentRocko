Current combined audit/resume: [C137-C139 handoff](2026-09-28-HARNESS-C137-C139-CLAUDE-AUDIT-HANDOFF.md). This C137 snapshot is retained as evidence.

# Harness C137: validated capsule creation admission

2026-09-28. Source complete and ready for bounded independent audit.64 relevant checks pass;2 catalog assertions also fail against saved pre-change code. One live comparison confirms duplicate creates spend no slots, then stops on a separate native CLI protocol error. All owned processes/model/credentials cleaned; AR WSL stopped. No app build/install/activation/download.

## Read first

- [Canonical scorecard](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md), [ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json), [harness intake](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md).
- [C137 results](artifacts/maintenance/harness-capsule-create-admission-20260928/RESULTS.md), [source review](artifacts/maintenance/harness-capsule-create-admission-20260928/SOURCE-REVIEW.md), [plan](artifacts/maintenance/harness-capsule-create-admission-20260928/PLAN.md), [diff](artifacts/maintenance/harness-capsule-create-admission-20260928/source.diff), [identities and newline checks](artifacts/maintenance/harness-capsule-create-admission-20260928/source-identities.json). Saved originals in the same directory's originals/ tree.
- [Claude C134-C135 audit](2026-09-28-CLAUDE-HARNESS-C134-C135-AUDIT.md), [C136 acceptance](artifacts/maintenance/harness-c134-c135-audit-acceptance-20260928/RESULTS.md), [C135 handoff](2026-09-28-HARNESS-C135-CLAUDE-AUDIT-HANDOFF.md).
- Broader harness research: [side_auditor/START_HERE.md](side_auditor/START_HERE.md), [findings map](side_auditor/FINDINGS_MAP.md).

## Problem and implementation

C135 reserved a child ID before validating the create fields/conversation kind. The invalid request permanently fingerprinted that ID, blocking corrected retries; existing IDs could also consume slots. Claude confirmed this in C136.

1. src/agent_rocko/orchestrator_application_services.py removes that early reservation. Existing host lineage and management checks remain; a host-only creation-admission callback passes the original full payload to the journal at publication.
2. src/agent_rocko/durable_agent_graph.py adds a private before-publish callback to capsule creates. Under the existing graph execution lease, validate graph events, capacity, collision, parent state and CAS before admission. New creates call admission before context initialization/publication. Exact graph replay is checked by append_command before the callback validates its already-recorded task reservation; replay writes no graph events.
3. src/agent_rocko/orchestrator_fabric.py passes admission and context initialization through that validated boundary. Plain create retries reuse original host-generated timestamp/revision, while full graph command equality still rejects changed requests. Capsule/grantee validation remains intact.
4. src/agent_rocko/conversation_branches.py completes conversation kind/fields/source and workspace preflight before new admission. Existing conversation replays check the original task reservation too. The callback is not part of the conversation identity. Source/context preparation remains bounded, with no model calls.
5. src/agent_rocko/workspace_session_bindings.py extracts the existing ownership/receipt/release checks for reuse by read-only validate_session_binding and the transactional bind. The actual bind repeats validation under BEGIN IMMEDIATE. Concurrent post-admission state changes still fail safely and retain the reservation.
6. src/agent_rocko/workflow_delivery_journal.py adds require_existing for completed replays. A completed capsule without an exact existing reservation for this task cannot acquire a new slot. Uncertain writes retain reservations; exact fingerprint equality and root limits stay unchanged. No refunds or historical-reservation edits.

Audit the boundary ordering and exact-replay paths, including sharing and conversation initialization. No public schema, routing, permissions or dependency changes. All unchanged lines retain their original LF/CRLF bytes; mixed-ending files were edited locally, not normalized. Root pyproject and installed files untouched.

## Verification

New tests/foundation/test_capsule_creation_admission.py uses real application/graph/journal stores with a fixture lineage resolver.13 cases pass;9 demonstrated the prior defects. Cases cover invalid/corrected create, existing ID, exact/changed retry, graph-write interruption, last-slot/concurrent duplicates and invalid workspace fork. This fixture tests admission, not a new proof of origin resolution.

Adjacent suites50pass;1workspace interruption case needed its injected failure moved to durable graph append, then passed alone. The analogous conversation interruption fixture was updated before that run. Both still prove prepared context/binding survives and exactly recovers from interrupted publication.2 catalog assertions fail identically against saved originals (discovery31 vs34 and stale legacy hash); neither changed schema is involved, and pins were not blindly refreshed. Ruff only flags an identical preexisting memory-read lambda.64 distinct passes total; no full suite or repeated successful suites.

## Live outcome and cleanup

One fresh natural137 comparison; byte-identical driver and owner prompt from C135. Supplied Sol-medium owner, Qwen3.8-27B16K worker and Astra-medium reviewer. Owner chooses tools/plan; one worker, one repair round,360s workflow/480s observation/12local-call bounds. Driver state /tmp/ar-repository-natural137. No operator rescue/retry.

Owner attempted duplicate worker and reviewer creation. Both failed correctly and retained ZERO capsule reservations, unlike C135. It also pursued unavailable application.contracts.read. Then provider turn8 failed invalid_tool_protocol/native CLI tool response is not strict JSON, before workflow creation. Diagnostic process returncode0,694stdout/210stderr bytes; no raw rejected assistant message/session retained. Root cause remains unconfirmed.0Qwen inference, edits, tests or review. This is not a Qwen failure, successful C135 command qualification, or autonomous coding success.

[Verified saved outcome/cleanup](artifacts/maintenance/harness-capsule-create-admission-20260928/natural137/observation-verification.json), [CLI metadata](artifacts/maintenance/harness-capsule-create-admission-20260928/natural137/cli-failure-diagnostic.json). Canonical/copy fixtures unchanged;0resources/activities/processes; exact model unloaded and credentials removed.78.876s load-complete to cleanup. AR WSL stopped; user LM Studio and unrelated Omni unchanged. Installed guardian remained stopped.

## Resume after audit

Next bounded item: diagnose the native CLI structured-response failure and current recovery handling from retained metadata/code/focused fixtures. Determine cause before another live run; no permissive JSON scraping, guessed output repair or relaxed tool authority. C135 live command path still needs qualification after that blocker. Repeated nonexistent tool discovery and recreating supplied agents are observations to examine only if material to that cause; do not expand into an unrelated orchestration redesign.

C137 source fix is ready for audit; no need to rebuild the app. Broader B09/B10, historical startup timeout and installed/native guardian qualification remain open. Size/portability work remains deferred.

## Persistent rules

Assistant repairs harness directly, not AR self-building it. Speed is King, Quality is God. Small complete robust changes; no speculative refactors, side quests, unnecessary model matrix or repeated successful tests. No app packaging/install/activation without permission. No downloads/new runtimes in this slice. Keep installed guardian stopped until C129/C132 native fixes are qualified/delivered; do not replay old activation/build drivers or alter guardian-state. Preserve source line endings and unrelated edits; dirty Git is not the baseline, use saved originals/receipt hashes. Leave user LM Studio and unrelated WSL alone; clean up only owned state. Grok near quota. Keep findings and failed evidence honest in the canonical ledger. Historical scripts are one-shot evidence, not instructions to rerun. Stop after sufficient scoped verification.
