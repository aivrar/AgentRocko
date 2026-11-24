# C1032: native Chromium modal snapshots

AR's Chromium browser snapshots now mark controls behind the actual active native
dialog unavailable. The earlier C1030 action guard remains: a stale snapshot does
not authorize typing into whichever unrelated input happens to have focus.

The snapshot asks Chromium for one partial accessibility node belonging to the
document root. Its active-modal relation identifies the real dialog, including
stacked/reopened dialogs and dialogs inside shadow roots. AR resolves that exact
DOM object and passes it directly to the existing bounded snapshot traversal.
It does not infer the dialog from focus, labels, IDs, DOM order or every open dialog.
Composed ancestry accounts for slots and open shadow components; explicit inertness
still applies within the dialog. Closed-root controls are not exposed.

The document/modal identity is checked before and after the snapshot. A changed,
missing, unsupported or ambiguous Chromium observation refuses the snapshot. Two
partial AX queries are used, not a full accessibility tree. Temporary remote
objects and the CDP session are released even on failure. Runtime request deadlines
and lease ownership remain unchanged; this does not make native calls instantly
interruptible or make a snapshot atomic against future page changes.

Verification in `artifacts/maintenance/harness-browser-native-modal-20261012/`:

- A no-production-change prototype demonstrates actual dialog order in five cases.
- The stacked-dialog regression fails before the driver integration.
- 20 focused native snapshot/action cases pass. Two root accessibility/inertness
  edge cases were then added; all nine modal cases pass on the final test file.
  That is 22 distinct cases across overlapping runs, not 29.
- Coverage includes stacked/reopened, slotted/open/closed shadow, explicit inert,
  modeless and child-frame dialogs, document/modal changes, and unsupported identity.
- Final Linux Chromium 148 check uses the real driver snapshot and form action:
  no dialog, first dialog, second dialog and reopened first dialog. Only the correct
  control is available; valid edits work and background edits refuse. Clean closure.
- Windows native cases use existing Edge 155. Final F-class lint passes. Unchanged
  source line endings, source hashes and pyproject identity are verified.

Scope: this qualifies the installed Chromium versions used by AR's Playwright
backend, for its existing main-document/open-shadow snapshot surface. Camoufox
retains its existing explicit-inert behavior; its implicit native-modal labels
are not newly qualified. The app does not expose child-frame controls through
this snapshot, and this change does not add them. No all-browser, future-version,
installed-app, model-quality or startup-speed claim. No distro build or model call.

The remaining performance design needs care: the changing host note is still in
the initial system prompt, preserving strict-template and saved-run behavior.
A proposed late status message has been sent for a focused shadow challenge; it
has not been introduced into production. Actual cache/latency benefit remains
unmeasured. The last accepted small-worker research result stays C1027/R10.
