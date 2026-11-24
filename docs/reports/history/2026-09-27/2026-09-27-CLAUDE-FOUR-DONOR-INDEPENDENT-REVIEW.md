# Claude independent review — four-donor delivered batch (C045–C094)

Date 2026-09-27. Reviewer: Claude. This is a review only. No production code, ledger, scorecard, guardian state, frozen source, candidate build or delivery script was changed. No build, install, activation, download, model load, restart or UI driving was performed. Reproductions live in `artifacts/maintenance/claude-four-donor-review-20260927/`.

Scope: the "other half" of the four-donor source of truth. Audit 3 covered C013–C044. This review covers C045–C094 as frozen in `artifacts/maintenance/four-donor-final-delivery-20260927/source/` (manifest `02d9f1e3…`), compared against `port19-final-readiness/source/`. It also covers the queued storage-cleanup helpers.

## 0. Immediate flags (startup, data loss, destructive cleanup)

1. **The queued pack cleanup has already stopped itself. Nothing was removed.** At 19:51, `continue-storage-cleanup.py` ran `check-installed-identity.py`, which exited 1, so `remove-creative-packs.py` never ran.
   - The only mismatch is `config/product/native-host-build-receipt.json`: installed `5e7b37b0…`, frozen source `74273e1d…`.
   - This is expected. `packaging/build-portable.ps1:289` copies the tested native build receipt over that file at staging, and `5e7b37b0…` equals `build/windows-host/native-host-build.json`.
   - Everything else matched: the installed-state SHA is preserved (`a2db40f6…`, revision 41), all 31 component rows are present, and the host exe SHA matches.
   - This is a helper false negative (finding R5), not an image defect.
   - Both helpers are write-once (`assert not OUT.exists()`). A retry therefore needs new receipt names. Do not delete the failed receipts.
2. **No destructive defect found in the removal path itself.**
   - The confirmation digest equals the server's `component_pack_lock_sha256` for all seven packs (verified).
   - None of the seven has an installed dependent, and they do not depend on each other.
   - Rows are kept as `status: "absent"`.
   - CAS deletion is reference- and lineage-aware.
   - None of the seven locks contains audio, image or video files, so a byte-identical Media Library item cannot be taken with them.
   - The package download cache (about 30.7 GB) is untouched by design.
3. **Stored-data compatibility (R4) is relevant if activation acceptance fails.** The new build writes `routing.policy.bound` events of about 71 KB. The previous build rejects events over 64 KiB. Rolling back to `20260926-082339` while keeping retained state would make every conversation used by the new build unreadable there.
4. No startup blocker found in the reviewed code. The live native start took 8,784 s (2 h 26 min; see O9).

## 1. Method

- Mapped delivered files to receipts through `work-ledger.json` `source_changes` / `added_source_files`:
  - 144 C045+ production files; about 11k changed lines once line-ending-only differences are ignored, plus about 9k lines in new modules.
  - Separated out my audit-2/3 fixes and pre-existing behavior.
- 23 delivered new production files appear in **no** ledger receipt (O8).
- Read in full or all added lines: artifact staging/budget/archive/categories, speech cache, hosted media (runtime/worker/transport/service), workspace commands/run worker/file edits/materialization cleanup/session release, Comfy extensions (inventory/publication/acquisition/worker), Comfy preview, Comfy model bindings, creator production, VME speech runtime, VME project import (checked against donor `bridge_project.py` field precedence), VME encoder selection plus the render diff, workflow revisions and orchestrator schema, harness settings/bootstrap/native CLI/runtime temperature, event-store diff, completion-delivery diff (D2), pack upload (D3), TTS acknowledgment (D1), native `storage.cpp`/`main.c` diff, `qemu_ssh_capture.h`, product-services wiring, and the Canvas attach diff.
- UI: scanned all new panels for timers, global listeners, abort controllers, object URLs and `innerHTML`.
- Checked that audit-3 X1 (address fallback) and X4 (staging removal) survive in the delivered source. Both are present.
- Ran only two isolated reproductions plus one size measurement. No suites were rerun.

## 2. Confirmed defects

### R1 — Saved-media budgets and interrupted-import staging block imports product-wide (Medium-High / Medium)

Scorecard **B07-07** (C074/C077). Its closure is overstated on these points.

**R1A: any configured budget breaks TTS, Comfy, VME, render and export imports.**

- Where: `src/agent_rocko/artifact_budget.py:68` and `:128`.
- Trigger: the user sets any total or category budget in the storage panel, then any producer that stages its own temp file in the shared `temporary/` folder imports. Affected producers:
  - TTS (`.tts-import-*`, `tts_application_services.py:937`)
  - Comfy outputs (`.comfy-output-*.part`, `comfy_workflow_runtime.py:2576`)
  - VME renders (`vme-render-*.mp4` and `.work`, `vme_render_runtime.py:1412`)
  - finished media (`.media-output-*`)
  - export bundles (`.export-*.zip`)
  - VME and media audio
- Actual: `_reservations` counts every non-`.import-` entry as "untracked". `_check` then refuses every import with "Untracked import files prevent quota accounting; inspect interrupted imports", including the producer's own import. The interrupted-import review shows 0 candidates and 1 unreviewed entry, so the user has no in-app remedy other than removing the budget.
- Expected: other owners' temp files do not affect CAS budget admission.
- Evidence: `repro_budget_untracked.py` / `.txt` case A. A TTS-style `put_file` fails with a 10 GiB total budget.
- Smallest fix: only treat ImportStaging's own names as untracked, e.g. `unknown = [n for n in entries if n.startswith('.import-') and n not in paired and n not in owners]`. Apply the same filter in `artifact_staging._inspect` so the review count agrees. Add a test where a TTS or Comfy import runs with a budget set; the current tests use `put_bytes` only.

**R1B: one crash-truncated owner record blocks every CAS import, even with no budget.**

- Where:
  - `artifact_staging.py:89-95`: the owner JSON is written without flush/fsync before the lock is taken.
  - `artifact_budget.py:72-73`: malformed records raise.
  - `artifact_staging.py:135` and `:203`: malformed records are "unknown", never candidates.
- Trigger: WSL is terminated (host reboot, `wsl --shutdown`, guardian replacement, power loss) shortly after any import starts. That can leave a 0- or 1-byte `.import-*.owner` file (ext4 delayed allocation).
- Actual: every later import fails with "Import reservation is incomplete". This covers generation outputs, screenshots, TTS, uploads and model imports. The storage budget panel errors too. The interrupted-import review lists the file as unreviewed and cannot clear it, so only a shell fix works.
- Expected: an unlocked, malformed owner is provably abandoned. It is reviewable and removable, and does not block admission.
- Evidence: `repro_budget_untracked.txt` case B.
- Smallest fix:
  - `os.fsync(descriptor)` after writing the record.
  - In `_reservations`, skip or count malformed owners without raising when their lock can be taken.
  - In `_locked_owner`, return a candidate row for an unlocked owner whose record is empty or invalid, including its paired `.tmp` identity if present.

### R2 — D2 residual: one damaged workflow record still halts all completion delivery (Medium)

Scorecard **B01-03** (C046).

- Where: `workflow_completion_delivery.py:353-355` (`_deliver` → `_halt_delivery`), reached from `deliver_one` at `:407` (`validate_workflow`) and `:420` (`_evidence` → `read_correlation`).
- Trigger: a workflow whose config no longer matches its root reservation, a damaged root journal, or an integrity error in the owner session's correlation events. The C046 scan does not call `validate_workflow`, so such a record passes the scan.
- Actual: the exception reaches `_deliver`, and `_halt_delivery` sets the whole service to `failed`. No workflow is delivered until restart, and the same record halts it again after restart. Scan-level isolation (the D2 fix) does not cover this path.
- Expected: pre-dispatch validation failures are isolated per record, just like scan damage. Halting stays reserved for ambiguous post-dispatch failures.
- Evidence: code path. `notify` failures are already converted to terminal delivery states (`:523-537`), so the uncovered exceptions are pre-dispatch only. Not executed; it would require composing the runtime.
- Smallest fix: in `_deliver`, catch `HarnessEventStoreIntegrityError`/`ValueError`/`TypeError` raised before `update("delivering")` (for example via a small marker exception from `deliver_one`). Record them with `_record_scan_damage(("workflow", id), error)` instead of halting.

### R3 — A saved `cleanup_required` production makes every later shutdown "incomplete" (Medium)

Scorecard **B03-06** (C061).

- Where: `creator_production.py:458`.
- Trigger: any production record left in `cleanup_required`, for example because owned Speech worker cleanup was unconfirmed once.
- Actual: `shutdown()` raises on every app shutdown, even when no production thread exists in this process. The distro receipt becomes unclean and `DistroShutdownIncomplete` is raised (`distro_containment.py:1329`), with an ERROR log. This continues until the user resumes or forgets that record. It can also trip clean-shutdown gates such as the upgrade's old-native-shutdown step.
- Expected: shutdown reports whether this runtime stopped its own work. Persisted records that need attention surface through status/UI.
- Evidence: `repro_production_shutdown.py` / `.txt`. Idle shutdown raises "Production stopped, but owned resource cleanup still needs confirmation".
- Smallest fix: return the count of `cleanup_required` records in the shutdown result, and raise only if this process's thread is still alive. (VME Speech and hosted media already follow that pattern.)

### R4 — New routing-policy events cannot be read by the previous build (Medium; stored-data compatibility)

Scorecard **B03-01** / **B10-03**.

- Where:
  - `harness_routing.py:21` (128 KiB catalog bound) and `:931` (v2.41.0)
  - `harness_event_store.py:28` (129 KiB `routing.policy.bound` allowance)
  - `model_harness_runtime.py:1635` and `:1980`: written at session init and on policy rebind.
- Measured: the default policy is **70,966 bytes**, above the old reader's 64 KiB `_event_from_row` bound.
- Trigger: the new build initializes or rebinds any session (existing 2.37 sessions rebind on use). If the image is then rolled back to `20260926-082339` with retained state, those streams fail integrity reads there. A halted delivery scan cascades in the old build.
- Expected: either the format is readable after downgrade, or the one-way format is recorded and the rollback plan accounts for it.
- Smallest action now: record in B10 that retained-state rollback past this build is unsupported for streams the new build has touched. Keep that in mind before any rollback decision during this activation. A code change (storing the catalog by hash in a side blob) is not needed for delivery.

### R5 — Pre-cleanup identity helper rejects a build-generated file (Low; helper only; fail-safe)

Storage reduction, B10-04.

- Where: `four-donor-final-delivery-20260927/check-installed-identity.py:16` compares every frozen `config/` row, including a file the builder replaces (`packaging/build-portable.ps1:289`).
- Actual: the cleanup stopped (see §0.1).
- Expected: compare that one file against `build/windows-host/native-host-build.json` (`5e7b37b0…`).
- Fix: exclude that path from the frozen comparison and assert it separately.
- Both helpers refuse to run if their output file exists. A retry needs new output names (for example `installed-identity-2.json` and a new progress file) and must keep the failed receipts.

## 3. Suspected risks and performance (not reproduced)

- **P1 — Manual pack-file finish is 3× I/O under a global lock (Low-Medium performance).** Scorecard B02-05 (C046 D3 fix).
  - Where: `component_pack_acquisition.py:1027-1062` and `vme_media_upload.py:254-282`.
  - For up to 8 GiB per file, `import_local_blob` hashes the upload, copies it, then hashes the copy.
  - This all happens while holding the upload store `_lock`, a SQLite `BEGIN IMMEDIATE` on the uploads DB, and the acquirer lock plus the cache `component_execution_lock`. Other uploads' chunk/status calls block and can fail with busy errors.
  - `.uploads` sits under the same `cache_root`, so a verified `os.link`/`os.replace` would do one pass and avoid holding the transaction during the copy.
- **Canvas workspace attach can leave an unreferenced CAS copy (Low).** Scorecard B03-05.
  - `canvas_authority.py:1614` captures the file before references are prepared. If `apply` then fails (stale revision, storage error), the captured artifact has no reference.
  - Non-media types are outside the Library retention scan, so the copy is invisible (bounded by workspace file size).
  - Fix: capture under a short retained reference that the Canvas reference replaces.
- **Budgets count Model Hub CAS artifacts as "other" saved media (Low UX).** Scorecard B07-07.
  - Direct-URL model downloads import into the CAS (`model_hub.py:884`, `application/octet-stream`) and count toward the "saved media" total and "other" budget.
  - A modest total budget will refuse multi-GB model imports with a saved-media message. C077 says model storage is outside this budget.
- **Workspace run history cap is global (Low).** Scorecard B03-02.
  - `workspace_commands.py:308` counts runs across all experiments, while history and removal are per experiment. Run rows and logs are not removed when an experiment copy is removed, so stale runs consume the shared 128 slots until removed one by one.

## 4. Known limitations and observations (no defect claimed)

- **O1 (B07-01): "Auto" acceleration effectively means CPU unless Check encoders ran within 5 minutes.** The encoder cache is in-memory, lasts 300 s (`vme_render_runtime.py:1046`) and is cleared on restart. "GPU" is refused without a fresh probe. This is safe (no silent GPU claim) but likely surprising.
- **O2 (B06-03): extension limits.** Enable/disable, removal and rollback hash the whole extension tree, capped at 4096 entries and 256 MiB (`comfy_extensions.py:17-18`). Acquisition caps the zip at 32 MiB and each file at 16 MiB. Extensions that download models into their own folder at runtime become un-toggleable and un-removable in the app. Documented bounds, not a defect.
- **O3: line endings changed in delivered files.** 47 changed production files went (mostly) LF→CRLF, 1 went CRLF→LF, and 15 new production files are CRLF (tests excluded). This is functionally harmless for Python/JS/JSON/CSS, but conflicts with the "preserve file line endings" directive. Do not mass-normalize now, because that would change hashes after the build.
- **O8: provenance gaps.** 23 delivered new modules are absent from every ledger receipt's `source_changes` / `added_source_files`:
  - `artifact_budget`
  - `comfy_extension_{acquisition,dependencies,verification,worker}`
  - `comfy_model_catalog`
  - `hosted_media_*` (×5)
  - `workspace_{commands,run_command,run_worker}`
  - `ui/comfy-model-search.js`, `ui/hosted-media-panel.js`
  - `packaging/distribution/*` (×8)

  The last group is **my** portable-distribution foundation from the previous session. It is inert and nothing imports it (verified), but it was frozen into this build without a receipt. The other 25 unreceipted files are the pre-existing audit-2 source-only backlog.
- **O9: cold start.** Native start took 8,784 s. That is the guarded replacement with retained-data backup/restore, not normal startup (the earlier observation was 133–141 s). Cold Media afterwards: list 532 ms, detail 806 ms, no page errors (`installed-media-timing.json`). This supports B08-01 but does not by itself close the cold-launch concern.

## 5. Verified sound (checked, no change needed)

- **D1 (C046):** TTS temp jobs are acknowledged only after CAS publication and a durable operation link. The acknowledgment is SHA-checked against the current output and invalidated on edit. Cleanup ages from the acknowledgment. This applies to all audio import callers (timeline Speech and production go through `tts.synthesize`).
- **D3 (C046):** manual pack upload publishes straight into the verified acquisition cache, with no hidden CAS copy (see P1 for performance).
- **L1/L2/L5/L6/L7 repairs present.** L3/L4 dispositions are reasonable.
- **Hosted media (C076):** no POST replay. The `submitting` phase is persisted before the billable call. Restart marks jobs `indeterminate` or `import_failed`, never resubmits. Uploaded provider files are deleted in `finally`. Removal is retry-safe (`ensure_reference` / `remove_reference` are idempotent). `submit` is an external-effect tool.
- **Workspace run/debug and edits (C081/C082/C092):**
  - Autocommit connections; exact run-ID replay; never re-runs interrupted work.
  - Owned logs with identity checks.
  - Compare-and-swap edits with no links, `.git` or traversal.
  - One owned staging file per experiment.
- **Comfy extension publication and rollback (C087–C089):** journaled with a pending marker; recovery never deletes either tree; rollback and discard are review-hash gated. Purge is resumable. Acquisition never executes extension code, refuses links and special files, and cleans its staging.
- **Comfy preview (C047):** bounded readers and sockets are always closed. AR completion does not depend on the Comfy websocket, so reusing the `clientId` does not hijack completion.
- **Creator production and VME Speech (C060/C061):** stable operation IDs and idempotency keys. Uncertain jobs are never resubmitted. The background context has its own deadline.
- **VME project import (C059):** field precedence matches donor `bridge_project.normalize_project` (in_time→start→in, out_time→end, timeline_start→start_at, per-track legacy layout).
- **Workflow revisions (C066):** new workflow ID; the source must be terminal with resources clear; exact suggestion hashes; no repeats.
- **Settings (C064/C065):** Codex/Grok flags were checked against captured `--help` and the config reference. Temperature is plumbed through the environment into every native request.
- **Event store (C070):** full per-event verification is kept; only the shared session identity is reused per read.
- **Native (C062/C069):** the WebView control is cache-only (`Network.clearBrowserCache`), local-origin checked, and holds only a weak callback owner. The setup log tail fix counts blank lines. The SSH capture has one deadline and kills/reaps the child.
- **UI panels:** timers are cleared, global listeners removed, requests aborted on dispose, and no `innerHTML`.
- **Media paging (C051):** row-value keyset paging with a non-null name coalesce, consistent with the Python ordering check.

## 6. Completion claims versus evidence

- Receipts C045–C094 consistently label source-only work and name the B10 dependency. No receipt claims installation. C093 (real gated HF download and resume) and C094 (build plus three profiles) match their receipts (`build-result.json`, `qualification-progress.json`).
- **B07-07** was closed with "safe cleanup of ownerless CAS temporary crash leftovers" and "quotas". R1A/R1B contradict both for the cases shown. Reopen or annotate.
- **B01-03** was closed on D2. R2 shows the isolation is scan-only.
- `delivery-progress.json` is now `installed_acceptance_ready`. That is readiness for the B10-04 checks, not their result. B09-03, B10-01, B10-02 and B10-04 remain correctly open, and B09-07 remains blocked.

## 7. Not reviewed

- `comfy_placement.py` planner internals (structure only).
- `comfy_private_supervisor` and `comfy_workflow_catalog` diffs, C052/C054 finished-media runtime and contracts, `audio_composition`, `media_inspection`, C053 recipe/curve modules, and the `ace_step_loaders` changes.
- `omni_application_services` and `tts_api_server` C045/C046 hunks beyond D1 and my X-fixes.
- `agent_profiles` (C063), C071/C072 self-build and qualification binding, and `conversation_branches` C079/C080 details.
- JS diffs beyond the lifecycle scan; native `qemu_backend*.c` diffs.
- No UI, native or suite reruns; nothing installed, live or loaded; no UI driving.

## 8. Reproductions and files

- **New files (my directory only):** `artifacts/maintenance/claude-four-donor-review-20260927/repro_budget_untracked.py/.txt` (R1A, R1B) and `repro_production_shutdown.py/.txt` (R3). Both run on Windows host Python against the frozen delivered source. Their temporary stores were removed afterwards.
- **Changed files:** this document only. No production, test, ledger, catalog or native change.
- **Flags:**
  - Native code: none.
  - Dependencies: none.
  - Catalogs: none.
  - Stored-data compatibility: R4 (one-way routing-policy event size).
- **Unresolved:** R1–R5 and P1 await Codex. Do not treat any of these as installed or fixed.
