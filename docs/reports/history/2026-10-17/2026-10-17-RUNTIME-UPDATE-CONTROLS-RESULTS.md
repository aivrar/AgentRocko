# Runtime update controls: source completion

2026-10-17. Follow-up to [the readiness audit](2026-10-17-RUNTIME-UPDATE-READINESS-AUDIT.md). Receipt C1227.

AR now has a shared update inventory, explicit mid-session CLI updates, durable native-engine installation, progress/cancellation, and completion feedback. This is source-only work; the app/distro was not rebuilt or delivered.

## What changed

- Settings > System > Runtime updates lists all 19 local-engine catalog entries and both LM Studio SDKs. Existing Claude SDK/Codex/Grok update observations remain available alongside them. Installed, AR-offered and public upstream identities are separate. A changed default-branch commit is explicitly not a claim of a newer stable release.
- Upstream checks use fixed official repository/package URLs, two concurrent requests, source deduplication, bounded responses/deadlines, a twelve-hour healthy cache and a one-minute retry cooldown. Failed checks retain their last successful result. The browser reads saved state every fifteen seconds, coalesces requests, stops while hidden/closed, and deduplicates notices across navigation/reload.
- Users or approved model calls can request one to three exact portable CLI updates without restarting AR. The existing staged updater, compatibility probes, reader locks, busy/deferred activation and resource-owned processes are reused. Existing calls keep their current release.
- Native engine installation now has a background admission path bound to the exact reviewed bundle. A contained worker owns installation and its version probes; cancellation stops that process group. Active-engine replacement and normal installer recovery checks remain enforced. Existing Python component packs keep their own durable setup path.
- Background runtime/setup outcomes can be delivered as host evidence to the initiating chat after the turn releases. No model is called merely to poll or announce completion. Delivery is idempotent across an append-before-receipt crash. Manual requests use saved status and App notices.
- UI controls show elapsed work, indeterminate progress, long-operation warnings, cancellation, saved outcomes, and record removal that preserves installed packages. Eight API examples describe the exact requests. Six API contract files regenerate identically.

## Intentional boundaries

This does not install arbitrary repository HEAD, auto-upgrade shared Python/JavaScript dependencies, or silently rebuild an inference engine. New upstream code still needs a qualified recipe/artifact or reviewed source/runtime delivery. All currently offered engine packages declare no source build; existing review shows any dependency/runtime blocker. SDK bundle updates remain a reviewed delivery. Other work can continue within admitted resources; an engine being replaced must be idle. These controls do not promise spare RAM/CPU or make a busy runtime replaceable.

No scopes, approval policy, Full auto permissions, routing policy or tool-definition generators changed. The six recorded policy/tool input files match their prior receipt hashes. I did not claim a new exhaustive catalog reconstruction.

## Verification

- Final new-behavior file: 11 passing Python cases, including exact replay, altered-request rejection, owner checks, cancellation/shutdown, restart without effect replay, stale native review, fixed source URLs/cache retries, service bindings, worker entry-point validation, exact child environment, and release of a never-started resource admission.
- Chat completion integration: two cases pass; the related twelve component-setup cases pass. These also run in the broader selection; overlapping totals are not added.
- Broader Windows selection: 86 passed and 11 failed. Eight failures were Linux-only updater behavior, and all 15 cases in that updater file subsequently passed on Linux. The remaining three failures reproduce with pre-slice modules: one outdated native-component list and two old workflow-approval fixtures. They were not product regressions and were left unchanged. Later two served-UI integration checks pass, including the complete JavaScript import graph.
- Linux process-group cancellation regression: one passed. The version-probe descendant inherited the installer's group and was stopped before resource release.
- UI selection: 206 passed. The later Settings integration test increased that selected union to 207 distinct passing cases; the final eleven-case Settings file passed after its final edit. These numbers are not additive.
- Changed Python source passes Ruff. Unchanged lines in all 18 modified pre-existing files retain their original line endings. Thirteen new files are included, for 31 source/test/contract changes in total. Source changes, originals and final snapshots are indexed in the evidence packet.

## Visible UI and real maintenance

AR's own governed Playwright runtime opened visible Edge against an isolated source app. No real account profile, model load or model call was used. The source test composition used existing installed dependencies, disabled startup software downloads, and selected the new source native worker explicitly. It did not bypass package review, installer locks or H2 process ownership.

- The real public inventory check completed through the UI. A separate initial 17-source check had transient errors; retrying only its five failed sources took 2.26 seconds and left all 21 rows with a known identity. Healthy sources were not requested again.
- The UI downloaded, verified and activated Grok CLI 1.0.62 in isolated test state in 4.294 seconds. Navigation to Home and back worked while it was downloading. Removing its request record left its installed version present. A late Cancel correctly returned the already-completed result; this is not claimed as a live download-cancellation qualification.
- The UI admitted and completed installation of the qualified stock CPU llama.cpp b10621 package in 7.285 seconds using its existing verified 15.5 MiB archive cache. No model ran and no engine was compiled. Installation receipt: `install-a3da7e07f57bfcbc22f86c5e2d156c5f99bde67b338911b8`; transaction: `tx-364170c56b084a6dbc81ff7cb4078026`.
- UI screenshots were inspected. The update form, job states and notices were usable. Native outcomes and process logs, including failed attempts, were exported before shutdown.

The live run caught and corrected missing served-asset entries, dropped Settings dependencies, a wrong worker import and stripped AR environment paths. Final regression coverage also caught the incorrect pre-dispatch release call. Two host-only refinements after the successful native run (explicit cache-root forwarding and fenced pre-dispatch release arguments) were checked on final bytes in targeted tests; the identical installation was not repeated solely for them.

## Setup mistakes and evidence limits

Final custody checking found one pre-existing unrecorded deletion: the unused `modelsWorkerTone` helper was already absent before this task. Its exact C1126 recorded baseline and actual task-start snapshot are both retained, with a separate inherited-baseline diff. This task preserves that code; the receipt discloses the inherited delta rather than silently claiming authorship.

The first Windows run used external-drive temporary databases, producing slow flushes and unsuitable short fixture joins. It was stopped; SSD temporary state resolved that setup problem. Initial UI control guesses and stale packaged asset snapshots caused failed automation actions. Later automation selected only observed controls and stopped at missing prerequisites. A blocked review after changing download permission was correctly refused; a fresh exact review was required. All these failed attempts remain identifiable in the UI command history and saved logs.

The isolated source app used tmpfs state to avoid repeatedly testing external-drive journal latency. Whole-app UI shutdown ended that fixture distribution and cleared tmpfs before the planned post-shutdown database backup. Earlier exported job documents, native process logs, screenshots and browser journals survive, but no post-shutdown broker database snapshot is claimed. Durable replay/restart is covered by the targeted disk-backed tests and by source-app restarts before final shutdown.

Cleanup: the source app and browser exited, their port is closed, the browser reported zero workers/resources, scoped temporary directories were removed, and the idle test AR distro was stopped. The 3090 read 0 MiB / 0% GPU; the 3060's desktop allocation was untouched. No global model/library was deleted, no credential copied, and no installed app was upgraded.

## References

- [Complete packet](artifacts/maintenance/runtime-update-controls-20261017/REPORT.md)
- [Source/test/contract list](artifacts/maintenance/runtime-update-controls-20261017/source-changes.json)
- [Self-audit](artifacts/maintenance/runtime-update-controls-20261017/SELF-AUDIT.json)
- [Cleanup](artifacts/maintenance/runtime-update-controls-20261017/CLEANUP.json)
- [Successful live outcomes and retained failures](artifacts/maintenance/runtime-update-controls-20261017/ui-state-third-native-outcome.json)
- [Evidence manifest](artifacts/maintenance/runtime-update-controls-20261017/evidence-manifest.json)
