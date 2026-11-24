# C530: subtitle readability matches the rendered range

NC-F03 is fixed in source. The producer now divides caption length by the existing renderer duration helper rather than a possibly stale or absent nominal duration. Imported canonical and legacy trim fields therefore produce the correct warning, and an end-only caption no longer crashes review refresh.

Three regressions failed on C528: false-fast warning, missed-fast warning, and missing-duration exception. The final production/reliability/coverage run passes **33/33** on final bytes; Ruff is clean. The existing 20 characters/s threshold, message qualification and warning limits are unchanged. No perceptual certification, permission, approval, routing, catalog or saved-state change was introduced. The creator AST is unchanged outside this function, and unchanged line endings are preserved.

The currently saved Paper Boat draft uses canonical captions and was unaffected. Its C529 render and playback are retained, with listening/independent perception and a small loudness miss still disclosed. Do not rerender it just to prove this imported-caption fix.

Mail `shadow_auditor/mail_archive/main_coder_read/for_main_coder_20261006_0110.md` is archived unchanged; its hash is recorded in the packet. C529's first ledger-record helper used the wrong collection key and stopped before writing the ledger; it was corrected to `completion_log`, with one C529 entry and no duplicate tracking append.

Evidence: `artifacts/maintenance/creative-subtitle-range-readability-20261006/manifest.json`. Source-only; not built, installed or activated. Remaining production recovery/undo findings are next, grouped before one source restart.
