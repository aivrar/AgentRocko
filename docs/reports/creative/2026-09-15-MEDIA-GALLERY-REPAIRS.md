# Media Gallery repairs and AR prevention

The user explicitly requested Codex to perform these repairs directly. This replaces
the audit's earlier plan for AR to author the gallery fixes. Source396 contains the
gallery repairs from394/395 plus the package correction and early qualification
check. Native197, guardian171, routing2.32 and discovery24 are unchanged.

## Repairs

- **A393-M1:** page, detail and text-preview reads use their own controller identity.
  Selecting during Refresh no longer invalidates the page response. Text preview
  and detail can complete in either order. Suspension resets verification busy state;
  an old request cannot reset the busy state of its replacement. Batch progress is
  cleared when its reads are aborted.
- **A393-M2:** page-search and organization drafts are retained separately from
  applied filters. Redraw preserves input, focus/caret and the batch disclosure.
  Editing does not automatically apply the server-side organization filters.
- **A393-M3:** the browser uses complete generated Unicode16 casefold data from
  the same Python interpreter as the backend. Locale-dependent lowercase is removed.
  This is a28,145-byte static module with a reproducible generator, not a handwritten
  special-case list, dependency download, network service or normalization bypass.
  Tests compare every nonidentity casefold mapping, whitespace, and real backend
  German/Greek/NFC previews. Review/revision validation remains strict.
- **A393-M4:** tags and collections use one label per line. Existing commas stay
  inside the label. Field limits are derived from the existing contract, including
  separators, so maximum valid label lists fit in the editor.
- **A393-M5:** a reviewed submission keeps its command ID through an uncertain
  failure and retry. Editing/reviewing a different submission resets that identity.
  Existing backend replay and revision checks remain intact.
- **A393-M6:** batch metadata preparation uses at most four concurrent reads, a
  shared30-second deadline and cancellation. Inline progress updates a small status
  element, rather than redrawing the whole editor for every item. Cancel aborts the
  pending reads. The final preview and write remain atomic backend batch operations.
- **A393-M7:** unavailable controls use neutral disabled styling and a not-allowed
  cursor. Explicitly busy controls use a progress cursor. No toast was added.
- **A393-H1:** provenance retains the journal hash check and one complete sealed-tree
  verification per page, eliminating the duplicate whole-tree scan.

Two nearby lifecycle/input consequences were included in M1/M4: a suspended
verification could retain a busy display, and fixed text-field limits omitted room
for separators in maximum-size lists. Regression coverage now includes both.

## What AR can prevent and correct

The existing qualification engine could execute useful regression tests; the old
gallery tests mainly covered new wording and isolated callback behavior. They did
not exercise the surrounding request lifecycle or the Python/JavaScript boundary.
This was a coverage weakness, not evidence that a model retry or larger reasoning
budget would repair the UI automatically.

`test_media_integration.py` now runs the complete gallery renderer with controlled
asynchronous transports and a small DOM fixture, the real ArtifactClient, real
backend preview fixtures, and bounded batch-helper tests. It covers request overlap,
draft/caret/disclosure preservation, suspension, label round trips, retry identity,
concurrency, pre-cancellation and deadline cleanup. These tests are installed in
AR's existing self-build suite and run on later candidate qualifications. No new
agent role, orchestration framework, retry loop or extra model invocation was added.

The harness now tells authors/reviewers which behavioral coverage exists and calls
out overlap, drafts, cancellation, lost-response recovery and client/backend
agreement. Passing copy assertions must not be presented as complete UI integration
evidence. Actual rendered UI evidence is still required separately.

These checks catch recurrence of the covered cases. They do not prove every future
change correct: independent review still has to assess test relevance and any change
to existing coverage. No claim of universal unattended correctness or10/10 follows.

## A393-H2: installation exposed a packaging gap, repaired396

The new MJS regression helper worked in the sealed source tree but was omitted from
the Python package because setuptools package-data covered only UI assets.395's
installed-file verification correctly stopped before native launch. The application
was kept stopped, and the incomplete installation was not marked accepted.

396 adds the explicit `self_build_tests/*.mjs` package-data declaration. The host-owned
product qualification checker now rejects undeclared or excluded non-Python
regression helpers before installation. It uses standard package declarations and
path globbing, without importing candidate setup code.

Recovery verified the complete partially installed395 source/runtime against its
manifest, allowing only the one known missing helper. The normal setup process then
installed the qualified396 package. No hand-copied runtime workaround or skipped
verification. New checker proof: it rejects the actual395 frozen bundle and accepts
396. The missing-data/exclusion/subpackage/current-package checks all pass.

## Validation and runtime state

- **394:**23 focused Python tests and10 UI-client tests passed. Native preview passed
  draft/disclosure preservation, disabled controls, refresh/selection overlap,
  real Unicode preview and a24-item batch preview. No live curation was applied.
- **395:** final suspension/progress refinement passed the focused integration check.
  Actual AR sandbox passed93 candidate tests and6 fixed host tests in10.742s;
  existing256MiB/16-process/half-core limits remained enforced, all cleanup completed,
  and no memory/PID-limit counters were hit. No models or GPUs were used.
- **396:** four packaging checks passed; product and Python static checks passed,
  including437 Python files. Unchanged UI/behavior evidence was reused.
- Corrected normal package installation22.486s, final verification0.805s:
  1,189 installed source files and35 native source files verified.
- Native restart and final served-asset/cancellation verification accepted: UI hashes match,
  inline batch progress and Cancel passed, no page errors, all four resource counts0.
  The first Ready sample had one tracked process; the same launch later settled to0.
  The7.097s acceptance recheck is not a cold-start measurement. No second restart.

Evidence under `artifacts/qa/harness-readiness-20260907`:
`native394-media-preview.json/png`, `linux-preflight394/395/396.json`,
`behavior-gate395.json`, `static396.json`, `install-preflight395-run.json`,
`install-preflight396-run.json`, `install-preflight396.json`, and the final
`native396-acceptance.json` (initial busy sample), `native396-settled-acceptance.json`
and `native396-media-installed.json` receipts. Native progress/cancellation screenshots
were inspected. The app remains open with an idle Chat and no loaded local models.

Development corrections were limited to an incomplete DOM fixture and placement of
the progress helper, followed by the suspension edge and packaging issue caught
before acceptance. Only affected checks were repeated after those changes; no new
model or creative-library qualification sweep was performed.
