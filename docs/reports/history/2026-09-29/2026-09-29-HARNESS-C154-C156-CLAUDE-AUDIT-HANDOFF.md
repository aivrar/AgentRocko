# Combined C154-C156 harness audit

**Reviewed and accepted as C157:** [Claude's clean audit](2026-09-29-CLAUDE-HARNESS-C154-C156-AUDIT.md).
No code changes were required. [Acceptance and core-harness next scope](artifacts/maintenance/harness-c154-c156-audit-acceptance-20260929/RESULTS.md).
The original review request follows for historical reference.

This larger batch supersedes the C154-C155 checkpoint handoff. Review backup
process handling, real WSL recovery evidence, credential/CLI paths and workspace
reservation recovery together. C151-C152 was independently accepted as C153;
unchanged guardian code needs no repeated compilation or audit.

## Authority and boundaries

- [Source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md).
- [Item ledger and exact receipts](docs/reports/audits/2026-09-26-four-donor/work-ledger.json).
- [Research intake and completed harness work](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md).
- [C154-C155 detailed checkpoint](2026-09-29-HARNESS-C154-C155-CLAUDE-AUDIT-HANDOFF.md).

Harness only. Preserve dirty work and original line endings. Use targeted checks
only where review identifies missing coverage; do not repeat all passing suites,
live models or WSL experiments. No app build/package/install/activation without
user permission. The installed guardian stays stopped. Preserve user Omni and
LM Studio. Test credentials are synthetic; do not access real secrets for review.

## Changes to review

| Receipt | Production change | Main review boundary |
|---|---|---|
| C154 | `packaging/windows/runtime_backup.ps1` retains the real child handle before waiting. | Windows PowerShell 5.1 must report the actual exit code; nonzero export still refuses; existing Dispose releases the handle. |
| C155 | No production changes; real miniature WSL export/stage/import/Linux boot and cancellation qualification. | Read the limits below; fixture boot is not restored AR app acceptance. |
| C156 | `provider_credentials.py` adds the root resolver; `harness_bootstrap.py` and `cli.py` share it. CLI roots get consistent blank/home-relative handling. | Endpoint/key isolation unchanged; blank overrides must not write into the caller workspace. |
| C156 | `workspace_session_bindings.py` recognizes an exact existing reservation before enforcing current-source identity for new reservations. | No changed owner/request/receipt or released reservation may recover; no new old-source binding is authorized. |
| C156 | Grok configuration mismatch help becomes actionable. | Existing native/mediated configs are never rewritten or widened. |

Nine changed source/test files across the batch: five production files, four
test/fixture files. Exact lists and before/after hashes are in each evidence
directory's `source-identities.json`; saved originals and diffs are alongside.
`cli.py` was already mixed CRLF/LF. Its 23 pre-existing lone LF lines are preserved;
all other changed files retain LF. `pyproject.toml` is unchanged.

## Verification and evidence locations

[C154-C155 results](artifacts/maintenance/harness-live-wsl-recovery-20260929/RESULTS.md):

- 19 backup tests pass, including real zero/nonzero child exits. The zero-exit
  regression fails before the fix. No rerun in C156.
- `result.json`, `backup-manifest.json`, `backup-trace.json`, `cancel-trace.json`
  record the 27.95-second real WSL round trip using a 4,464,640-byte Linux fixture.
- 12 harness-state files preserve identity, history/privacy/search/settings and
  a synthetic encrypted credential. Minimal Linux boots; full AR does not run.
- Cancellation: partial export grows from 58,304,496 to 113,254,400 bytes during
  the first second after killing the client, then is stable through observation.
  No completion manifest. This is a confirmed soft bound, not a hard backend cap
  or universal cancellation guarantee. Do not add quiet-file heuristics.
- Both unique test distros and temporary images/filler/archives were removed.
  Existing registrations were preserved; user Omni remained running.
- Test-only identity/size injection and two earlier driver failures are disclosed
  in RESULTS and retained attempt directories. Drivers are records, not scripts
  to rerun automatically.

[C156 results](artifacts/maintenance/harness-portable-state-20260929/RESULTS.md):

- Nine pre-fix failures across three real bug classes; final affected coverage is
  **134 passed, 1 skipped** across 11 files, plus clean lint.
- `affected-tests.txt` retains the initial two failures. `corrected-cases.txt`
  retains their successful rerun. Passing tests were not repeated.
- One was my incomplete new tool-schema fixture. The other was an old release
  test interrupting too early; `release-baseline.txt` proves the old failure.
  It now fails at graph persistence after checking the reservation actually exists.
- `tests/foundation/test_harness_portable_paths.py` covers all three CLI roots,
  relocated synthetic account markers, separate Grok modes, exact workspace
  retries and refusal to rebind new conversations to old-source snapshots.
- `tests/foundation/test_workspace_session_release.py` changes only that stale
  failure injection and adds the reservation assertion.

Combined distinct test coverage: **153 passed, 1 skipped**, plus the bounded
real WSL experiment. No full-suite rerun, app build/install/activation, model
inference or real account sign-in occurred in this batch.

## Remaining work and recording the audit

B09-03 retains full installed AR restore/startup, real account refresh/keychain
portability, cross-OS acceptance and old-catalog migration limits. Synthetic
CLI markers establish storage behavior, not authenticated service continuity.
External executable/config overrides remain host-specific; no silent rebinding.
Unprompted owner polling remains a live observation, not a claimed repair.

B10-02/03/04 retain coordinated native guardian/helper delivery and installed
acceptance, requiring permission. Do not infer app readiness from source checks.
Report concrete findings against the existing owners. Preserve the Codex ledger;
Codex will record the independent audit and any fixes as the next receipt.
