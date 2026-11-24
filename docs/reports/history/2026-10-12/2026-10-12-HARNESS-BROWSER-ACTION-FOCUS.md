# C1030: exact-target browser form actions

AR's browser could type into the wrong input when a native modal was open.
The saved pre-fix native Edge probe asked to fill a background input; Playwright
returned success, left that input empty and inserted the text in the modal's
focused input instead. A background click was already refused safely.

The driver now focuses and verifies the exact live target before fill, press,
select, check or uncheck. If the target cannot receive focus, it refuses before
issuing the form action. The verification follows nested open shadow roots and
uses the target's owner document. The remaining action timeout subtracts the
focus-check time. Permissions, public contracts and tool catalogs are unchanged.

Validation is in `artifacts/maintenance/harness-browser-modal-action-20261012/`:

- Before: both new modal fill/press regressions fail against C1029.
- After: 28 targeted tests pass: six native action cases plus 22 runtime cases.
- An explicit pytest fixture re-export then resolves lint-only fixture warnings;
  the six native cases pass again on that final test file. These are overlapping
  runs, not 34 different tests. Final F-class lint passes.
- Native Linux Chromium 148 / Playwright 1.60 independently refuses fill and
  press behind the modal, leaves both fields empty, and permits the real dialog
  input. Browser closure is clean. This is a no-model probe, not an app task.

Self-audit: the guard uses browser focus, not inferred dialog DOM order or a
union of open dialogs. Focus redirection handlers are refused before typing;
slotted/nested-shadow controls and legitimate selectors/checkboxes still work.
Unchanged source lines retain their exact endings. The Linux source fingerprint
matches the final production file. No app build, model load or permission change.

Limits: focusing can invoke ordinary page focus handlers. This is not an atomic
transaction against a page changing after the check. The snapshot still does not
label implicit native-modal backdrop controls disabled; that distinct finding
remains open. No all-browser/iframe or installed-app qualification is claimed.

C111's full letter and linked report were read and fingerprinted. It independently
supports R10's accepted known-source parallel run and R9's blocked disposition;
it does not qualify arbitrary-source research, coding or universal small-model
ability. Its seven carried findings remain scoped individually. C1028-C1030 are
being nominated together for the next focused shadow review.
