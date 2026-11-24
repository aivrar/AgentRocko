# Creative project-load help (C553)

A malformed vme.projects load now keeps its original error/code/status and adds the
exact nested named-project request, explaining that omitted project selects current.
It never corrects arguments silently or dispatches a rejected read. The change is only
on selector validation before authority.load; actual missing-project/storage errors
retain their behavior. No role, tool catalog, policy, limit, approval or authority changes.

Four regression cases cover the observed classes of misplaced fields, string project,
and current-plus-name selectors. They check valid named/current loads first, forbid
dispatch for malformed selectors, retain400/vme.invalid_request, require precise retry
help and verify unchanged saved project. The initial test wrongly compared raw storage
with the projected result; that failed before the intended check. Once corrected, all
four fail on the old diagnostic. All41 service tests pass on final source/test bytes;
ruff passes. Unchanged lines retain their exact endings.

The shadow auditor's0506 mail was read and archived unchanged. It independently confirms
the four native failures and canonical automatic completion. Its suggestion of new
versioned proactive schema help would need enrollment and catalog qualification. This
narrow error hint instead addresses repeated guesses after a refusal without that churn;
first-call discovery is not newly qualified. The fourth actual call omitted kind (which
defaults to current), whereas the test explicitly selects current; both refuse the name.

The saved C552 worker output contains a false subtitle count (eleven instead of ten).
Review continuation must include exact project evidence rather than treating that output
as authority. No production render or independent verdict exists yet. Next, save a300s
reviewer timeout in isolated settings via the normal UI API, source-only restart, then
continue the existing story/inspection. No installed settings, packaging or build change.
