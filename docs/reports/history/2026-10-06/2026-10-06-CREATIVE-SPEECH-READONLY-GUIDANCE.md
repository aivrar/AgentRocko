# Extraction observation guidance: C593

The C592 model discovered the extraction path but used general media.finish for analyze, causing an avoidable approval. The example now explicitly says to analyze and read status through application.media.finish.observe and submit through application.media.finish. No action set, tool definition, schema, grant, routing policy or execution behavior changes.

The new regression follows that advertised path through the real mediated catalog and chat binding. Analysis is visible, read-only and approval-free; forwarding the published plan succeeds, while submitting through the same projection is refused before the fake service receives it. It fails with the previous guidance. Final regression: 1 passed; the two API regeneration tests also passed on their final config/contracts. Ruff is clean. The first green run used a wrong test-only schema key (tool_version instead of version); that setup error is preserved, and only the corrected failed test was rerun. Unrelated TTS/media/compiler tests were not repeated.

Current running source retains its startup-cached examples. Delivery therefore awaits the next necessary source restart, grouped with the next creative qualification. No extra model call or product regeneration is needed to verify this note. The prior actual-speech pass and quality limits remain C592; no unaided-autonomy claim is added. No build, install, activation, downloads, paid endpoint or permission bypass.

Evidence: artifacts/maintenance/creative-speech-readonly-guidance-20261006/manifest.json.
