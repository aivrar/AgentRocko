# C793: direct generation cancellation and early cache cleanup

The actual MiniCPM stream completed, but its intended cancel could not be clicked: Cancel remained disabled until the user separately refreshed operation status. The button now permits the current exact generation request while that request is pending, even before a status read. It still delegates cancellation to the existing server identity/authorization checks, never aborts the generation HTTP request as a substitute, and remains disabled for terminal/indeterminate results and concurrent operation actions. No automatic retry or additional polling was added. A just-starting reservation may still return a truthful server error; the UI does not claim cancellation without confirmation.

The existing UI regression was tightened to cancel directly without Refresh: it fails before, then passes with the fix.42 relevant UI/client tests pass on final source. Native cancellation needs the ordinary source/UI restart and one live attempt; the earlier789-event completed stream is not a cancellation pass.

Shadow reply023621 and its complete combinedC788-C792 report were fully read, then the exact reply archived with hashes. C788-C792 boundary acceptance is recorded, without combining overlapping test counts. SA-CACHE-01 is fixed: remember the validated CAS path before reference or mkdir work, so the existing finally can advise that finished input even if those early stages fail. One real-driver reference-failure test fails before and all5 cache cases pass after. Original install failures still propagate, final projections are excluded, no files deleted. The helper wording now correctly says no explicit fsync; kernel DONTNEED is advisory and may attempt writeback.

Manual cache advice had cooled the installed views as well as redundant inputs. It is distinct from automatic source behavior, which excludes those views. Actual C791 cold weights took242s and C792 warm weights about5s; no controlled universal speed ratio or automatic-hook native acceptance is claimed. No Windows-host pressure sensor was added, so that broader resource gap remains.

Current C792 MiniCPM textREADY, existing narration transcription and one stream have succeeded. Speech failed on legacy KV-list/current-Llama compatibility and remains under repair; no speech pass. No routing/catalog/grant change, appbuild/install/activation or download. This receipt is source-only for the two follow-ups. Full creative queue continues.

Evidence:artifacts/maintenance/creative-omni-pending-cancel-20261008/manifest.json.

