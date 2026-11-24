# C761: verified audio reuse across Comfy and the editor

The shadow auditor's fully read 14:04 and14:09 reports identified three related source conditions: normalized Comfy outputs could conflict with identical library bytes carrying an accepted alternate MIME label; library FLAC labeled audio/x-flac could not be staged; and VME inline ingestion had the same exact-label conflict. All are fixed in source.

One explicit compatibility helper covers only Ogg/Opus, WAV/x-WAV and FLAC/x-FLAC. Comfy collection and VME inline ingress call it only after their existing identity/size/verified-byte checks. Existing immutable manifest and original provenance remain byte-for-byte unchanged. Receipts retain their independently verified incoming labels. Arbitrary non-alias mismatches still refuse. The helper grants no codec, output-header, custom-loader or permission access. FLAC input adds both its .flac suffix and fLaC signature check; no broad output normalization was added.

124 focused tests pass on final source, including14 new cases. The initial13-case run on C760 had11 failures and2 passes; the final additional Comfy non-alias refusal is a retained safeguard, not claimed as a before/after failure. Existing store retention, rollback, HTTP collection, VME ingress and replay cases also pass. Ruff passes. Exact originals, diff and unchanged-line byte checks are retained. All tests ran after newline restoration; no post-test source edits. No build, model, download or installed-app change.

Live codec qualification is separate: the still-running source app loaded C760 before this change. Its JPEG, mask, MP4/audio and FLAC/MP3/Opus evidence is being closed in the next receipt. The exact JPEG decode matches native PyAV pixels; the embedded PNG prompt adds Comfy's is_changed cache fingerprint. Neither observation warrants changing submitted workflow identities. The full26-row original creative checklist remains open.

Evidence: artifacts/maintenance/creative-media-alias-reuse-20261008/manifest.json.

