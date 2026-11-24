# PORT19 post-Claude review — 2026-09-26

Read after Claude report sections 4–6. Direct assistant review and repairs; source
only. No image build, source activation, model download/load or installed app
startup. The four approved decisions remain intact: no workspace dev-server port,
no RIFE/AI-upscale downloads, reference-safe retention, AR's permission-scoped memory.

## Review result and repairs

The Comfy lifecycle and Media archive ports are real service/client/UI additions,
not ledger-only work. Their ownership and reference protection remain in place.
Claude's editor review fixes were inspected; no additional editor change was needed.
The following issues in the new lifecycle/archive work were repaired:

1. **Process replacement during Comfy actions.** History cleanup now rechecks the
   instance generation after reading history and before deletion. Memory release
   rechecks after the request; a replacement cannot receive an old acknowledgement
   as if it applied to the new process. The event now says memory release was
   *requested*: the upstream prompt worker applies it asynchronously. Its existing
   idle/dedicated checks and exact-prompt interrupt stay intact.
2. **Cancellation during large exports.** Source verification now receives the
   cancellation callback. ZIP CRC verification reads each member in 1 MiB chunks
   with cancellation checks instead of an uninterruptible `testzip()` pass.
   Temporary files are removed on cancellation/failure as before.
3. **Valid dates outside ZIP's range.** Artifacts may have timestamps before 1980
   or after 2107. ZIP member dates are clamped to its representable range; source
   artifact identity/content is unchanged.
4. **Partial deletion before malformed input failed.** All retention IDs are now
   syntactically validated before any effect. `[valid_id, invalid_id]` no longer
   deletes the first item and then returns a request error.
5. **Retention memory and truncated counts.** The preview previously materialized
   the entire media inventory twice (SQLite rows and dictionaries), and stopped
   counting protected items when its candidate limit was reached. It now streams
   rows and retains only the bounded candidate list. Totals and rows share one
   read transaction; protected counts remain complete even for a truncated batch.
   Reference/lineage checks at deletion remain atomic in the existing store.
6. **Stale cleanup UI.** Editing limits now removes the old visible preview/delete
   control/results immediately, retaining focus. Empty-match and truncated-budget
   messages no longer assert that protected items are necessarily the cause.
7. **Manual export controls and response truth.** Collapsed Export options expose
   archive name and the existing 1–10,240 MiB source-size limit (default 500 MiB).
   The opened options and draft values survive redraws and export completion.
   The typed client validates the size request and verifies member totals, cleanup
   criteria, unique candidates, protected counts, remaining bytes and freed-byte
   totals before displaying actionable results.
8. **Stale Omni ledger text.** `tool.omni_audio` still claimed ZIP/retention were
   unported. It now records the source adaptation and approved preservation of
   generated-output links. Its status stays partial pending installed acceptance;
   no completion counts or approved scope decisions were widened.

## Validation

67 distinct focused checks pass: 11 archive/Comfy lifecycle tests, 33 existing
artifact-store/product-service regressions, 16 UI client/media-view tests and
7 donor-index checks. Ruff passes changed Python files/tests; JS syntax checks pass.
No full suite or unchanged editor/GPU trials were repeated.
The short browser check was repeated after preserving the opened export-options
panel across redraws; the final check also verifies retained name/size drafts.

The new CRC regression initially asserted a `.manifests` attribute on an API that
returns a tuple. Only that test was rerun after correcting the assertion; the other
10 successful cases were retained. The first two browser attempts used shortened
button labels instead of their exact current accessible names; corrected the test
selectors, without changing product labels or weakening checks.

**Media browser acceptance is no longer blocked on packaging.** The full source
app was served by AR's actual `make_server`, UI session/CSRF ingress, product-state
projection and artifact services with a disposable store. The check:

- Selects two media assets, sets export options, exports and downloads a ZIP via
  the real same-origin artifact content route, and verifies its member manifest.
- Previews cleanup, changes the age limit and checks stale controls disappear,
  checks the empty result, then tests both dismissal and acceptance of deletion.
- Deletes only the unreferenced fixture asset. A project-protected asset survives.
- Captures 1441/900/480 px screenshots; no page errors or horizontal overflow.
  900/480 screenshots were inspected. The fixture's repository/host health is not
  the installed runtime (the header can say Unavailable); it is not native-app
  qualification. No application artifacts or projects were modified.

Disposable servers/browser exited. Existing installed image and retained state
were not changed.

## Exact reference index for these changes

Source:
- `src/agent_rocko/artifact_archive.py`
- `src/agent_rocko/product_artifacts.py`
- `src/agent_rocko/comfy_workflow_runtime.py`
- `src/agent_rocko/ui/artifact-client.js`
- `src/agent_rocko/ui/app.js`

Tests:
- `tests/foundation/test_artifact_archive.py`
- `tests/foundation/test_comfy_lifecycle.py`
- `tests/ui/artifact-client.test.mjs`

Ledgers:
- `config/product/harness-library/full-behavior-semantic-dispositions.json`
- `config/product/four-donor-behavior-dispositions.json` (regenerated)

Evidence under `artifacts/maintenance/port19-post-claude-review/`:
- `check_media_ui.py`, `browser-run.log`, `source-media-review-check.json`
- `source-media-cleanup-1441.png`, `source-media-cleanup-900.png`,
  `source-media-cleanup-480.png`
- `source-media-failure.png` (superseded fixture-selector diagnostic)
- `artifact-regressions.log`, `donor-index-generation.log`, `donor-index-tests.log`
- `validation-summary.json`

Also consulted Claude report §6's source/reference list, the three earlier Codex
checkpoints, `tests/foundation/test_served_ui.py`,
`tests/foundation/test_product_application_services.py`, `src/agent_rocko/served_ui.py`,
`engines/comfy/upstream/{main.py,server.py}`, and donor
`E:/linux/template/app/apps/TQ_Server/tools/creator_media_tools.py`.

## Continue from here

Use the scorecard and Claude report §5.4 for scope. The Media panels now have real
source-browser evidence; they still need their short installed smoke after the
combined delivery. Do not reopen the four approved decisions or rerun accepted
source/weighted trials.

Remaining delivery: current optional-component inventory and retained Omni
installation/activation qualification, then the coordinated final image delivery
and native checks for the combined source work. Keep package installation, model
content and inference qualification distinct; do not download every model.

The installed-image replacement is a separate costly step: the takeover/handoff
records a roughly 105 GB retained-state archive and a previous 145-minute activation.
Verify current state before delivery; do not bypass guards, discard retained state
or exclude it from recovery to save time. Existing six orchestrator-fabric failures
remain reported by Claude; this review neither reran nor cleared them.

No claim that all scorecard rows or the whole application are complete follows from
this source review. Preserve all earlier dirty source work and the existing full
reference index in `2026-09-25-PORT19-CLAUDE-REPORT-FOR-CODEX.md` §6.
