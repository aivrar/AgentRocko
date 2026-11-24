# C471: focused editor preflight examples

The published examples now include a typed `vme-timeline-preview` request.
An action-filtered lookup finds this one read-only example, rather than returning
an empty result and sending the model back into discovery. The repair and render
examples point to the exact load, analyze, submit and result example IDs. Analyze
is explicitly identified as a `vme.render` action; project selectors remain nested.

The same preview command runs through the real timeline service in the existing
integration test. It leaves the project unchanged, then the authorized apply,
exact replay, stale-revision refusal and undo still work. All 27 targeted
integration, lookup and generated-contract tests pass on final files.

No handler, permission, tool catalog, policy, resource limit or dependency changed.
The two generated API documents match the example source; the other generated
files remain identical. All 5,105 unchanged lines across the four changed files
preserve their line endings. Self-review checked unique discovery, executable
payloads, state preservation and generated identities.

The source app caches examples at startup. After a clean source restart, the
live contracts endpoint returned exactly the new preview example. The subtitle-
repair trials used the prior running example package; no reduction in model
latency is claimed. Source remains active for continuation; its live log and
next browser runtime are explicitly excluded from this sealed packet.
An initial edit assertion incorrectly assumed the LF test file was CRLF. It
stopped before changing that test; its line endings were preserved in the correction.

Evidence: `artifacts/maintenance/creative-editor-preflight-example-20261004/`.
Read `source-changes.json`, `self-review.json`, `discovery-check.json` and
`python-tests.txt`. The retained `pytest-tmp` folder is excluded from the manifest.
This is a Codex self-review, with no Claude review gate, build or activation.
