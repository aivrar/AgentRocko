# Harness C324-C341 audit follow-up: C342

2026-10-01. All actionable findings from [Claude's audit](2026-10-01-CLAUDE-HARNESS-C324-C341-AUDIT.md) are resolved in source or focused coverage. No app/native build, installation, activation, model call, app launch or download.

| Finding | Resolution | Verification |
|---|---|---|
| A1: malformed creation no longer gets corrective schema on discovery49 | Added manage1.5.0 to creation eligibility; generic Run redirect remains restricted to1.4.0 | Both49 creation regressions fail before repair; final adjacent tests pass |
| A2: capped log claims complete-output hash | Complete digest requires size strictly below the cap; capped run still fails | Exact-cap regression fails before repair; below-cap raw-byte/replay/cleanup checks pass |
| A3: Continue approved request screen lacks UI coverage | Two mounted real-handler tests; app.js unchanged | Exact continuation, no renewed grant, duplicate click, stale review reset/error clearing and draft preservation pass |
| N1: later page crash can overwrite successful action | Return completed action first; separately close failed maintenance session and log cleanup | Reproduced before repair; owner-thread action/result/resource cleanup regression passes |
| N2: seven historical evidence JSON files have BOM | Preserved originals and fingerprints; explicit no-BOM readable copies | Both forms parse to identical values; old manifests unchanged |

Final focused results: **77 Python creation/log tests, 35 Python browser tests, 2 mounted UI tests; Ruff clean.** These cover the final bytes. Claude's separate121 Python passes/1 skip and98 UI passes are recorded separately and not added to our totals. Green model/provider journeys and full suites were not repeated.

Self-audit checked exact before/final hash chains, unchanged-line endings, the saved-policy marker and Run redirect distinction, no authorization changes, complete-log semantics, and browser ownership/cleanup. Native code, dependencies, settings, catalogs, API contracts and pyproject.toml are unchanged. C341's calculator evidence remains valid; the pending screenshot was normal5-second refresh timing, so no faster polling or UI workaround was added.

The prior bounded source UI gate stands. **Still separate:** AR-managed LM Studio first-primary connection, first-time sign-in on a fresh machine, installed/native app acceptance and other operating systems. The next useful harness slice is managed-first local binding/qualification. Do not repeat the accepted calculator experiment or launch a build to close this audit.

Current progress lives in [the source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md), [ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json) and [active roadmap](docs/reports/audits/2026-09-26-four-donor/HARNESS-ACTIVE-ROADMAP.md).

Full evidence: [artifacts/maintenance/harness-c324-c341-audit-followup-20261001/README.md](artifacts/maintenance/harness-c324-c341-audit-followup-20261001/README.md), [finding dispositions](artifacts/maintenance/harness-c324-c341-audit-followup-20261001/finding-status.json), [test logs/commands](artifacts/maintenance/harness-c324-c341-audit-followup-20261001/test-results.json), [root self-audit](artifacts/maintenance/harness-c324-c341-audit-followup-20261001/self-audit.json), [exact diff](artifacts/maintenance/harness-c324-c341-audit-followup-20261001/source-changes.diff), [fingerprints](artifacts/maintenance/harness-c324-c341-audit-followup-20261001/manifest.json). Original bytes, new final snapshots, fixture-error logs and readable derivatives are explicitly retained. The one-time publisher in this packet is a record, not a script to rerun.
