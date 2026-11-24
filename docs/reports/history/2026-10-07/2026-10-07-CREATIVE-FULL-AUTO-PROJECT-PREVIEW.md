# C746: remove the observed Full auto project-preview pause

C745 paused on application.vme.projects production_preview even though its existing observe alias and service handler are read-only. That handler validates the production, builds a project in memory and returns dry_run; it neither saves the project nor starts generation. New request-grant policy28 adds only this action to the mixed project tool's automatic allowlist. Guided requests and saved policies1-27 retain their old behavior. This changes no tool availability, capability scopes, route catalog, model budget, destructive lifecycle permission or service handler.

The regression case fails on old source. Four new cases plus83 relevant existing permission, lifecycle, owner-budget and workflow-context cases pass on the exact candidate:87 total,324.52seconds on this machine. The executed candidate module and new test bytes are identical to the files subsequently installed in source; no after-test content edits. Ruff passes on final source/test.81 historical contexts (versions1-27 at three bounds) and9 old action/lifecycle maps compare exactly; policy28 retains policy27's guidance. The new action still consumes a finite grant slot, exact replay does not consume twice, exhaustion/revocation refuse, and Guided mode still asks. Unchanged source line endings are preserved.

The running app was kept on old bytes throughout C745 and stopped cleanly before applying this fix. No build, installation, activation, model call or live policy28 pass is claimed by this receipt. The source tree contains one authorization-module change and one new regression-test file. Do not rerun the successful suites merely because the tested bytes moved into their final paths.

Next live continuation must use GPT6.1Sol and the saved Night Signals Short project. C745's Grok inspector timeout and operator full-document navigation remain explicit; neither is erased by this source fix. Use real in-app navigation while a turn is active. Keep independent review bounded to the actual saved revision, avoid recreating assets, and distinguish assistance from one-prompt completion.

Evidence: artifacts/maintenance/creative-full-auto-project-preview-20261007/manifest.json.

