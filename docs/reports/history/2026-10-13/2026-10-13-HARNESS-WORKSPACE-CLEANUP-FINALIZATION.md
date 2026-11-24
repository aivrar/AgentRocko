# C1084: recoverable workspace cleanup finalization

The source now keeps an exact ownership receipt until a released experiment directory is actually gone. A failed final directory removal no longer leaves an unidentifiable empty copy that cannot be removed through the normal reviewed action.

## Change and boundaries

After owned files/logs and the selected history records have been removed and committed, cleanup atomically moves the receipt to a sibling marker. A failed directory removal or marker deletion leaves a discoverable, reviewable remainder. A fresh review can finish it; the old confirmation is rejected if the remaining state changed. Creating the same copy ID is refused while this cleanup remains pending.

The marker authorizes only its exact empty or already removed directory. Foreign contents, invalid receipts, links/reparse points and missing unmarked receipts remain refusals. Pending staging cleanup still leaves final-copy test history alone. Other copies, source files and checkpoint storage remain outside this operation. Run/copy limits and permission checks are unchanged; the directory-entry scan accommodates bounded cleanup metadata.

The full-history error now points to removing retained runs or reviewing/removing an unneeded released experiment copy and its own history. No command execution behavior changed.

## Verification

- 70 targeted Python cases pass together on final code, including 10 new finalization cases. They cover errors before/after database commit and receipt rename, failed directory/marker deletion, fresh review, stale confirmation, interrupted pending staging, marker identity changes, foreign contents and another copy's preservation.
- The exact new directory-removal regression fails against the saved old module: its receipt has already disappeared. The repository was not swapped to old code.
- Targeted lint, unchanged-line-ending checks, unchanged command AST except the error text, materialization scope checks and the pyproject fingerprint pass.
- An initial focused run had one test assertion that did not include the correct integrity exception. The final combined run fixes that test and passes; both logs are retained.
- C1083 separately qualifies the visible review, declined confirmation, explicit confirmation and other-copy preservation on C1081. C1084's fault recovery is source-tested; it does not claim another browser run.

## Self-audit and limits

Filesystem rename/fsync durability depends on the filesystem. This is not a claim of protection against arbitrary external mutation between filesystem calls. Old receipt-less remnants without an exact marker are still refused. A final parent fsync failure after successful marker deletion can still report an error even though no owned path remains. No model, build, installation, activation or routing/tool-catalog change occurred.

Whole letters and reports C143, C144 and C145 were read and archived with exact hashes in the packet; their supporting probes were not read. C143's finalization gap is addressed, C144's history guidance adopted, and the optional cache-count consistency check is retained. Broader worker protocol/quality and efficiency work remains active. The C1083 Govern self-awareness timeout is separately recorded, not attributed to this cleanup.

Evidence: `artifacts/maintenance/harness-workspace-finalization-20261013/`; originals, final files, fault tests, baseline failure, logs, scope check, audit ACKs and checkpoint manifest. The ledger is canonical. Sealed earlier evidence is unchanged.
