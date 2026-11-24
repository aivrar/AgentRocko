# C786: cancellation remains cancellation during caption review

Shadow SA-REVIEW-01 is corrected. ProductArtifactCancellationError from actual verified artifact I/O is translated to InterruptedError with its cause retained, before ordinary unavailable/integrity errors are handled. A post-read check also catches cancellation arriving at the end of the final sidecar. The existing deadline/cancellation signal, limits, permissions, content validation and all old saved reviews are unchanged.

Six new cases fail on the C784 source and pass after correction. They use a real temporary artifact store with cancellation at verification, range delivery and immediately after reading, with both a single sidecar and the last of two. The complete affected file passes 14 cases on final bytes; scoped Ruff passes. No live model or full-suite rerun was needed. Exact unchanged lines and prior C784 fingerprints are preserved. This source fix is not yet loaded into the running MiniCPM qualification app.

The auditor's 011227 reply and full linked report were read before byte-identical archival; proof is retained. C784's earlier cancellation claim was too broad and is superseded by this correction. Its corrected final 8 new +32 existing scope remains distinct from the intermediate log named python-final-corrected, which contains 3 failures/37 passes.

Prospective evidence corrections: C785's five new Media objects are one finished video, three ASR transcripts and one render receipt, not a subtitle artifact. Both operator ASR calls ran against the startup-pinned old client; browser reload did not activate C784. The current new source app serves the exact C784 client bytes; actual successful display remains a pending live check. The original C784/C785 evidence is not rewritten. The story remains rendered with its disclosed caption-boundary and 24-versus-30fps gaps. Full creative qualification continues.

Evidence: artifacts/maintenance/creative-caption-review-cancel-20261008/manifest.json.

