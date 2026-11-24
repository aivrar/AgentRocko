# C507: complete Omni output validation and publication rollback

AR-C09 is fixed in source: generated WAV must have a complete RIFF chunk layout,
one aligned nonempty PCM data chunk, and every declared sample frame. Header-only,
truncated, zero-frame and misaligned output is refused before publication.
This is file validity, not listening, loudness or musical-quality certification.

AR-C08 is addressed for caught import/commit errors. The complete bounded result
is decoded and validated before publishing any output. Publication failure rolls
back only exact references/bytes created by this import, including a lost reference
write response. Pre-existing shared bytes and references survive. The saved spool
can recover without another inference, and import replay remains exact.
Abrupt process loss during multi-output publication/disposition remains a separate
qualification gap; no crash-atomic cross-store transaction is claimed.

Immutable artifact metadata retains its existing format. Self-audit caught that
renaming its validation marker could block old spooled results on recovery; that
temporary change was reverted before recording. The existing service test is
byte-identical to its recorded original. Old completed results are not rewritten.

56 distinct targeted cases passed across logs: 54 passed in targeted-final.txt;
the corrected shared-byte/lost-reference fixtures pass separately, and 17 recovery
and output cases pass on final source bytes. The corrected fixtures also reproduce
partial retention on the old importer. Early fixture mistakes and failures are
retained in initial-fixture-before.txt and regressions-before.txt. Successful
unrelated cases were not repeated after fixture-only repairs. AST/EOL checks and
Ruff pass. No contracts, routing, dependencies, engines or UI changed; no build,
installation, download or model run. Live source imports still need restart.

Evidence: artifacts/maintenance/creative-omni-publication-20261005/manifest.json
Audit: shadow_auditor/2026-10-05_creative_orchestration/CREATIVE_ORCHESTRATION_AUDIT.md
Continuation: producer stage delivery and fresh-task discovery remain open.
