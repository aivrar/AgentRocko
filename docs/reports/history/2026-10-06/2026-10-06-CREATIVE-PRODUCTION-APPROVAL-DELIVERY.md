# Fresh production approval preserves automatic completion delivery (C558)

C557 finished and played the saved robot video, but retained stage_auto_stopped
from an earlier stop, so its final chat notice was suppressed. Approve now uses
the same existing resume_enrollment checks as resume, after admission, current
review token, unchanged project, narration timing and bounded notes validation.
The refreshed intent and approval are saved together before launch.

Only a valid fresh owned Full auto origin can replace stopped/expired enrollment.
An active valid root is retained; old root/history is never reset. No new effect
authorization, tool/catalog/policy version, action limit, time limit or user grant
is introduced. Guided, foreign or unbound requests cannot create automatic Full
auto lineage. Invalid/stale/busy approval cannot enroll or clear a stop. Existing
producer and independent reviewer meanings remain separate.

Tests reproduce the stopped flag remaining true on the old code and, separately,
expired approval pausing instead of rendering. Native canonical sends on the fix
finish the fixture's saved project, preserve inputs/review/project receipts, and
deliver its completed-stage notice without repeating generation or rendering.
Active-root retention and rejection gates are covered. The58-case production/stage
and reliability run passes on final product bytes in148s. Only three test lines
were subsequently split to satisfy Ruff E701 while the run was active; complete
test AST comparison proves executable equivalence. This is not claimed as tests
running on identical final formatting bytes. No unchanged suite was rerun for that
formatting. Final Ruff passes; original failed lint log is retained.

One initial test-helper error is disclosed: its expired clock called deadline_unix_ns
inside time.time_ns, recursively calling itself and causing capability.unavailable.
It was fixed to capture the deadline first. Only that failed expired before-case
was rerun on unchanged old product code; it then reached the real paused-state bug.
The other stopped before-case already reached the intended failure. All logs remain.

Self-audit: enrollment is a context/ownership change after real approval, not a
background renewal. Earlier cancellation signals still bind their saved root and
cannot latch a newly enrolled task. Final effects keep original exact finite checks.
No completed C557 record was modified or rerendered to manufacture a completion
notice. The actual source UI still runs the prior loaded code and shows that
finished video; this fix needs a source restart and later live qualification.
No build/install/activation/download, credentials, guardian or unrelated runtime
changes. Typed native-read evidence transfer, independent perception/listening,
skill reuse and remaining engine/placement coverage are still tracked in the plan.
