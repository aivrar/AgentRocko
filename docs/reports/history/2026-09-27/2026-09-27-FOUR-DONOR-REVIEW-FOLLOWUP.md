# Four-donor review follow-up and handoff

**Current state: AR is stopped to prevent an incompatible automatic rollback after repeated normal-start health failures. Read R6 at the end of the detailed review and `normal-start-aborted.json` before relaunching. No rollback occurred.**

Updated 2026-09-27 local time (evidence folder uses 20260928 UTC).

Start with [the source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md), [detailed review disposition](artifacts/maintenance/four-donor-claude-review-followup-20260928/RESULTS.md), and [delivery operator notes](artifacts/maintenance/four-donor-final-delivery-20260927/OPERATOR-NOTES.md). They supersede activation-in-progress and pre-cleanup checkpoints. Claude's original report remains unchanged: `2026-09-27-CLAUDE-FOUR-DONOR-INDEPENDENT-REVIEW.md`.

- Confirmed R1A/R1B/R2/R3 repairs and the newly found browser frozen-array boundary fix are implemented and tested in working source. Five production modules changed. Original files, hashes, newline counts and unified diff are retained beside RESULTS.md.
- Five embedded fixture files were updated to match current product contracts. Eight affected tests pass across retained targeted results. The original installed candidate check and the mounted-Windows-source deadline failure remain failed evidence; no new installed qualification claim.
- The original combined image is installed, source/native identity passed, cold Media/UI passed, and native shutdown passed. New source fixes are NOT installed; no second build, hot patch or activation was performed.
- Seven selected creative packs plus 96 exact unshared cache files were removed. Cache reclamation alone was 30,169,149,440 bytes. Keep Qwen/projector, Kokoro, Whisper, media, shared files and all recovery backups. No VHD compaction.
- Qwen/projector loaded but image structured output failed. Layout validation was also broken in the installed image. Browser sessions closed and model route released; no inference service should be left for this test.
- Normal restart hit the guardian health deadline and automatically retried. The observer (exec 71465) and owned launch were stopped; `normal-start-aborted.json` is the final disposition. No additional manual launch. B10-02/B09-03 remain open unless actual readiness is recorded. The original replacement transaction is completed; do not replay it.
- Retained-state rollback to 082339 is unsafe for newly touched conversations because its 64 KiB reader cannot read the new ~71 KB policy events. Preserve the pre-upgrade backup. Do not claim rollback qualified.
- Remaining lower-severity findings P1-P4/O1-O3/O8-O9 are itemized with their exact work owners and evidence limits. B09-07 still needs an unavailable Apple/other-Unix native target.

Rules remain: direct assistant implementation; keep portable; preserve user data; smallest coherent changes; targeted tests, no repetitions of passing checks; no speculative architecture, no new model downloads/forks, no AR self-authorship, no per-edit builds. No production source edits by any other assistant are assumed. Source-of-truth ledger and generated views were updated and validated, with C095-C097 preserving source-versus-installed status.
