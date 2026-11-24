# C1034: live browser form boundaries

Four C112 findings are corrected in source, with native reproductions. No permission, upload confirmation, artifact size limit, forced click or model policy changed.

1. Focus verification receives the remaining positive action timeout. If a focus handler removes the target, locator resolution no longer falls back to the page's longer default timeout. Remaining time is checked again before typing. This bounds locator resolution, not arbitrary blocked page script or a whole browser process.
2. Check/uncheck use Playwright's normal checked-state and hit-tested pointer action. They no longer require keyboard focus on pointer-operable ARIA controls without tabindex. Fill/press/select retain exact deep-focus verification. A modal blocking the checkbox still prevents a state-changing click.
3. Snapshot `checked` comes from native checkbox/radio state or explicit ARIA true/false. Mixed/unknown state omits the optional boolean instead of inventing false; no new mixed-state schema is introduced.
4. Upload checks the live target's composed explicit-inert/disabled state. Chromium also checks the exact active modal via the existing bracketed native identity mechanism. Hidden-but-legitimate file targets remain usable; this does not create new semantic references or skip confirmation. The target scan and ancestor walk are bounded. Modality changing during the check refuses before file assignment.

The upload check and subsequent assignment are not an atomic DOM transaction. CDP operations remain governed by the existing outer runtime lifecycle, not newly interruptible protocol calls. Non-Chromium uploads get the new explicit-inert check but implicit native modality remains unqualified there. Camoufox's remaining modal boundary is not closed by this change.

## Evidence

Five pre-fix native failures reproduce the four findings (both checkbox and switch cover the focus regression). Final Windows coverage is 56 distinct targeted cases across the new forms, previous focus/modal, base runtime and extras suites. The first combined run had 55 passes and one fake-driver fixture failure: the fixture omitted the backend ID a real driver always has. After fixing that test fixture, all ten extras cases pass. Production source did not change after its first combined run.

The same nine new form cases pass on the distro's already installed Chromium headless shell, Playwright1.60. The first Linux attempt skipped all nine because the generic fixture searched for the full Chromium executable; the corrected test invocation names AR's actual installed headless shell. No browser, test runner or dependency was downloaded. The skipped attempt and both final logs are retained; overlapping runs are not added as distinct tests.

F-lint passes. Unchanged lines preserve their endings, and `pyproject.toml` is unchanged. Tests close their browsers in fixture cleanup. No real upload site, model, app build, installed activation or cross-platform general qualification was involved.

## Self-audit and next gate

Read the full changed methods/helper and tested legitimate pointer controls, modal-blocked check/uncheck, exact native/ARIA/mixed state, stale background upload with zero file events, valid modal upload, shadow/slotted explicit inertness, hidden file targets and a changed native modal during checking. Existing upload artifact/confirmation tests remain covered. These are behavior regressions, not implementation-tracing tests.

Next is one new source-UI research task with local workers, no operator-supplied URLs, independent review and normal automatic delivery. Source setup and known R10 verification remain separate from autonomy. No cache/terminal-history optimization is inferred from these form corrections. C112's remaining typed connection causes, non-Chromium modality, history-rescan and host-prefix measurements stay open.

Packet: `artifacts/maintenance/harness-browser-form-boundaries-20261012/checkpoint-C1034/manifest.json`.
Primary API semantics checked: [locator evaluation timeout](https://playwright.dev/python/docs/api/class-locator#locator-evaluate), [pinned checked-state pointer implementation](https://raw.githubusercontent.com/microsoft/playwright/v1.60.0/packages/playwright-core/src/server/dom.ts). Actual AR behavior is supported by the native fixtures, not those documents alone.
