# Completed production notice recovery (C559)

The shadow auditor's 06:21 finding is real: C558 repairs future approvals but
cannot recover the already-completed C557 robot video. Completed resume previously
did nothing; the scanner skipped its saved stop flag and approve rejected it.

The existing resume action now admits completed notice recovery through the same
owner/origin/Full auto/root/deadline checks as existing continuation. A missing
automatic intent is refused. Only a validated intent can clear the stop flag;
active valid enrollment is retained. A completed record never calls _launch.
The scanner and notifier still enforce finite turn/effect budgets and saved
occurrence deduplication. Revoked grants cannot be silently replaced.

Seven new native integration cases cover stopped, expired and active completed
recovery, exactly-once notification, no child replay and unbound/foreign/revoked/
guided refusal. They use canonical chat sends and an actual completed fixture
render. The stopped case fails on unchanged C558 at the retained stop flag.
All seven pass on final source/test bytes in37.78s. Five existing resume/admission/
expired-origin cases pass in17.79s. Final Ruff passes; unchanged line endings are
checked. The earlier58-case C558 suite is not rerun because its approval branch
is unchanged.

Self-audit: no new tool, policy, catalog, scope, authorization, render retry or
budget renewal is introduced. Existing immutable project/review/render/child
receipts and prior root history are preserved. Recovery is an explicit owner
request, not a background clearing of cancellation. Repeating an already
delivered active completed checkpoint invokes no new model or render.

The running source process still has pre-C558/C559 Python loaded. Live UI recovery
is next and remains unqualified here; no C557 live record was manually edited.
The finished20s video and its measured playback/loudness evidence are unchanged.
Narration word accuracy, typed raw-read evidence transfer, perception/listening,
skill reuse and remaining creative coverage stay open.

Small operator helper errors during discovery are retained: a guessed speech
route opened Home, and two guessed helper/source paths were absent. No effect
ran on those attempts; the actual Create > Speech > Operations & Transcribe UI
was then inspected. No build/install/download/activation, credential copies,
guardian operations or unrelated runtime changes.
