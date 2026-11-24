# C796: restore Audio Edit & Finish with current loudness metadata

The live MiniCPM quality check found that Audio Edit & Finish refused to open. The backend already publishes loudness_normalization metadata, but the browser capability validator rejected that field. The client now accepts and validates the four current metadata fields, including the explicit fact that technical measurement is not perceptual review. Older matrices without this metadata still load. Unknown fields and false perceptual-review claims remain refused; no backend behavior, grants, output transformation or resource limits change.

A new boundary test sends the real backend capability matrix through the real browser client. It fails on the previous client with the same error as the live page and passes on the final source. The 13 relevant UI/client cases and that one boundary case pass on final bytes; Ruff is clean. The new test avoids a hand-written capability fixture that could hide this drift again. Unchanged source lines retain their exact bytes. No app build, install or activation was performed; the normal source restart and visible page check follow separately.

Current speech qualification remains open: the original 4.565-second MiniCPM WAV decodes and plays to completion, but measures -39 LUFS and Whisper reports no speech. The next bounded check is UI normalization of a retained derivative and one ASR check, without generating or loading MiniCPM again. These live results are in the active native packet, not qualified by this source receipt.

Evidence: artifacts/maintenance/creative-finish-capability-ui-20261008/manifest.json. The full creative queue continues.

