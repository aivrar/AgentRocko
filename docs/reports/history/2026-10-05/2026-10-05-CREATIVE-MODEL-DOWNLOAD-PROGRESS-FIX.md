# C500: model downloads keep visible progress

Browsing repository files at the existing download refresh tick used to stop
future refreshes, while the downloads kept running. The same timer now retries
after the busy metadata read. No new timer, worker, download or authority.

Search, repository info and download review now allow 30 seconds for the
backend's existing 20-second remote read. Local status reads remain 10 seconds.
The source UI was reloaded and subsequent repository browsing/review worked.

The new deferred-response regression fails before the fix; all 57 tests in
model-workspaces.test.mjs pass on final source. It verifies that repository
browsing is not aborted, progress resumes and the timer stops when complete.
Self-audit verifies recorded predecessor hashes and unchanged line endings.
No app build, installation, activation or unrelated change.

The three optional native Wan5B weight downloads are now complete, acquired
through visible AR search/review/download inputs. Binding and a small typed
Comfy video plan are next, not yet a video-quality or autonomy qualification.

Source evidence: artifacts/maintenance/creative-comfy-wan5b-20261005/source-manifest.json.
