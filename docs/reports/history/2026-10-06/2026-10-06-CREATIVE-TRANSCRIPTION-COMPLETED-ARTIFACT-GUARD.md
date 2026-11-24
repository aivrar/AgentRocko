# C640: verify the completed transcript before clearing its private backup

Recorded the C637/C638 shadow review. It closed all three C636 cleanup findings and identified AR-C638-01: a fresh recovery command could trust a completed transcript pointer after ACK failure even if the artifact had subsequently gone missing. The shared guard now verifies actual blob hash/size, media type/producer, original operation/job/audio ancestry, wrapped operation ID, canonical raw result SHA/size and bound settings before completed-result reuse and every acknowledgment. A bad artifact refuses recovery/ACK without rerunning inference or changing the original history/private retention. Settlement-race reuse takes the same path. Exact recorded command replies remain immutable.

Six damaged-artifact regressions fail on C638; an intact control passes. All25 completed-artifact/recovery cases pass on final source, and Ruff/unchanged line bytes are clean. The staged25-case run is not added again. Its byte-identical implementation was applied only after C639's source process and browser stopped; the final run uses the actual imported source module. Test setup corrections and initial failures are retained.

No scope, policy, routing, tool catalog, API contract, dependency, build or activation change. This closes the source ACK guard; natural ASR completion and live canonical recovery remain unqualified. Next fix the native extraction provenance collision exposed by C639, then continue the creative task. CR01-CR10 remain in progress.

Shadow reference: shadow_auditor/2026-10-07_C637_C638_owned_ASR_recovery/OWNED_ASR_RECOVERY_AUDIT.md. Evidence: artifacts/maintenance/creative-transcription-completed-artifact-20261006/manifest.json.
