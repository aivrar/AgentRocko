# C998: install review/report reads and completed-state preservation

The C86 shadow audit was read in full, acknowledged by exact hashes and archived.
Its remaining manager-level read gap is corrected in source. This is part of the
harness resource-efficiency work; no app build, live install or engine update ran.
The source UI remains on C997 while the separate local-reviewer trial proceeds.

## Change

When the isolated Python assembler is composed, the install manager reserves
bounded I/O for its current-review reads and its post-transaction storage report.
These scopes use the validated install operation ID, not an invented transaction
ID. Existing transaction/child reservations remain separate. The first scope is
released before executing the transaction; the report scope starts afterward.
The existing configured runtime timeout bounds each manager scope. No waits,
new queue, hard bandwidth limit or all-work exclusivity is introduced.

Cancellation reaches bundled-source hashing and the existing cancellable CAS
verifier, including cache-hit checks and cache-miss reads. No integrity check was
removed. A cancelled/refused/invalid storage report after successful execution
raises a clear “installation completed; storage report unavailable” diagnostic.
The completed journal and installed state remain authoritative. Callers should
use the existing installation-status action before retrying effects. This does
not claim the UI automatically displays a successful report after that exception.

The same manager read scopes cover content packs when that assembler is present;
without it, their prior resource composition remains. Standalone review/verify,
acquisition, rollback removal, and whole-copy per-chunk cancellation are outside
this correction. Completed cleanup may still be refused by pressure/admission:
the transaction retains `recovery_required`, then completes on a later supported
recovery when resources return. No pressure or exact-child-stop check is bypassed.

## Verification and self-review

- A saved pre-fix regression reaches a real bundled-source read with no active
  reservation and fails there.
- 57 related cases passed on the final production source: manager regression,
  assembler I/O, isolated runtime and component acquisition tests.
- Two further regression cases were added, then the final seven-case manager
  file passed. Total: **59 distinct passing cases across overlapping runs**.
- Tests cover active ownership at source hashing and CAS verification, warm
  verification cache and fresh cache miss, review cancellation before any
  journal, report cancellation, cancellation during CAS hashing, exhausted
  report I/O, and committed-cleanup refusal followed by successful recovery.
- These use real isolated brokers/stores and a fake installer child. No real
  uv install, model, dependency download or CPU/disk-speed benchmark is implied.
- Self-review checked release on errors, transaction state after reporting
  failure, immutable operation attribution, nested child ownership, preserved
  line endings and the unmodified routing/tool catalogs. A test insertion briefly
  placed the recovery assertions in the following test; this was caught before
  running that draft and corrected before the final seven-case run.

## References

- `src/agent_rocko/component_packs.py`
- `src/agent_rocko/isolated_python_runtime.py`
- `tests/foundation/test_python_install_outer_io.py`
- `artifacts/maintenance/harness-swarms-20261012/outer-io/`
- `artifacts/maintenance/harness-swarms-20261012/outer-io-before.txt`
- `artifacts/maintenance/harness-swarms-20261012/outer-io-related.txt`
- `artifacts/maintenance/harness-swarms-20261012/outer-io-final.txt`
- `artifacts/maintenance/harness-swarms-20261012/shadow-C86-ack.json`
- `shadow_auditor/2026-10-12_c996_continuation_io_150500/C996_CONTINUATION_AND_INSTALLER_IO_BOUNDARIES.md`

The larger operation continues. This receipt does not turn the unsuccessful S4C
extension into an autonomy pass. The local review, live Stop/steering, final role
profiles and realistic ratings remain separate work.
