# Combined C149-C150 harness recovery audit

The user now prefers **larger related slices with one audit handoff**, rather
than a handoff after each small fix. This bundle supersedes C149's standalone
audit request. Both slices were independently accepted as C151;
see [the audit](2026-09-28-CLAUDE-HARNESS-C149-C150-AUDIT.md).
Related source fixes are grouped in the [C151-C152 handoff](2026-09-28-HARNESS-C151-C152-CLAUDE-AUDIT-HANDOFF.md).

Read the [source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md) and
[canonical ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json).
The active owner is B09-03. No new duplicate backlog item was created.

## Review scope

- [C149 tests](tests/foundation/test_harness_cold_restore.py): five passing cold
  relocation cases, including saved review/repair, uncertain-call refusal, exact
  paged tool context and private-history boundaries. No production changes.
  [Results](artifacts/maintenance/harness-cold-restore-20260928/RESULTS.md).
- [C150 production script](packaging/windows/runtime_backup.ps1): allow AR-owned
  post-upgrade WSL generations and normalized registry paths; apply physical-image
  size admission only to VHD format; verify/copy the host envelope before export;
  enforce actual export-size/deadline limits and preserve incomplete results.
- [C150 tests](tests/packaging/test_runtime_backup.py) and
  [external-system wrapper](tests/packaging/fixtures/runtime_backup_host.ps1):
  fourteen distinct passing cases. Actual script hashing/staging is tested;
  WSL export/registry and child-process behavior use explicitly isolated doubles.
  [Results, run accounting and state coverage map](artifacts/maintenance/harness-recovery-batch-20260928/RESULTS.md).

Check the exact owned-directory allowlist, preservation of active-runtime/guardian
refusal, handling of failed/oversized exports, corrupt receipts and staging-only
semantics. Check that the integration fixture verifies restored history, endpoint
configuration and synthetic vault credentials without overstating real WSL or
account portability. It includes a missing-key and wrong-endpoint refusal.

The initial wrapper mistakes are retained, not attributed to AR. The original
source admission failures and late missing-host-file detection have independent
before evidence. Successful unchanged cases were not repeatedly rerun.

## Evidence and identities

- `artifacts/maintenance/harness-cold-restore-20260928/`: C149 results, complete
  five-case output, new-file identity and supporting fixture hashes.
- `artifacts/maintenance/harness-recovery-batch-20260928/`: C150 `originals/`,
  `source.diff`, `source-identities.json`, `verified-evidence.json`, all test logs,
  `preflight-before.json`, one-time edit/record scripts and bookkeeping originals.
- Current production script and new tests use LF. The receipt guard caught the
  edit driver's conversion to CRLF; original LF was restored before recording,
  with unchanged PowerShell content. No existing harness
  Python/native code or `pyproject.toml` was edited in this batch.

## Remaining work and rules

No real WSL export/import/boot, live account migration, external-path rebinding,
cross-OS/catalog migration or installed restore has been qualified. B10-02/03/04
still own native/startup/candidate and installed acceptance. B09-07 remains
externally blocked. Saved coding/review, inspector, Linux process and Buun vision
evidence should not be repeated merely to enlarge this audit.

Harness only; assistant implements harness fixes directly. Preserve dirty work,
line endings and receipt chains. Keep related changes together, run affected
tests, and issue one combined handoff at a meaningful boundary. Do not force a
file count or expand into unrelated work to make a batch larger.

**No app build/package/install/activation without permission.** Guardian rollback
repairs remain source-only; keep the installed guardian stopped. No WSL, model,
download, actual backup, install or guardian process was launched here. User
Omni/LM Studio and real credentials were untouched. Test subprocesses completed.
