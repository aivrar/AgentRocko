# C515: failed-render summary and source duration diagnostics

A valid render result=null no longer crashes compact production status. A failed source-duration check now keeps a bounded diagnostic in the existing render result object: clip ID, required/available source seconds and fixed repair guidance. Generic preparation failure remains failed; no output artifact is claimed.

The compiler still rejects an audio/video source range beyond its verified duration with its existing 50ms tolerance. Cancellation and uncertain-persistence handling keep priority. Diagnostic data excludes host paths and arbitrary exception text. Existing contracts already allow an object/null result; no contract, catalog, approval or scope changes.

## Verification

- Four null-result cases (queued, failed, cancelled and render-attempt lookup) fail on saved originals and pass on the fix; status causes no further render/generation or saved-state change.
- Two real compiler/runtime cases for short video and audio fail on originals and pass on final bytes. Each saves the exact repair facts, stays failed, starts only a stand-in probe, never encodes, validates its persisted contract, and shuts down cleanly.
- The broader changed-file run passed 33 with one faulty audio-only test fixture. After adding the required text visual, both duration cases pass. There are 34 distinct passing cases across these final relevant runs, not 35. The unrelated unchanged successful cases were not repeated.
- Initial audio fixture mistakes (wrong track and then missing visual) and their logs are retained. Old-version duration failures are confirmed after both fixture corrections.
- Ruff is clean; syntax and all unchanged-line endings checked. No native app build or live media generation.
- Compile-only check of the actual saved revision4, verified CAS WAV facts and the previously qualified boat facts confirms beginning needs 4.027s from a 1.0625s source. It starts no process; it is not a claim that the original swallowed native exception was logged.

## Delivery

Packet: artifacts/maintenance/creative-render-source-diagnostics-20261005/manifest.json. The old source shut down through UI with exit0; restart of current source is underway. Live repair/review/final rendering remains pending, so AR-C05 is not closed. Preserve narration/music/boat and repair valid timeline ranges rather than silently extending source bounds.
