# C508: deliver admitted producer renders after a lost response

Shadow follow-up PR-F01 is fixed in source. Producer dispatch now enrolls the
confirmed saved render in a finally path, even if admission response or producer
receipt saving fails. Lookup uses the saved attempt ID and owner. Confirmed
absence is not enrolled; uncertainty cannot authorize another render. The origin
is the original persisted conversation event, never the later recovery request.

Both regressions fail on old source, then all 25 targeted producer-recovery and
real render-observer cases pass on final source. In the new cases the observer
finishes its startup scan before admission. A prepared reviewed title project is
admitted through the real durable render runtime with the existing native-process
stand-in. Lost response/state save pauses the producer, but one media notice reaches
the original chat without resume/restart, a second render or a model call. This is
transport/admission integration coverage, not live rendering or perceptual review.

AST and unchanged-line endings pass. Earlier narration, render retry and review
gates remain. C505/C506/C507 and earlier sealed packets are untouched. CLI composition
freshness is recorded in C506, superseding the older C505 hash cited by the shadow
follow-up. No app build, install, activation, GPU work or download. The running
source app still uses previous imports until the planned source restart.

AR-C05 remains partial: awaiting-review/paused-stage automatic continuation is
still open. Final admitted-render delivery does not imply independent approval.
Evidence: artifacts/maintenance/creative-producer-delivery-20261005/manifest.json
Follow-up: shadow_auditor/2026-10-05_production_reliability_followup/PRODUCTION_RELIABILITY_REVIEW.md
The creative operation continues with stage delivery and affordable discovery.
